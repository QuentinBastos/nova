"""Nova Studio (native_app/) : ce que la machine maison a construit, et sa distribution aux appareils.

scripts/build_native.sh construit l'appli (APK Android signé, appli Mac installée à sa place, installateur Windows
récupéré de la CI GitHub) et écrit
<données>/native/manifest.json : empreinte des sources (`build`, git rev-parse HEAD:native_app), version, et pour
chaque plateforme le fichier, sa taille et son sha256. Le backend :
- publie ce manifeste (GET /api/native) : le Studio le compare à l'appli qui l'affiche (window.__novaShell) ;
- donne un ticket à usage unique (5 min, un seul fichier) pour télécharger un fichier : l'appli (Android,
  Windows) le télécharge elle-même, sans le cookie de l'appareil (src/update.rs), et vérifie le sha256 du manifeste ;
- lance une reconstruction à la demande (Réglages > Nova Studio), détachée, avec son propre état.
Le dépôt GitHub reste privé : aucun jeton ne quitte la machine maison, tout passe par Tailscale.
"""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import time
from pathlib import Path
from typing import Any

from . import oskit
from .config import ROOT, settings

SCRIPT = ROOT / "scripts" / "build_native.sh"
TICKET_TTL_S = 300
BUILD_STALE_S = 3600   # une construction plus longue est abandonnée (script tué, machine éteinte)
_tickets: dict[str, tuple[str, float]] = {}


def native_dir() -> Path:
    return settings.data_path / "native"


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def source_build() -> str:
    """Empreinte des sources actuelles de l'appli (ce que la prochaine construction produirait)."""
    try:
        out = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD:native_app"], capture_output=True,
                             text=True, timeout=10, env=os.environ | {"GIT_OPTIONAL_LOCKS": "0"})
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.strip() if out.returncode == 0 else ""


def files() -> dict[str, dict[str, Any]]:
    """Fichiers servis, par nom : seulement ceux du manifeste, présents, de la bonne taille."""
    out: dict[str, dict[str, Any]] = {}
    for platform, entry in (manifest_file().get("platforms") or {}).items():
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("file") or "")
        path = native_dir() / name
        if name and "/" not in name and "\\" not in name and not name.startswith(".") and path.is_file() \
                and path.stat().st_size == entry.get("size"):
            out[name] = {**entry, "platform": platform}
    return out


def manifest_file() -> dict[str, Any]:
    return _read_json(native_dir() / "manifest.json")


def build_status() -> dict[str, Any]:
    status = _read_json(native_dir() / "build-status.json") or {"state": "none"}
    if status.get("state") == "running" and time.time() - float(status.get("at") or 0) >= BUILD_STALE_S:
        status = {**status, "state": "failed", "message": "Construction interrompue (machine éteinte ou script arrêté)"}
    return status


def manifest() -> dict[str, Any]:
    """Ce que le Studio compare à l'appli : construit (par plateforme), sources actuelles, construction en cours."""
    m = manifest_file()
    served = files()
    platforms = {}
    for platform, entry in (m.get("platforms") or {}).items():
        if not isinstance(entry, dict):
            continue
        name = entry.get("file")
        if name and name not in served:
            continue   # fichier annoncé mais absent ou tronqué : pas proposé
        platforms[platform] = {k: entry.get(k) for k in ("build", "version", "version_code", "file", "size", "sha256",
                                                          "at", "installed")}
    return {
        "platforms": platforms,
        "source_build": source_build(),
        "status": build_status(),
        "supported": supported()[0],
        "reason": supported()[1],
    }


def supported() -> tuple[bool, str]:
    if not oskit.IS_MAC:
        return False, "Nova Studio se construit sur une machine maison sous macOS (scripts/build_native.sh)"
    if not SCRIPT.is_file():
        return False, "scripts/build_native.sh introuvable"
    return True, ""


def new_ticket(name: str) -> dict[str, Any]:
    """Ticket à usage unique pour télécharger `name` (un fichier du manifeste) pendant 5 minutes."""
    if name not in files():
        raise LookupError("Fichier inconnu : la machine maison ne l'a pas construit")
    now = time.time()
    for key, (_, expires) in list(_tickets.items()):
        if expires < now:
            _tickets.pop(key, None)
    token = secrets.token_urlsafe(24)
    _tickets[token] = (name, now + TICKET_TTL_S)
    return {"ticket": token, "expires_in": TICKET_TTL_S}


def ticket_valid(name: str, token: str | None) -> bool:
    entry = _tickets.get(token or "")
    return bool(entry) and entry[0] == name and entry[1] >= time.time()


def use_ticket(name: str, token: str | None) -> Path:
    """Consomme le ticket et renvoie le fichier à servir. LookupError si refusé."""
    if not ticket_valid(name, token):
        raise LookupError("Ticket absent, expiré ou déjà utilisé")
    _tickets.pop(token or "", None)
    served = files()
    if name not in served:
        raise LookupError("Fichier inconnu")
    return native_dir() / name


def start_build(force: bool = False) -> dict[str, Any]:
    """Lance scripts/build_native.sh détaché (Android, et l'appli Mac si elle est installée)."""
    ok, why = supported()
    if not ok:
        raise RuntimeError(why)
    if build_status().get("state") == "running":
        raise RuntimeError("Une construction de Nova Studio est déjà en cours")
    native_dir().mkdir(parents=True, exist_ok=True)
    env = os.environ | {"NOVA_DATA_DIR": str(settings.data_path), "PATH": oskit.tool_path(),
                        "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}
    subprocess.Popen(["/bin/bash", str(SCRIPT), *(["--force"] if force else [])], cwd=ROOT, env=env,
                     start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)
    (native_dir() / "build-status.json").write_text(
        json.dumps({"state": "running", "at": time.time(), "message": "Construction lancée"}), encoding="utf-8")
    return {"ok": True}
