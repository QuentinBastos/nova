"""Notifications vers les appareils où le Studio est installé : Web Push (PWA, navigateur) et, pour l'appli
Android Nova Studio, Firebase Cloud Messaging (fcm.py, facultatif, projet Firebase propre à chaque installation).

Le contenu est chiffré pour l'appareil : RFC 8291 pour Web Push, AES-GCM avec la clé de l'appareil pour FCM. Le
service de push (FCM de Google, Mozilla, Apple) ne transporte qu'un message illisible. Clés VAPID et abonnements
restent dans ~/.nova ; un abonnement de l'appli a pour « endpoint » « fcm:<jeton> ».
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

from . import devices as _devices
from . import fcm
from .config import settings

log = logging.getLogger("nova.push")
# Les services de push (FCM, Mozilla, Apple) refusent un message chiffré de plus de 4096 octets ; le
# chiffrement ajoute une centaine d'octets : au-delà de ce plafond en clair, le texte est raccourci.
_MAX_PAYLOAD = 3800
# Le « sub » VAPID n'est qu'un contact pour le service de push : pas d'adresse personnelle.
_CLAIMS = {"sub": "mailto:nova@localhost.invalid"}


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


def subscribe(subscription: dict[str, Any], label: str = "", device_id: str | None = None) -> dict[str, Any]:
    """`device_id` : appareil appairé qui s'abonne (None : client natif de la machine maison). Retirer
    l'appareil retire aussi ses abonnements."""
    if not subscription.get("endpoint") or not subscription.get("keys"):
        raise ValueError("Abonnement incomplet")
    current = _load()
    previous = next((s for s in current if s["endpoint"] == subscription["endpoint"]), None)
    subs = [s for s in current if s["endpoint"] != subscription["endpoint"]]
    # Un renvoi du même abonnement (Notifs réactivé, migration) garde sa date d'origine.
    subs.append({"endpoint": subscription["endpoint"], "keys": subscription["keys"], "label": label[:60],
                 "added_at": (previous or {}).get("added_at") or time.time(), "device_id": device_id})
    _save(subs)
    return {"ok": True, "devices": len(subs)}


FCM_PREFIX = "fcm:"


def subscribe_native(token: str, key: str, label: str = "", device_id: str | None = None) -> dict[str, Any]:
    """Appli Android Nova Studio : jeton FCM et clé de chiffrement de l'appareil (PushPlugin.kt). Un appareil n'a
    qu'un abonnement de l'appli : un nouveau jeton remplace l'ancien."""
    token, key = token.strip(), key.strip()
    if not token or len(token) > 4096 or not key:
        raise ValueError("Abonnement incomplet")
    fcm.seal(key, {"title": ""})   # ValueError si la clé n'est pas une clé AES-256 en base64
    endpoint = FCM_PREFIX + token
    current = _load()
    previous = next((s for s in current if s["endpoint"] == endpoint), None)
    subs = [s for s in current if s["endpoint"] != endpoint
            and not (device_id and s.get("device_id") == device_id and s["endpoint"].startswith(FCM_PREFIX))]
    subs.append({"endpoint": endpoint, "keys": {"fcm": key}, "label": label[:60],
                 "added_at": (previous or {}).get("added_at") or time.time(), "device_id": device_id})
    _save(subs)
    return {"ok": True, "devices": len(subs)}


def forget_device(device_id: str) -> int:
    """Appareil retiré : plus aucune notification vers lui. Les abonnements d'avant le rattachement aux
    appareils (sans clé « device_id ») ne disent pas à qui ils sont : ils restent, sinon tous les téléphones
    abonnés avant perdraient leurs rappels sans le savoir. Ils sont rattachés à leur appareil à la prochaine
    ouverture de la vue Todo sur lui (refresh() de push.ts renvoie l'abonnement, une fois par abonnement)."""
    subs = _load()
    kept = [s for s in subs if s.get("device_id") != device_id]
    if len(kept) != len(subs):
        _save(kept)
    return len(subs) - len(kept)


def unsubscribe(endpoint: str) -> dict[str, Any]:
    subs = [s for s in _load() if s["endpoint"] != endpoint]
    _save(subs)
    return {"ok": True, "devices": len(subs)}


def devices() -> list[dict[str, Any]]:
    return [{"label": s.get("label", ""), "added_at": s.get("added_at"), "endpoint": s["endpoint"]} for s in _load()]


def _send_one(sub: dict[str, Any], payload: str) -> str:
    """« ok » si le service de push a accepté, « dead » si l'abonnement est mort (à retirer), « fail » sinon
    (refusé par le service de push, machine hors ligne)."""
    if sub["endpoint"].startswith(FCM_PREFIX):
        return fcm.send(sub["endpoint"][len(FCM_PREFIX):], sub["keys"].get("fcm", ""), json.loads(payload))
    _vapid()  # crée la clé au premier envoi
    try:
        webpush({"endpoint": sub["endpoint"], "keys": sub["keys"]}, data=payload,
                vapid_private_key=str(_key_path()), vapid_claims=dict(_CLAIMS), ttl=12 * 3600, timeout=10)
        return "ok"
    except WebPushException as exc:
        status = getattr(exc.response, "status_code", None)
        if status in (404, 410):
            return "dead"
        log.warning("push refusé (%s) : %s", status, exc)
    except Exception:  # noqa: BLE001 - un appareil injoignable ne bloque pas les autres
        log.exception("push")
    return "fail"


def _cut(text: str, n: int) -> str:
    text = text or ""
    return text if len(text) <= n else text[: max(n - 1, 0)].rstrip() + "…"


def _paired(subs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Filet de sécurité : jamais d'envoi vers un appareil retiré (devices.json illisible : on n'écarte rien)."""
    known = _devices.known_ids()
    if known is None:
        return subs
    return [s for s in subs if not s.get("device_id") or s["device_id"] in known]


async def send_all(title: str, body: str, url: str = "/", tag: str = "", todo_id: int | None = None,
                   badge: int | None = None) -> int:
    """Envoie à tous les appareils. `todo_id` fait d'une notification un rappel de la todo : le
    service worker y ajoute les actions « Fait » et « Reporter 1 h »."""
    subs = _paired(_load())
    if not subs:
        return 0
    # Un titre de tâche collé depuis un mail ne doit pas faire perdre le rappel (message refusé au-delà de 4 Ko).
    message: dict[str, Any] = {"title": _cut(title, 120), "body": _cut(body, 600), "url": (url or "/")[:500],
                               "tag": (tag or f"nova-{time.time()}")[:100]}
    if todo_id is not None:
        message["todo_id"] = int(todo_id)
    if badge is not None:
        message["badge"] = int(badge)  # pastille de l'icône, posée par le service worker
    payload = json.dumps(message, ensure_ascii=False)   # « é » : 2 octets en UTF-8, au lieu de 6 échappé
    while len(payload.encode("utf-8")) > _MAX_PAYLOAD and len(message["body"]) > 1:
        message["body"] = _cut(message["body"], len(message["body"]) // 2)
        payload = json.dumps(message, ensure_ascii=False)
    results = await asyncio.gather(*(asyncio.to_thread(_send_one, s, payload) for s in subs))
    gone = {s["endpoint"] for s, r in zip(subs, results) if r == "dead"}
    if gone:
        _save([s for s in _load() if s["endpoint"] not in gone])
    failed = sum(r == "fail" for r in results)
    if failed:
        log.warning("push : %d appareil(s) non joint(s) (refus du service de push ou machine hors ligne)", failed)
    return sum(r == "ok" for r in results)
