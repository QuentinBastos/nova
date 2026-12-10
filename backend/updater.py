"""Mise à jour en un clic (Réglages) : y a-t-il du nouveau, lancer scripts/update.sh, suivre son état.

Le script tourne détaché du backend (nouvelle session) : il relance lui-même les services à la fin, backend
compris, et revient à la version d'avant si une étape échoue. Sous Windows et dans Docker, la mise à jour
se fait autrement (install.ps1, docker compose) : l'interface le dit.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

from . import oskit
from .config import ROOT, settings

SCRIPT = ROOT / "scripts" / "update.sh"


def _status_file() -> Path:
    return settings.data_path / "update-status.json"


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
    return await oskit.run("git", "-C", str(ROOT), *args, timeout=timeout)


async def check() -> dict[str, Any]:
    ok, why = supported()
    code, current = await _git("rev-parse", "--short", "HEAD")
    out: dict[str, Any] = {"supported": ok, "reason": why, "current": current.strip() if code == 0 else None}
    if not ok:
        return out
    _, branch = await _git("rev-parse", "--abbrev-ref", "HEAD")
    _, url = await _git("remote", "get-url", "origin")
    https = url.strip().replace("git@github.com:", "https://github.com/")
    code, err = await _git("fetch", "-q", https, branch.strip())
    if code != 0:
        code, err = await _git("fetch", "-q", "origin", branch.strip())
    if code != 0:
        out.update(error=f"Dépôt injoignable : {err.strip()[:160]}")
        return out
    _, behind = await _git("rev-list", "--count", "HEAD..FETCH_HEAD")
    _, ahead = await _git("rev-list", "--count", "FETCH_HEAD..HEAD")
    _, log = await _git("log", "--format=%h %s", "-n", "10", "HEAD..FETCH_HEAD")
    _, dirty = await _git("status", "--porcelain", "--untracked-files=no")
    out.update(
        behind=int(behind.strip() or 0), ahead=int(ahead.strip() or 0),
        commits=[line for line in log.splitlines() if line.strip()],
        dirty=bool(dirty.strip()),
    )
    return out


def start(busy: int = 0) -> dict[str, Any]:
    """`busy` : tours en cours dans le backend (sessions « Confier à Claude » comprises). Le redémarrage de la fin
    les couperait, et une session qui modifie ce dépôt pendant la mise à jour pourrait perdre son travail."""
    ok, why = supported()
    if not ok:
        raise RuntimeError(why)
    if busy:
        raise RuntimeError(f"{busy} tâche{'s' if busy > 1 else ''} en cours (sessions Claude comprises) : "
                           "attends la fin ou arrête-les avant de mettre à jour, Nova redémarre à la fin")
    current = status()
    if current.get("state") == "running" and time.time() - float(current.get("at") or 0) < 1800:
        raise RuntimeError("Une mise à jour est déjà en cours")
    env = os.environ | {"NOVA_DATA_DIR": str(settings.data_path), "PATH": oskit.tool_path()}
    # Nouvelle session : le script survit au redémarrage du backend qu'il provoque lui-même.
    subprocess.Popen(["/bin/bash", str(SCRIPT)], cwd=ROOT, env=env, start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _status_file().write_text(json.dumps({"state": "running", "at": time.time(),
                                          "message": "Mise à jour lancée"}), encoding="utf-8")
    return {"ok": True}


def status() -> dict[str, Any]:
    try:
        return json.loads(_status_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"state": "none"}
