"""Entretien : sauvegarde de nuit et état de santé de la machine maison.

Sauvegarde : chaque nuit (3 h 30) ou à la demande, une copie cohérente des bases (conversations, todo et
journal des tickets, par l'API de sauvegarde de SQLite, même pendant l'écriture), des appareils appairés, des
abonnements aux notifications et de la configuration locale, dans <données>/backups/AAAA-MM-JJ. Les 7
dernières sont gardées. La mémoire (dossier de notes) n'y est pas : c'est un dossier que tu synchronises déjà.

État de santé : services, dernières erreurs des journaux, quota GitHub, place sur le disque, sauvegardes.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import oskit, services
from .config import LOCAL_CONFIG_PATH, ROOT, settings

log = logging.getLogger("nova.maintenance")

KEEP = 7
BACKUP_AT = (3, 30)
_DATABASES = ("nova.sqlite3", "tasks.db")
_FILES = ("devices.json", "push_subscriptions.json", "vapid_private.pem", "board-cache.json")


def backups_dir() -> Path:
    return settings.data_path / "backups"


def _copy_db(src: Path, dst: Path) -> None:
    with sqlite3.connect(src) as source, sqlite3.connect(dst) as target:
        source.backup(target)


def backup_now() -> dict[str, Any]:
    """Copie du jour (remplace celle du même jour), puis ne garde que les KEEP plus récentes."""
    day = datetime.now().strftime("%Y-%m-%d")
    root = backups_dir()
    root.mkdir(parents=True, exist_ok=True)
    os.chmod(root, 0o700)
    tmp = root / f".{day}.tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()
    saved: list[str] = []
    for name in _DATABASES:
        src = settings.data_path / name
        if src.is_file():
            _copy_db(src, tmp / name)
            saved.append(name)
    for name in _FILES:
        src = settings.data_path / name
        if src.is_file():
            shutil.copy2(src, tmp / name)
            saved.append(name)
    if LOCAL_CONFIG_PATH.is_file():
        shutil.copy2(LOCAL_CONFIG_PATH, tmp / "config.local.yaml")
        saved.append("config.local.yaml")
    for f in tmp.iterdir():
        os.chmod(f, 0o600)
    final = root / day
    shutil.rmtree(final, ignore_errors=True)
    tmp.rename(final)
    old = sorted((p for p in root.iterdir() if p.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.name)),
                 reverse=True)[KEEP:]
    for p in old:
        shutil.rmtree(p, ignore_errors=True)
    size = sum(f.stat().st_size for f in final.iterdir())
    log.info("sauvegarde %s : %s fichiers, %.1f Mo", day, len(saved), size / 1e6)
    return {"day": day, "files": saved, "size_mb": round(size / 1e6, 2), "path": str(final)}


def backups() -> list[dict[str, Any]]:
    root = backups_dir()
    if not root.is_dir():
        return []
    out = []
    for p in sorted((p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")), reverse=True):
        files = list(p.iterdir())
        out.append({"day": p.name, "files": len(files),
                    "size_mb": round(sum(f.stat().st_size for f in files) / 1e6, 2),
                    "at": max((f.stat().st_mtime for f in files), default=p.stat().st_mtime)})
    return out


async def backup_forever(memory: Any) -> None:
    """Une sauvegarde par jour à 3 h 30, rattrapée dans la journée si la machine dormait."""
    while True:
        try:
            now = datetime.now()
            today = now.strftime("%Y-%m-%d")
            target = now.replace(hour=BACKUP_AT[0], minute=BACKUP_AT[1], second=0, microsecond=0)
            if now >= target and memory.kv_get("backup_day") != today:
                await asyncio.to_thread(backup_now)
                memory.kv_set("backup_day", today)
        except Exception:  # noqa: BLE001 - une sauvegarde ratée ne doit pas tuer la boucle
            log.exception("sauvegarde de nuit")
        await asyncio.sleep(300)


# ---------------------------------------------------------------- état de santé
def _log_files() -> dict[str, Path]:
    """Journaux des services, selon l'installateur (macOS complet, ou install.sh / install.ps1)."""
    out: dict[str, Path] = {}
    for name in ("backend", "ui", "voice", "livekit", "ollama"):
        for folder in (Path.home() / "Library" / "Logs" / "Nova", settings.data_path / "logs"):
            if (folder / f"{name}.log").is_file():
                out[name] = folder / f"{name}.log"
                break
    return out


_ERROR = re.compile(r"\b(ERROR|CRITICAL|Traceback|Exception|Error:)\b")


def recent_errors(limit: int = 6, since_h: float = 24) -> list[dict[str, Any]]:
    """Dernières erreurs des journaux (fin des fichiers seulement), des dernières `since_h` heures."""
    found: list[dict[str, Any]] = []
    horizon = time.time() - since_h * 3600
    for name, path in _log_files().items():
        try:
            if path.stat().st_mtime < horizon:
                continue
            with path.open("rb") as fh:
                fh.seek(max(0, path.stat().st_size - 200_000))
                lines = fh.read().decode("utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            if _ERROR.search(line) and "All connection attempts failed" not in line:
                stamp = re.match(r"^(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2})", line)
                if stamp:
                    try:
                        if datetime.fromisoformat(stamp.group(1).replace(" ", "T")).timestamp() < horizon:
                            continue
                    except ValueError:
                        pass
                found.append({"service": name, "line": line.strip()[:240], "at": stamp.group(1) if stamp else None})
    return found[-limit:]


_quota_cache: tuple[float, dict[str, Any] | None] = (0.0, None)


async def github_quota() -> dict[str, Any] | None:
    """Quota GraphQL du compte gh (partagé avec les sessions Claude), relu au plus toutes les 5 min."""
    global _quota_cache
    if not settings.work.enabled:
        return None
    if time.time() - _quota_cache[0] < 300:
        return _quota_cache[1]
    code, out = await oskit.run(shutil.which("gh", path=oskit.tool_path()) or "gh", "api", "rate_limit", timeout=10)
    info = None
    if code == 0:
        try:
            g = json.loads(out)["resources"]["graphql"]
            info = {"remaining": g["remaining"], "limit": g["limit"],
                    "reset_in_min": max(0, int((g["reset"] - time.time()) / 60))}
        except (ValueError, KeyError):
            info = None
    _quota_cache = (time.time(), info)
    return info


def _git_version() -> str | None:
    head = ROOT / ".git" / "HEAD"
    try:
        ref = head.read_text().strip()
        if ref.startswith("ref: "):
            sha = (ROOT / ".git" / ref[5:]).read_text().strip()
        else:
            sha = ref
        return sha[:7]
    except OSError:
        return None


async def health() -> dict[str, Any]:
    disk = shutil.disk_usage(settings.data_path)
    sizes = {name: round((settings.data_path / name).stat().st_size / 1e6, 2)
             for name in _DATABASES if (settings.data_path / name).is_file()}
    group = await services.group_status()
    last = backups()
    return {
        "version": _git_version(),
        "services": {k: v for k, v in group.items() if k != "docker"},
        "errors": recent_errors(),
        "github": await github_quota(),
        "disk": {"free_gb": round(disk.free / 1e9, 1), "total_gb": round(disk.total / 1e9, 1)},
        "databases_mb": sizes,
        "backups": last[:KEEP],
        "backup_late": not last or datetime.now() - datetime.fromtimestamp(last[0]["at"]) > timedelta(days=2),
    }
