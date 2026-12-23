"""Appareils appairés : jeton par appareil, code d'appairage, clés API.

- Le navigateur de la machine maison (Studio ouvert sur http://127.0.0.1:8430) s'appaire seul.
- Un autre appareil (téléphone, autre ordinateur) entre un code à 6 chiffres affiché sur un appareil déjà
  appairé (Réglages > Appareils) ou donné par `python -m backend.devices code` ; il reçoit un jeton gardé
  dans un cookie HttpOnly.
- Les clients Ollama / OpenAI (Enchanted, scripts) utilisent une clé API : `Authorization: Bearer <clé>`.
- L'app de la barre des menus et les outils locaux lisent `~/.nova/app_token` (chmod 600), l'agent vocal
  `~/.nova/voice_token` (il n'ouvre que /v1/).

Seule l'empreinte SHA-256 des jetons est gardée (`~/.nova/devices.json`) : le fichier ne permet pas de se
faire passer pour un appareil.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .config import settings
from .texte import printable

COOKIE = "nova_device"
CODE_TTL_S = 600
CODE_MAX_TRIES = 5          # erreurs par client et par code
CODE_MAX_TRIES_TOTAL = 30   # erreurs, tous clients confondus, avant que le code meure
_SEEN_EVERY_S = 300

class DevicesUnreadable(RuntimeError):
    """devices.json existe mais ne se lit pas : rien n'est écrit par-dessus."""


_lock = threading.Lock()
_code: dict[str, Any] | None = None   # {"id", "code", "expires", "tries", "by_client"}
# Fin du dernier code affiché ({"id", "state"}) : l'écran qui le montre sait s'il a servi ou s'il est épuisé.
_code_end: dict[str, str] = {}


def _store() -> Path:
    return settings.data_path / "devices.json"


def _app_token_path() -> Path:
    return settings.data_path / "app_token"


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


_cache: tuple[float, list[dict[str, Any]]] | None = None


def _load() -> list[dict[str, Any]]:
    """Liste des appareils, relue seulement quand le fichier change (appelée à chaque requête)."""
    global _cache
    path = _store()
    try:
        mtime = path.stat().st_mtime
    except FileNotFoundError:
        return []
    if _cache is not None and _cache[0] == mtime:
        return [dict(d) for d in _cache[1]]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        # Fichier illisible (corrompu, verrouillé par un antivirus) : on ne le traite JAMAIS comme vide, sinon
        # la prochaine écriture effacerait tous les appareils. Les accès sont refusés tant qu'il l'est.
        raise DevicesUnreadable(f"{path} illisible : {exc}") from exc
    devices = data if isinstance(data, list) else []
    _cache = (mtime, devices)
    return [dict(d) for d in devices]


def _write_private(path: Path, text: str) -> None:
    """Écrit un fichier privé (600) sans qu'il soit jamais lisible par d'autres, même un instant."""
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, 0o600)   # au cas où un .tmp ancien existait avec d'autres droits
    os.replace(tmp, path)


def _save(devices: list[dict[str, Any]]) -> None:
    _write_private(_store(), json.dumps(devices, ensure_ascii=False, indent=1))
    global _cache
    _cache = None


def _public(d: dict[str, Any]) -> dict[str, Any]:
    return {k: d.get(k) for k in ("id", "label", "kind", "created", "last_seen", "app")}


def register(label: str, kind: str = "browser") -> tuple[str, dict[str, Any]]:
    """Nouveau jeton pour un appareil. Rend (jeton en clair, une seule fois ; fiche publique)."""
    token = secrets.token_urlsafe(32)
    now = time.time()
    label = "".join(c for c in label if printable(c)).strip()
    device = {"id": secrets.token_hex(6), "label": (label or "Appareil")[:60], "kind": kind,
              "hash": _hash(token), "created": now, "last_seen": now}
    with _lock:
        devices = _load()
        devices.append(device)
        _save(devices)
    return token, _public(device)


def verify(token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    digest = _hash(token)
    with _lock:
        try:
            devices = _load()
        except DevicesUnreadable:
            return None
        for d in devices:
            if hmac.compare_digest(d.get("hash", ""), digest):
                now = time.time()
                if now - float(d.get("last_seen") or 0) > _SEEN_EVERY_S:
                    d["last_seen"] = now
                    _save(devices)
                return _public(d)
    return None


def listing() -> list[dict[str, Any]]:
    with _lock:
        try:
            return [_public(d) for d in _load()]
        except DevicesUnreadable:
            return []


def known_ids() -> set[str] | None:
    """Ids des appareils appairés ; None si devices.json est illisible (on ne sait pas)."""
    with _lock:
        try:
            return {str(d.get("id")) for d in _load()}
        except DevicesUnreadable:
            return None


def rename(device_id: str, label: str) -> dict[str, Any] | None:
    # Caractères de contrôle retirés (un NUL ou un retour à la ligne cassait l'affichage de la liste).
    label = "".join(c for c in label if printable(c)).strip()[:60]
    if not label:
        raise ValueError("Nom d'appareil vide")
    with _lock:
        devices = _load()
        for d in devices:
            if d.get("id") == device_id:
                d["label"] = label
                _save(devices)
                return _public(d)
    return None


def set_app(device_id: str, app: dict[str, Any]) -> bool:
    """Version de Nova Studio installée sur cet appareil, dite par l'appli à son ouverture. Écrite seulement si elle
    a changé."""
    with _lock:
        devices = _load()
        for d in devices:
            if d.get("id") == device_id:
                if d.get("app") != app:
                    d["app"] = app
                    _save(devices)
                return True
    return False


def revoke(device_id: str) -> bool:
    with _lock:
        devices = _load()
        kept = [d for d in devices if d.get("id") != device_id]
        if len(kept) == len(devices):
            return False
        _save(kept)
        return True


def new_code() -> dict[str, Any]:
    """Code à 6 chiffres, valable 10 minutes et 5 essais ; un nouveau code remplace l'ancien."""
    global _code
    code = f"{secrets.randbelow(1_000_000):06d}"
    code_id = secrets.token_hex(6)
    with _lock:
        _code = {"id": code_id, "code": code, "expires": time.time() + CODE_TTL_S, "tries": 0,
                 "by_client": {}}
        _code_end.clear()
    return {"code": code, "expires_in": CODE_TTL_S, "id": code_id}


def _end_code(state: str) -> None:
    """Le code courant meurt (sous _lock) : on garde pourquoi, pour l'écran qui l'affiche."""
    global _code
    if _code is not None:
        _code_end.clear()
        _code_end.update(id=_code["id"], state=state)
    _code = None


def code_state(code_id: str) -> str:
    """État du code `code_id` : active, used (appareil appairé), exhausted (trop d'erreurs, il en faut un
    autre), expired, ou gone (remplacé par un code plus récent)."""
    with _lock:
        if _code is not None and _code["id"] == code_id:
            if time.time() > _code["expires"]:
                _end_code("expired")
            else:
                return "active"
        if _code_end.get("id") == code_id:
            return _code_end["state"]
    return "gone"


def claim(code: str, label: str, client: str = "") -> tuple[str, dict[str, Any]] | None:
    """Échange un code contre un jeton d'appareil. None si le code est faux, expiré ou épuisé.

    5 erreurs par client (adresse de l'appareil, voir main._pair_client) et 30 au total par code : un appareil qui tente des
    codes au hasard ne peut ni deviner (30 essais sur un million) ni griller seul le code affiché."""
    code = "".join(ch for ch in code if ch in "0123456789")
    with _lock:
        current = _code
        if current is None:
            return None
        if time.time() > current["expires"]:
            _end_code("expired")
            return None
        by_client = current["by_client"]
        if by_client.get(client, 0) >= CODE_MAX_TRIES:
            return None
        if len(code) != 6 or not hmac.compare_digest(current["code"], code):
            by_client[client] = by_client.get(client, 0) + 1
            current["tries"] += 1
            if current["tries"] >= CODE_MAX_TRIES_TOTAL:
                _end_code("exhausted")   # trop d'essais : il faut afficher un nouveau code
            return None
        _end_code("used")                # usage unique
    return register(label, "browser")


def ensure_app_token() -> str:
    """Jeton des clients natifs de la machine maison (app de la barre des menus, outils MCP)."""
    return _ensure_token(_app_token_path(), "App et outils de la machine maison", "app")


def ensure_voice_token() -> str:
    """Jeton de l'agent vocal LiveKit (~/.nova/voice_token) : il n'ouvre que /v1/, et lui seul tranche à la voix
    (« oui », « non ») les demandes de validation de sa conversation."""
    return _ensure_token(settings.data_path / "voice_token", "Agent vocal de la machine maison", "voice")


def is_voice(device: dict[str, Any] | None) -> bool:
    """Appareil de l'agent vocal : son jeton n'ouvre que /v1/, et lui seul tranche à la voix les validations."""
    return bool(device) and device.get("kind") == "voice"


def _ensure_token(path: Path, label: str, kind: str) -> str:
    try:
        _load()
    except DevicesUnreadable:
        return ""   # ne rien réécrire par-dessus un fichier illisible
    try:
        token = path.read_text(encoding="utf-8").strip()
        if token and (device := verify(token)) and device.get("kind") == kind:
            return token
    except OSError:
        pass
    token, _ = register(label, kind)
    _write_private(path, token + "\n")
    return token


def local_headers() -> dict[str, str]:
    """En-tête d'un outil local qui appelle le backend (lu dans ~/.nova/app_token)."""
    try:
        token = _app_token_path().read_text(encoding="utf-8").strip()
    except OSError:
        return {}
    return {"Authorization": f"Bearer {token}"} if token else {}


def _main(argv: list[str]) -> int:
    """`python -m backend.devices code` : affiche un code d'appairage (le backend doit tourner). `list` : les
    appareils appairés. `push` : les appareils abonnés aux notifications ; `push-off N` : coupe le N-ième."""
    import httpx

    cmd = argv[1] if len(argv) > 1 else "code"
    base = f"http://127.0.0.1:{settings.server.port}"
    if cmd == "code":
        r = httpx.post(f"{base}/api/pair/code", headers={"X-Nova": "1", **local_headers()}, timeout=10)
        if r.status_code != 200:
            print(f"Le backend a refusé ({r.status_code}) : {r.text[:200]}", file=sys.stderr)
            return 1
        data = r.json()
        print(f"Code d'appairage : {data['code']} (valable {data['expires_in'] // 60} minutes)")
        for url in data.get("urls") or []:
            print(f"À ouvrir sur le nouvel appareil : {url}")
        return 0
    if cmd == "list":
        for d in listing():
            print(f"{d['id']}  {d['kind']:7}  {d['label']}")
        return 0
    if cmd in {"push", "push-off"}:
        # Abonnements aux notifications, y compris ceux d'avant le rattachement aux appareils (filet de secours).
        from . import push

        subs = push.devices()
        if cmd == "push":
            if not subs:
                print("Aucun appareil abonné aux notifications.")
            for i, sub in enumerate(subs, 1):
                at = time.strftime("%Y-%m-%d %H:%M", time.localtime(sub["added_at"])) if sub.get("added_at") else "?"
                print(f"{i}  {at}  {sub['label'] or 'Appareil sans nom'}")
            return 0
        try:
            sub = subs[int(argv[2]) - 1] if len(argv) > 2 and int(argv[2]) > 0 else None
        except (ValueError, IndexError):
            sub = None
        if sub is None:
            print("Usage : python -m backend.devices push-off N (N : numéro donné par « push »)", file=sys.stderr)
            return 2
        left = push.unsubscribe(sub["endpoint"])["devices"]
        name = sub["label"] or "Appareil sans nom"
        print(f"Plus de notifications pour « {name} » ({left} abonnement(s) restant(s)).")
        return 0
    print("Usage : python -m backend.devices [code|list|push|push-off N]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv))
