"""Notifications vers les appareils où le Studio est installé : Web Push (PWA, navigateur) et, pour l'appli
Android Nova Studio, Firebase Cloud Messaging (fcm.py, facultatif, projet Firebase propre à chaque installation).

Le contenu est chiffré pour l'appareil : RFC 8291 pour Web Push, AES-GCM avec la clé de l'appareil pour FCM. Le
service de push (FCM de Google, Mozilla, Apple) ne transporte qu'un message illisible. Clés VAPID et abonnements
restent dans ~/.nova ; un abonnement de l'appli a pour « endpoint » « fcm:<jeton> ».

Sans Firebase (installation sans projet Firebase, téléphone sans services Google), l'appli Android s'abonne en
« relève » (« endpoint » « poll:<appareil> ») : ses notifications attendent dans ~/.nova/push_outbox.json et elle
vient les chercher toutes les 15 minutes environ (GET /api/push/poll, par Tailscale : rien ne passe par Google).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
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
    # Écrit à côté puis renommé, privé dès l'écriture : un arrêt en route ne vide pas les abonnements.
    path = _subs_path()
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(json.dumps(subs, indent=2))
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def subscribe(subscription: dict[str, Any], label: str = "", device_id: str | None = None) -> dict[str, Any]:
    """`device_id` : appareil appairé qui s'abonne (None : client natif de la machine maison). Retirer
    l'appareil retire aussi ses abonnements."""
    endpoint, keys = subscription.get("endpoint"), subscription.get("keys")
    # Un abonnement mal formé (adresse non textuelle, clés pas en objet) faisait échouer tous les envois suivants.
    if not isinstance(endpoint, str) or not endpoint.startswith("https://") or not isinstance(keys, dict) \
            or not all(isinstance(keys.get(k), str) and keys.get(k) for k in ("p256dh", "auth")):
        raise ValueError("Abonnement incomplet ou mal formé")
    current = _load()
    previous = next((s for s in current if s["endpoint"] == subscription["endpoint"]), None)
    subs = [s for s in current if s["endpoint"] != subscription["endpoint"]]
    # Un renvoi du même abonnement (Notifs réactivé, migration) garde sa date d'origine.
    subs.append({"endpoint": subscription["endpoint"], "keys": subscription["keys"], "label": label[:60],
                 "added_at": (previous or {}).get("added_at") or time.time(), "device_id": device_id})
    _save(subs)
    return {"ok": True, "devices": len(subs)}


FCM_PREFIX = "fcm:"


POLL_PREFIX = "poll:"
_NATIVE = (FCM_PREFIX, POLL_PREFIX)
# Relève : au plus 30 notifications par appareil, gardées 12 h (comme le délai de vie d'un message FCM).
_OUTBOX_KEEP = 30
_OUTBOX_TTL = 12 * 3600
_outbox_lock = threading.Lock()


def _outbox_path() -> Path:
    return settings.data_path / "push_outbox.json"


def _outbox_load() -> dict[str, list[dict[str, Any]]]:
    try:
        data = json.loads(_outbox_path().read_text())
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _outbox_save(data: dict[str, list[dict[str, Any]]]) -> None:
    # Écrite à côté puis renommée : un arrêt pendant l'écriture ne vide pas la file des autres appareils.
    path = _outbox_path()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False))
    tmp.chmod(0o600)
    tmp.replace(path)


def _queue(device_id: str, message: dict[str, Any]) -> str:
    now = time.time()
    with _outbox_lock:
        data = _outbox_load()
        kept = [m for m in data.get(device_id, []) if now - m.get("at", 0) < _OUTBOX_TTL]
        # « id » croissant : l'appli dit le dernier reçu, rien n'est perdu si une relève échoue en route.
        last = max((m.get("id", 0) for m in kept), default=0)
        entry = {"id": max(last + 1, int(now * 1000)), "at": now, "message": message}
        data[device_id] = [*kept, entry][-_OUTBOX_KEEP:]
        _outbox_save(data)
    return "ok"


def queued(device_id: str, after: int = 0) -> dict[str, Any]:
    """Relève de l'appli : notifications de cet appareil plus récentes que `after` (le dernier « id » reçu). Celles
    que l'appli a déjà reçues (id <= after) et celles de plus de 12 h quittent la file."""
    now = time.time()
    with _outbox_lock:
        data = _outbox_load()
        current = data.get(device_id, [])
        waiting = [m for m in current if now - m.get("at", 0) < _OUTBOX_TTL and m.get("id", 0) > after]
        if len(waiting) != len(current):
            if waiting:
                data[device_id] = waiting
            else:
                data.pop(device_id, None)
            _outbox_save(data)
    # « queued_at » : heure de mise en file, pour écarter un rappel devenu périmé depuis (main._still_current).
    return {"messages": [{**m["message"], "queued_at": m.get("at", 0)} for m in waiting],
            "last": max((m.get("id", 0) for m in waiting), default=after)}


def _drop_queue(device_id: str) -> None:
    with _outbox_lock:
        data = _outbox_load()
        if data.pop(device_id, None) is not None:
            _outbox_save(data)


def _replace_native(subs: list[dict[str, Any]], endpoint: str, device_id: str | None) -> list[dict[str, Any]]:
    """Un appareil n'a qu'un abonnement de l'appli (FCM ou relève) : le nouveau remplace l'ancien."""
    return [s for s in subs if s["endpoint"] != endpoint
            and not (device_id and s.get("device_id") == device_id and s["endpoint"].startswith(_NATIVE))]


def subscribe_poll(label: str = "", device_id: str | None = None) -> dict[str, Any]:
    """Appli Android sans Firebase : elle relèvera ses notifications (GET /api/push/poll)."""
    if not device_id:
        raise ValueError("Relève des notifications : appareil inconnu")
    endpoint = POLL_PREFIX + device_id
    current = _load()
    previous = next((s for s in current if s["endpoint"] == endpoint), None)
    subs = _replace_native(current, endpoint, device_id)
    subs.append({"endpoint": endpoint, "keys": {}, "label": label[:60],
                 "added_at": (previous or {}).get("added_at") or time.time(), "device_id": device_id})
    _save(subs)
    return {"ok": True, "devices": len(subs)}


def subscribe_native(token: str, key: str, label: str = "", device_id: str | None = None) -> dict[str, Any]:
    """Appli Android Nova Studio : jeton FCM et clé de chiffrement de l'appareil (PushPlugin.kt). Un appareil n'a
    qu'un abonnement de l'appli : un nouveau jeton remplace l'ancien (ou la relève)."""
    token, key = token.strip(), key.strip()
    if not token or len(token) > 4096 or not key:
        raise ValueError("Abonnement incomplet")
    fcm.seal(key, {"title": ""})   # ValueError si la clé n'est pas une clé AES-256 en base64
    endpoint = FCM_PREFIX + token
    current = _load()
    previous = next((s for s in current if s["endpoint"] == endpoint), None)
    subs = _replace_native(current, endpoint, device_id)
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
    _drop_queue(device_id)
    return len(subs) - len(kept)


def unsubscribe(endpoint: str) -> dict[str, Any]:
    subs = [s for s in _load() if s["endpoint"] != endpoint]
    _save(subs)
    return {"ok": True, "devices": len(subs)}


def devices() -> list[dict[str, Any]]:
    return [{"label": s.get("label", ""), "added_at": s.get("added_at"), "endpoint": s["endpoint"]} for s in _load()]


def active_count() -> int:
    """Abonnements qui reçoivent vraiment : ni ceux d'un appareil retiré, ni, appairage actif, ceux d'avant le
    rattachement aux appareils (sans « device_id » ou « app-<installation> », gardés en filet de secours mais
    d'aucun appareil connu)."""
    subs = _paired(_load())
    if settings.security.device_pairing:
        subs = [s for s in subs if _device_bound(s)]
    return len(subs)


def _send_one(sub: dict[str, Any], payload: str) -> str:
    """« ok » si le service de push a accepté, « dead » si l'abonnement est mort (à retirer), « fail » sinon
    (refusé par le service de push, machine hors ligne)."""
    if sub["endpoint"].startswith(POLL_PREFIX):
        return _queue(sub["endpoint"][len(POLL_PREFIX):], json.loads(payload))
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
    # Abonnement d'une appli pris quand l'appairage était coupé (« app-<installation> », FCM ou relève) : pas un
    # appareil de devices.json. Gardé en filet comme ceux sans « device_id » quand l'appairage est remis : l'appli
    # n'aurait sinon plus aucune notification avant de se réabonner.
    return [s for s in subs if not _device_bound(s) or s["device_id"] in known]


def _device_bound(sub: dict[str, Any]) -> bool:
    """Abonnement rattaché à un appareil appairé (ni ancien sans « device_id », ni « app-<installation> »)."""
    device = str(sub.get("device_id") or "")
    return bool(device) and not device.startswith("app-")


def _kind(tag: str, todo_id: int | None) -> str:
    """Type de notification, pour les réglages d'Android (un canal par type, coupable à part)."""
    if todo_id is not None or tag.startswith("todo-"):
        return "reminder"
    if tag.startswith("ticket-"):
        return "ticket"
    if tag.startswith("conv-"):
        return "session"
    return "nova"


async def send_all(title: str, body: str, url: str = "/", tag: str = "", todo_id: int | None = None,
                   badge: int | None = None, reply: str | None = None) -> int:
    """Envoie à tous les appareils. `todo_id` fait d'une notification un rappel de la todo : le
    service worker y ajoute les actions « Fait » et « Reporter 1 h ». `reply` : conversation qui attend ta
    réponse (l'appli Android propose « Répondre » dans la notification, POST /api/chat/{cid}/reply)."""
    subs = _paired(_load())
    if not subs:
        return 0
    # Un titre de tâche collé depuis un mail ne doit pas faire perdre le rappel (message refusé au-delà de 4 Ko).
    message: dict[str, Any] = {"title": _cut(title, 120), "body": _cut(body, 600), "url": (url or "/")[:500],
                               "tag": (tag or f"nova-{time.time()}")[:100]}
    message["kind"] = "session" if reply else _kind(tag or "", todo_id)
    if reply:
        message["reply"] = str(reply)[:100]
    if todo_id is not None:
        message["todo_id"] = int(todo_id)
    if badge is not None:
        message["badge"] = int(badge)  # pastille de l'icône, posée par le service worker
    payload = json.dumps(message, ensure_ascii=False)   # « é » : 2 octets en UTF-8, au lieu de 6 échappé
    while len(payload.encode("utf-8")) > _MAX_PAYLOAD and len(message["body"]) > 1:
        message["body"] = _cut(message["body"], len(message["body"]) // 2)
        payload = json.dumps(message, ensure_ascii=False)
    results = await asyncio.gather(*(asyncio.to_thread(_send_one, s, payload) for s in subs))
    gone = {s["endpoint"] for s, r in zip(subs, results, strict=True) if r == "dead"}
    if gone:
        _save([s for s in _load() if s["endpoint"] not in gone])
    failed = sum(r == "fail" for r in results)
    if failed:
        log.warning("push : %d appareil(s) non joint(s) (refus du service de push ou machine hors ligne)", failed)
    return sum(r == "ok" for r in results)
