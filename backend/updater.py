"""Mise à jour en un clic (Réglages) : y a-t-il du nouveau, lancer scripts/update.sh, suivre son état.

Le script tourne détaché du backend (nouvelle session) : il relance lui-même les services à la fin, backend
compris, et revient à la version d'avant si une étape échoue. Sous Windows et dans Docker, la mise à jour
se fait autrement (install.ps1, docker compose) : l'interface le dit.

Le backend regarde aussi tout seul, une fois par heure, s'il y a du nouveau (check_forever) : le Studio le signale
sur le bouton Réglages, et une notification part une seule fois par nouvelle version. Après une mise à jour
réussie, « Revenir à la version précédente » (rollback) défait la dernière, tant que rien n'a changé depuis.
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import os
import subprocess
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from . import native, oskit
from .config import ROOT, settings

SCRIPT = ROOT / "scripts" / "update.sh"
CHECK_EVERY_S = 3600
log = logging.getLogger("nova.updater")
# Dernière vérification réussie (bouton ou boucle horaire), relue par le Studio sans refaire de git fetch.
_last: dict[str, Any] = {}
# Dernier échec, s'il est plus récent que la dernière réussite : Entretien le montre au lieu d'un « à jour » périmé.
_failure: dict[str, Any] = {}
_GIT_ENV = {"GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}
RUNNING_STALE_S = 1800   # un état « running » plus vieux : script tué (machine éteinte), plus rien ne tourne


def _status_file() -> Path:
    return settings.data_path / "update-status.json"


def _previous_file() -> Path:
    """Écrit par update.sh après une mise à jour réussie : {"from", "to", "at"}."""
    return settings.data_path / "update-previous.json"


def _notified_file() -> Path:
    return settings.data_path / "update-notified"


def supported() -> tuple[bool, str]:
    if oskit.IS_WIN:
        return False, "Sous Windows : relance scripts/install.ps1 pour mettre Nova à jour"
    if not (ROOT / ".git").exists():
        return False, ("Installation sans dépôt git (Docker ?) : sur l'hôte, dans le dossier de Nova, "
                       "git pull puis docker compose up -d --build")
    if not SCRIPT.is_file():
        return False, "scripts/update.sh introuvable"
    return True, ""


async def _git(*args: str, timeout: float = 30) -> tuple[int, str]:
    # Jamais de demande d'identifiants au terminal : le backend n'en a pas, git attendrait jusqu'au délai.
    # Sans verrou facultatif : la vérification horaire (git status) ne fait pas échouer un commit lancé au même moment.
    return await oskit.run("git", "-C", str(ROOT), *args, timeout=timeout, env=_GIT_ENV)


async def check() -> dict[str, Any]:
    ok, why = supported()
    code, current = await _git("rev-parse", "--short", "HEAD")
    out: dict[str, Any] = {"supported": ok, "reason": why, "current": current.strip() if code == 0 else None}
    if not ok:
        return out
    _, branch = await _git("rev-parse", "--abbrev-ref", "HEAD")
    _, url = await _git("remote", "get-url", "origin")
    # Le service n'a pas l'agent SSH : adresse HTTPS d'abord (identifiants de gh, dépôt privé compris), puis origin.
    https = url.strip().replace("git@github.com:", "https://github.com/")
    code, first = await _git("fetch", "-q", https, branch.strip())
    err = ""
    if code != 0:
        code, err = await _git("fetch", "-q", "origin", branch.strip())
    if code != 0:
        detail = err.strip() or first.strip()
        out.update(error=f"Dépôt injoignable : {detail[:160]}")
        _failure.update(error=out["error"], at=time.time())
        return out
    _, remote = await _git("rev-parse", "--short", "FETCH_HEAD")
    _, behind = await _git("rev-list", "--count", "HEAD..FETCH_HEAD")
    _, ahead = await _git("rev-list", "--count", "FETCH_HEAD..HEAD")
    _, log = await _git("log", "--format=%h %s", "-n", "10", "HEAD..FETCH_HEAD")
    _, dirty = await _git("status", "--porcelain", "--untracked-files=no")
    out.update(
        behind=int(behind.strip() or 0), ahead=int(ahead.strip() or 0),
        commits=[line for line in log.splitlines() if line.strip()],
        dirty=bool(dirty.strip()), remote=remote.strip(), checked_at=time.time(),
    )
    _last.clear()
    _last.update(out)
    _failure.clear()
    return out


@functools.cache
def version() -> str | None:
    """Version de Nova en service (commit court), lue une fois : une mise à jour relance le backend. Donnée par
    /api/health, route ouverte, pour la page « Diagnostic » de Nova Studio. None sans dépôt git (Docker)."""
    if not (ROOT / ".git").exists():
        return None
    try:
        out = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True,
                             text=True, timeout=10, env={**os.environ, **_GIT_ENV})
    except (OSError, subprocess.SubprocessError):
        return None
    return (out.stdout.strip() or None) if out.returncode == 0 else None


def cached() -> dict[str, Any]:
    """Dernière vérification réussie connue (aucun accès réseau, aucun git), et l'échec qui l'a suivie s'il y en a un."""
    out = dict(_last)
    if _failure:
        out.update(check_error=_failure["error"], check_error_at=_failure["at"])
    return out


def running() -> bool:
    """Une mise à jour ou un retour tourne vraiment (un « running » de plus de 30 min est abandonné)."""
    current = status()
    return current.get("state") == "running" and time.time() - float(current.get("at") or 0) < RUNNING_STALE_S


def can_update(info: dict[str, Any]) -> bool:
    """Le bouton « Mettre à jour » marcherait : nouveautés, ni modifications locales ni commits non poussés."""
    return (bool(info.get("supported")) and not info.get("error") and not info.get("dirty")
            and not info.get("ahead") and int(info.get("behind") or 0) > 0)


async def check_forever(on_new: Callable[[dict[str, Any]], Awaitable[None]]) -> None:
    """Vérification toutes les heures. `on_new` est appelé une seule fois par nouvelle version distante (son
    commit est retenu dans <données>/update-notified), et seulement si la mise à jour est possible en un clic."""
    await asyncio.sleep(60)   # après le démarrage : pas de git fetch pendant que les services se relancent
    while True:
        try:
            if not running():
                info = await check()
                remote = str(info.get("remote") or "")
                if can_update(info) and remote and remote != _read(_notified_file()):
                    _notified_file().write_text(remote, encoding="utf-8")
                    await on_new(info)
        except Exception:  # noqa: BLE001 - une vérification ratée ne coupe pas la boucle
            log.exception("vérification des mises à jour")
        await asyncio.sleep(CHECK_EVERY_S)


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def previous() -> dict[str, Any] | None:
    """Version d'avant la dernière mise à jour réussie, si Nova est toujours exactement sur celle-ci."""
    try:
        prev = json.loads(_previous_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(prev, dict) or not prev.get("from") or not prev.get("to"):
        return None
    try:
        head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True,
                              text=True, timeout=10, env=os.environ | _GIT_ENV).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    if not head or not (head.startswith(prev["to"]) or prev["to"].startswith(head)):
        return None   # Nova a changé depuis (autre mise à jour, commit local) : plus de retour possible
    return {"from": prev["from"], "to": prev["to"], "at": prev.get("at")}


def start(busy: int = 0) -> dict[str, Any]:
    """`busy` : tours en cours dans le backend (sessions « Confier à Claude » comprises). Le redémarrage de la fin
    les couperait, et une session qui modifie ce dépôt pendant la mise à jour pourrait perdre son travail."""
    return _launch([], "Mise à jour lancée", busy, "mettre à jour")


def rollback(busy: int = 0) -> dict[str, Any]:
    """Revient à la version d'avant la dernière mise à jour (update.sh --rollback), mêmes garde-fous."""
    prev = previous()
    if not prev:
        raise RuntimeError("Pas de version précédente : Nova a changé depuis la dernière mise à jour")
    return _launch(["--rollback"], f"Retour à la version {prev['from']} lancé", busy, "revenir en arrière")


def _launch(args: list[str], message: str, busy: int, action: str) -> dict[str, Any]:
    ok, why = supported()
    if not ok:
        raise RuntimeError(why)
    if busy:
        raise RuntimeError(f"{busy} tâche{'s' if busy > 1 else ''} en cours (sessions Claude comprises) : "
                           f"attends la fin ou arrête-les avant de {action}, Nova redémarre à la fin")
    if running():
        raise RuntimeError("Une mise à jour est déjà en cours")
    # Nova Studio se construit depuis native_app/ : changer les sources en pleine construction mélangerait deux
    # versions dans l'appli publiée.
    if native.build_status().get("state") == "running":
        raise RuntimeError("Nova Studio est en train de se reconstruire (quelques minutes) : attends la fin")
    env = os.environ | _GIT_ENV | {"NOVA_DATA_DIR": str(settings.data_path), "PATH": oskit.tool_path()}
    # Nouvelle session : le script survit au redémarrage du backend qu'il provoque lui-même.
    subprocess.Popen(["/bin/bash", str(SCRIPT), *args], cwd=ROOT, env=env, start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _status_file().write_text(json.dumps({"state": "running", "at": time.time(), "message": message}),
                              encoding="utf-8")
    return {"ok": True}


def status() -> dict[str, Any]:
    try:
        return json.loads(_status_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"state": "none"}
