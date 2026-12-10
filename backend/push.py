"""Notifications Web Push vers les appareils où le Studio est installé (téléphone, navigateur de la machine maison).

Le contenu est chiffré pour l'appareil (RFC 8291) : le service de push du navigateur (FCM pour Chrome
Android) ne transporte qu'un message illisible. Clés VAPID et abonnements restent dans ~/.jarvis.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid, b64urlencode
from pywebpush import WebPushException, webpush

from .config import settings

log = logging.getLogger("jarvis.push")
# Le « sub » VAPID n'est qu'un contact pour le service de push : pas d'adresse personnelle.
_CLAIMS = {"sub": "mailto:jarvis@localhost.invalid"}


def _key_path() -> Path:
    return settings.data_path / "vapid_private.pem"


def _subs_path() -> Path:
    return settings.data_path / "push_subscriptions.json"


def _vapid() -> Vapid:
    path = _key_path()
    if path.exists():
        return Vapid.from_file(str(path))
    v = Vapid()
    v.generate_keys()
    v.save_key(str(path))
    path.chmod(0o600)
    return v


def public_key() -> str:
    raw = _vapid().public_key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return b64urlencode(raw)


def _load() -> list[dict[str, Any]]:
    try:
        return json.loads(_subs_path().read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def _save(subs: list[dict[str, Any]]) -> None:
    path = _subs_path()
    path.write_text(json.dumps(subs, indent=2))
    path.chmod(0o600)


def subscribe(subscription: dict[str, Any], label: str = "") -> dict[str, Any]:
    if not subscription.get("endpoint") or not subscription.get("keys"):
        raise ValueError("Abonnement incomplet")
    subs = [s for s in _load() if s["endpoint"] != subscription["endpoint"]]
    subs.append({"endpoint": subscription["endpoint"], "keys": subscription["keys"],
                 "label": label[:60], "added_at": time.time()})
    _save(subs)
    return {"ok": True, "devices": len(subs)}


def unsubscribe(endpoint: str) -> dict[str, Any]:
    subs = [s for s in _load() if s["endpoint"] != endpoint]
    _save(subs)
    return {"ok": True, "devices": len(subs)}


def devices() -> list[dict[str, Any]]:
    return [{"label": s.get("label", ""), "added_at": s.get("added_at"), "endpoint": s["endpoint"]} for s in _load()]


def _send_one(sub: dict[str, Any], payload: str) -> bool:
    """True si l'abonnement est mort (à retirer)."""
    _vapid()  # crée la clé au premier envoi
    try:
        webpush({"endpoint": sub["endpoint"], "keys": sub["keys"]}, data=payload,
                vapid_private_key=str(_key_path()), vapid_claims=dict(_CLAIMS), ttl=12 * 3600, timeout=10)
    except WebPushException as exc:
        status = getattr(exc.response, "status_code", None)
        if status in (404, 410):
            return True
        log.warning("push refusé (%s) : %s", status, exc)
    except Exception:  # noqa: BLE001 - un appareil injoignable ne bloque pas les autres
        log.exception("push")
    return False


async def send_all(title: str, body: str, url: str = "/", tag: str = "", todo_id: int | None = None,
                   badge: int | None = None) -> int:
    """Envoie à tous les appareils. `todo_id` fait d'une notification un rappel de la todo : le
    service worker y ajoute les actions « Fait » et « Reporter 1 h »."""
    subs = _load()
    if not subs:
        return 0
    message: dict[str, Any] = {"title": title, "body": body, "url": url, "tag": tag or f"jarvis-{time.time()}"}
    if todo_id is not None:
        message["todo_id"] = int(todo_id)
    if badge is not None:
        message["badge"] = int(badge)  # pastille de l'icône, posée par le service worker
    payload = json.dumps(message)
    dead = await asyncio.gather(*(asyncio.to_thread(_send_one, s, payload) for s in subs))
    gone = {s["endpoint"] for s, d in zip(subs, dead) if d}
    if gone:
        _save([s for s in _load() if s["endpoint"] not in gone])
    return len(subs) - len(gone)
