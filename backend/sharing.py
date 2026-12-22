"""Fichiers partagés depuis le téléphone (« Partager > Nova » de l'appli Android : photo, PDF, document).

L'appli les dépose ici (POST /api/share/files), puis la page de partage du Studio propose quoi en faire : les
garder dans la mémoire (dossier Partages, comme les liens et les textes) ou les joindre à un ticket. Un fichier
laissé sans suite est effacé au bout de 24 heures.
"""

from __future__ import annotations

import re
import secrets
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from . import work
from .config import settings

MAX_BYTES = 50 * 1024 * 1024
MAX_PENDING_BYTES = 1024 * 1024 * 1024
TTL_S = 24 * 3600
_ID = re.compile(r"^[0-9a-f]{16}$")


def _folder() -> Path:
    return settings.data_path / "shared"


def cleanup() -> None:
    now = time.time()
    root = _folder()
    if not root.is_dir():
        return
    for d in root.iterdir():
        try:
            if d.is_dir() and now - d.stat().st_mtime > TTL_S:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            continue


def put(name: str, data: bytes) -> dict[str, Any]:
    """Dépose un fichier partagé ; rend son identifiant (16 caractères hexadécimaux), son nom et sa taille."""
    if not data:
        raise ValueError("Fichier vide")
    if len(data) > MAX_BYTES:
        raise ValueError(f"Fichier trop gros (plus de {MAX_BYTES // (1024 * 1024)} Mo)")
    cleanup()
    # Fichiers en attente (24 h) bornés en tout : un appareil ne peut pas remplir le disque à coups de partages.
    pending = sum(f.stat().st_size for f in _folder().glob("*/*") if f.is_file()) if _folder().is_dir() else 0
    if pending + len(data) > MAX_PENDING_BYTES:
        raise ValueError("Trop de fichiers partagés en attente : range ou supprime les précédents")
    fid = secrets.token_hex(8)
    d = _folder() / fid
    d.mkdir(parents=True, mode=0o700)
    target = work._free_name(d, name or "fichier")
    target.write_bytes(data)
    return {"id": fid, "name": target.name, "size": len(data)}


def _path(fid: str) -> Path:
    if not _ID.match(fid or ""):
        raise LookupError("Fichier partagé inconnu")
    d = _folder() / fid
    files = [f for f in d.iterdir() if f.is_file()] if d.is_dir() else []
    if not files:
        raise LookupError("Fichier partagé introuvable (plus de 24 h ?)")
    return files[0]


def info(ids: list[str]) -> list[dict[str, Any]]:
    out = []
    for fid in ids[:10]:
        try:
            p = _path(fid)
        except LookupError:
            continue
        out.append({"id": fid, "name": p.name, "size": p.stat().st_size})
    return out


def keep(fid: str) -> dict[str, Any]:
    """Range le fichier dans la mémoire de Nova (dossier Partages), daté comme les notes partagées."""
    src = _path(fid)
    folder = settings.memory_path / "Partages"
    folder.mkdir(parents=True, exist_ok=True)
    target = work._free_name(folder, f"{datetime.now():%Y-%m-%d-%H%M}-{src.name}")
    shutil.move(str(src), target)
    shutil.rmtree(src.parent, ignore_errors=True)
    return {"name": target.name, "path": str(target)}


def to_ticket(fid: str, number: int) -> dict[str, Any]:
    """Joint le fichier au ticket (comme un glisser-déposer sur sa fiche)."""
    src = _path(fid)
    saved = work.ticket_save_file(number, src.name, src.read_bytes())
    shutil.rmtree(src.parent, ignore_errors=True)
    return saved
