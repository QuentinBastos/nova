"""Entretien : sauvegarde de nuit et état de santé de la machine maison.

Sauvegarde : chaque nuit (3 h 30) ou à la demande, une copie cohérente des bases (conversations, todo et
journal des tickets, par l'API de sauvegarde de SQLite, même pendant l'écriture), des appareils appairés, des
abonnements aux notifications et de la configuration locale, dans <données>/backups/AAAA-MM-JJ. Les 7
dernières sont gardées. Les clés cloud (cloud.env) et le jeton d'alimentation du PC (power_token) y sont aussi,
en chmod 600 comme la clé VAPID. La mémoire n'y est pas (c'est un
dossier que tu synchronises déjà), sauf les notes prises dans le Studio (« Prises de notes » : texte, transcription, photos),
qui n'existent nulle part ailleurs ; un fichier inchangé d'un jour à l'autre n'y prend pas de place en plus. Une sauvegarde ratée est notée (erreur et heure, montrées dans Réglages > Entretien) et retentée une heure
plus tard, pas toutes les 5 minutes.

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
import threading
import time
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import oskit, services
from .config import LOCAL_CONFIG_PATH, ROOT, settings

log = logging.getLogger("nova.maintenance")

KEEP = 7
BACKUP_AT = (3, 30)
_DATABASES = ("nova.sqlite3", "tasks.db")
_FILES = ("devices.json", "push_subscriptions.json", "vapid_private.pem", "board-cache.json", "cloud.env")
RETRY_S = 3600            # sauvegarde de nuit ratée : nouvel essai une heure plus tard
ERROR_KEY = "backup_error"   # kv : dernière erreur de sauvegarde {"error", "at"}, None après une réussite
_DEBRIS = re.compile(r"\.(\d{4}-\d{2}-\d{2})\.(tmp|old)")


def backups_dir() -> Path:
    return settings.data_path / "backups"


DB_WAIT_S = 120   # base verrouillée par une autre écriture : au-delà, la sauvegarde échoue (et sera retentée)


def _copy_db(src: Path, dst: Path) -> None:
    # closing() : « with sqlite3.connect » valide la transaction mais ne ferme pas la base. Sous Windows, un fichier
    # resté ouvert empêche de renommer ou supprimer le dossier de la sauvegarde (deuxième sauvegarde du jour).
    deadline = time.monotonic() + DB_WAIT_S

    def progress(status: int, _remaining: int, _total: int) -> None:
        # SQLite réessaie sans fin tant que la base est verrouillée : le bouton Sauvegarder restait bloqué.
        if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) and time.monotonic() > deadline:
            raise TimeoutError(f"{src.name} verrouillée depuis plus de {DB_WAIT_S} s")

    with closing(sqlite3.connect(src)) as source, closing(sqlite3.connect(dst)) as target:
        source.backup(target, pages=256, progress=progress)


# Bouton « Sauvegarder » depuis deux appareils, ou pendant la sauvegarde de nuit : les deux partageraient le
# dossier temporaire du jour et se détruiraient l'une l'autre. Les deux passent par un fil de ce processus.
_BACKUP_LOCK = threading.Lock()


def backup_now(memory: Any = None) -> dict[str, Any]:
    """Copie du jour (remplace celle du même jour), puis ne garde que les KEEP plus récentes. Avec `memory`,
    la dernière erreur (ou son absence après une réussite) est notée pour Réglages > Entretien."""
    with _BACKUP_LOCK:
        try:
            result = _backup_now()
        except Exception as exc:
            if memory is not None:
                memory.kv_set(ERROR_KEY, {"error": f"{type(exc).__name__}: {exc}"[:300], "at": time.time()})
            raise
    if memory is not None:
        memory.kv_set(ERROR_KEY, None)
    return result


def _prune_debris(root: Path, day: str) -> None:
    """Dossiers .<jour>.tmp / .<jour>.old laissés par une sauvegarde interrompue (arrêt, disque plein) les jours
    précédents : jamais repris, ils s'accumulaient."""
    for p in root.iterdir():
        m = _DEBRIS.fullmatch(p.name)
        if m and m.group(1) != day:
            final = root / m.group(1)
            if m.group(2) == "old" and p.is_dir() and any(p.iterdir()) and not final.exists():
                p.rename(final)   # arrêt entre les deux renommages : c'est la seule copie de ce jour
                continue
            shutil.rmtree(p, ignore_errors=True)


def _extra_files() -> list[tuple[Path, str]]:
    """Fichiers hors de la liste fixe : le jeton d'alimentation du PC (son chemin vient de la config)."""
    from .config import expand
    return [(expand(settings.desktop.power_token_file), "power_token")]


def _copy_notes(root: Path, day: str, tmp: Path) -> int:
    """Notes prises dans le Studio (texte, transcription, photos ; pas l'audio) : seule partie de la mémoire
    sauvegardée, parce qu'elle n'existe nulle part ailleurs. Un fichier inchangé depuis la copie précédente y
    est lié (lien physique) au lieu d'être recopié : sept jours de copies ne prennent pas sept fois la place."""
    from .notes import root as notes_root

    src_root = notes_root()
    if not src_root.is_dir():
        return 0
    earlier = sorted((p for p in root.iterdir() if p.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.name)
                      and p.name < day), reverse=True)
    before = earlier[0] / "Prises de notes" if earlier else None
    count = 0
    for src in src_root.rglob("*"):
        if not src.is_file() or src.suffix in (".tmp", ".part") or src.name.startswith("."):
            continue
        rel = src.relative_to(src_root)
        dst = tmp / "Prises de notes" / rel
        dst.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        old = before / rel if before else None
        try:
            st = src.stat()
            try:
                if old is not None and old.is_file() and old.stat().st_size == st.st_size \
                        and int(old.stat().st_mtime) == int(st.st_mtime):
                    os.link(old, dst)
                else:
                    shutil.copy2(src, dst)
                    os.chmod(dst, 0o600)
            except FileNotFoundError:
                raise
            except OSError:
                shutil.copy2(src, dst)   # système sans liens physiques : copie simple
                os.chmod(dst, 0o600)
        except FileNotFoundError:
            continue   # page mise à la corbeille ou fichier remplacé pendant la copie : la suite est sauvée
        count += 1
    return count


def _copy_trash(tmp: Path) -> int:
    """Pages mises à la corbeille (30 jours, restaurables) : elles n'existent nulle part ailleurs non plus."""
    from .notes import trash_root

    src_root = trash_root()
    if not src_root.is_dir():
        return 0
    count = 0
    for src in src_root.rglob("*"):
        if not src.is_file() or src.suffix in (".tmp", ".part"):
            continue
        dst = tmp / "Corbeille des notes" / src.relative_to(src_root)
        dst.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            shutil.copy2(src, dst)
            os.chmod(dst, 0o600)
        except FileNotFoundError:
            continue   # restaurée ou purgée pendant la copie
        count += 1
    return count


def _backup_now() -> dict[str, Any]:
    day = datetime.now().strftime("%Y-%m-%d")
    root = backups_dir()
    root.mkdir(parents=True, exist_ok=True)
    os.chmod(root, 0o700)
    _prune_debris(root, day)
    tmp = root / f".{day}.tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()
    try:
        return _fill_and_publish(root, day, tmp)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)   # rien de partiel ne reste derrière une sauvegarde ratée
        previous, final = root / f".{day}.old", root / day
        if previous.is_dir() and not final.exists():   # échec entre les deux renommages : copie du jour remise
            previous.rename(final)
        raise


def _fill_and_publish(root: Path, day: str, tmp: Path) -> dict[str, Any]:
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
    for src, name in _extra_files():
        if src.is_file() and name not in saved:
            shutil.copy2(src, tmp / name)
            saved.append(name)
    for f in tmp.iterdir():
        if f.is_file():
            os.chmod(f, 0o600)
    notes = _copy_notes(root, day, tmp)
    if notes:
        saved.append(f"Prises de notes ({notes} fichiers)")
    trashed = _copy_trash(tmp)
    if trashed:
        saved.append(f"Corbeille des notes ({trashed} fichiers)")
    final = root / day
    # L'ancienne copie du jour est mise de côté avant d'être supprimée : le dossier du jour ne manque jamais.
    previous = root / f".{day}.old"
    shutil.rmtree(previous, ignore_errors=True)
    if final.exists():
        final.rename(previous)
    tmp.rename(final)
    shutil.rmtree(previous, ignore_errors=True)
    # Seuls les jours passés comptent : un dossier daté dans le futur (horloge fausse un jour) ne prend pas la
    # place des vraies copies ; il n'est pas supprimé non plus.
    old = sorted((p for p in root.iterdir() if p.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.name)
                  and p.name <= day), reverse=True)[KEEP:]
    for p in old:
        shutil.rmtree(p, ignore_errors=True)
    size = sum(f.stat().st_size for f in final.rglob("*") if f.is_file())
    log.info("sauvegarde %s : %s fichiers, %.1f Mo", day, len(saved), size / 1e6)
    return {"day": day, "files": saved, "size_mb": round(size / 1e6, 2), "path": str(final)}


def backups() -> list[dict[str, Any]]:
    root = backups_dir()
    if not root.is_dir():
        return []
    out = []
    for p in sorted((p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")), reverse=True):
        try:
            files = [f for f in p.rglob("*") if f.is_file()]
            out.append({"day": p.name, "files": len(files),
                        "size_mb": round(sum(f.stat().st_size for f in files) / 1e6, 2),
                        "at": max((f.stat().st_mtime for f in files), default=p.stat().st_mtime)})
        except FileNotFoundError:  # remplacée ou purgée pendant la lecture
            continue
    return out


async def nightly_once(memory: Any, state: dict[str, Any]) -> None:
    """Un tour de la boucle de nuit. `state` : {"retry_at", "failures"}, gardé d'un tour à l'autre. Après un
    échec, pas de nouvel essai avant RETRY_S, et une seule trace complète dans le journal par série d'échecs."""
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    target = now.replace(hour=BACKUP_AT[0], minute=BACKUP_AT[1], second=0, microsecond=0)
    if now < target or memory.kv_get("backup_day") == today or time.time() < state.get("retry_at", 0.0):
        return
    try:
        await asyncio.to_thread(backup_now, memory)
    except Exception as exc:  # noqa: BLE001 - une sauvegarde ratée ne doit pas tuer la boucle
        state["failures"] = state.get("failures", 0) + 1
        state["retry_at"] = time.time() + RETRY_S
        if state["failures"] == 1:
            log.exception("sauvegarde de nuit impossible, nouvel essai dans une heure")
        else:
            log.warning("sauvegarde de nuit toujours impossible (%s), nouvel essai dans une heure", exc)
        return
    state["failures"], state["retry_at"] = 0, 0.0
    memory.kv_set("backup_day", today)


async def backup_forever(memory: Any) -> None:
    """Une sauvegarde par jour à 3 h 30, rattrapée dans la journée si la machine dormait."""
    state: dict[str, Any] = {}
    while True:
        try:
            await nightly_once(memory, state)
        except Exception:  # noqa: BLE001
            log.exception("sauvegarde de nuit")
        await asyncio.sleep(300)


# ---------------------------------------------------------------- état de santé
def _log_files() -> dict[str, Path]:
    """Journaux des services, selon l'installateur (macOS complet, ou install.sh / install.ps1). Après un changement
    d'installateur, les deux dossiers existent : le journal le plus récent l'emporte."""
    out: dict[str, Path] = {}
    folders = (Path.home() / "Library" / "Logs" / "Nova", settings.data_path / "logs")
    for name in ("backend", "ui", "voice", "livekit", "ollama"):
        found = [f / f"{name}.log" for f in folders if (f / f"{name}.log").is_file()]
        try:
            if found:
                out[name] = max(found, key=lambda p: p.stat().st_mtime)
        except OSError:  # supprimé entre les deux lectures
            continue
    return out


# Niveaux de journal, traces Python, et messages d'exception (« Error: ENOENT », « ValueError: x »).
_ERROR = re.compile(r"\b(ERROR|CRITICAL|Traceback)\b|(Error|Exception):(?:\s|$)")
_BACKEND_DOWN = re.compile(rf"(ECONNREFUSED|ECONNRESET|socket hang up)[^\n]*:{settings.server.port}\b"
                           rf"|Failed to proxy http://127\.0\.0\.1:{settings.server.port}/")
_STAMP = re.compile(r"^(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2})")


def recent_errors(limit: int = 6, since_h: float = 24) -> list[dict[str, Any]]:
    """Dernières erreurs des journaux (fin des fichiers seulement), des dernières `since_h` heures."""
    found: list[tuple[str, dict[str, Any]]] = []
    horizon = time.time() - since_h * 3600
    for name, path in _log_files().items():
        try:
            mtime = path.stat().st_mtime
            if mtime < horizon:
                continue
            with path.open("rb") as fh:
                fh.seek(max(0, path.stat().st_size - 200_000))
                lines = fh.read().decode("utf-8", errors="replace").splitlines()
        except OSError:
            continue
        # Une ligne sans horodatage (suite d'une trace, message d'exception) prend celui de la dernière ligne
        # horodatée au-dessus : une vieille trace ne passe plus pour récente. Un journal sans aucun horodatage
        # (interface) n'est borné que par sa date de modification.
        last: str | None = None
        for line in lines:
            stamp = _STAMP.match(line)
            if stamp:
                last = stamp.group(1)
            if not _ERROR.search(line) or "All connection attempts failed" in line:
                continue
            # L'interface qui n'a pas joint le backend pendant qu'il redémarrait (mise à jour, relance) : sans
            # intérêt ici, puisque cette liste n'est lisible que backend en marche.
            if name == "ui" and _BACKEND_DOWN.search(line):
                continue
            if last:
                try:
                    if datetime.fromisoformat(last.replace(" ", "T")).timestamp() < horizon:
                        continue
                except ValueError:
                    pass
            order = (last or datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S")).replace("T", " ")
            found.append((order, {"service": name, "line": line.strip()[:240], "at": last}))
    found.sort(key=lambda e: e[0])  # tri stable : dans l'ordre du temps, puis du fichier
    return [e for _, e in found[-limit:]]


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
    git = ROOT / ".git"
    try:
        ref = (git / "HEAD").read_text().strip()
        if not ref.startswith("ref: "):
            return ref[:7]
        name = ref[5:]
        loose = git / name
        if loose.is_file():
            return loose.read_text().strip()[:7]
        # Références empaquetées par git gc / git pack-refs : plus de fichier par branche.
        for line in (git / "packed-refs").read_text().splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1] == name:
                return parts[0][:7]
    except OSError:
        pass
    return None


async def health(memory: Any = None) -> dict[str, Any]:
    disk = shutil.disk_usage(settings.data_path)
    sizes = {name: round((settings.data_path / name).stat().st_size / 1e6, 2)
             for name in _DATABASES if (settings.data_path / name).is_file()}
    group = await services.group_status()
    last = backups()
    return {
        "version": _git_version(),
        "services": {k: v for k, v in group.items() if k != "docker"},
        "errors": recent_errors(),
        "logs_found": bool(_log_files()),  # faux en Docker : journaux sur la sortie standard, pas « aucune erreur »
        "github": await github_quota(),
        "disk": {"free_gb": round(disk.free / 1e9, 1), "total_gb": round(disk.total / 1e9, 1)},
        "databases_mb": sizes,
        "backups": last[:KEEP],
        "backup_late": not last or datetime.now() - datetime.fromtimestamp(last[0]["at"]) > timedelta(days=2),
        "backup_error": memory.kv_get(ERROR_KEY) if memory is not None else None,
    }
