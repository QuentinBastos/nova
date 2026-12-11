"""Notifications vers l'appli Android Nova Studio, par Firebase Cloud Messaging (API HTTP v1).

Facultatif et propre à chaque installation : chacun utilise SON projet Firebase. La clé de service de ce projet
est sur la machine maison seulement (<données>/firebase/service-account.json, ou NOVA_FCM_CREDENTIALS) ; l'appli
est construite avec le google-services.json du même projet (scripts/build_native.sh). Sans clé : pas d'envoi FCM,
le reste (Web Push de la PWA) continue.

Google ne voit jamais le contenu : chaque appareil a donné, à son enregistrement par le Studio appairé, une clé
AES-256 que lui seul et la machine maison connaissent. Le message (titre, texte, lien) part chiffré en AES-GCM et
n'est déchiffré que sur le téléphone (NovaPush.kt).
"""

from __future__ import annotations

import base64
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import settings

log = logging.getLogger("nova.fcm")
TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
# FCM refuse un message de plus de 4096 octets ; le chiffrement et le base64 grossissent le texte d'un tiers.
MAX_PLAIN = 2600
_lock = threading.Lock()
_token: dict[str, Any] = {}


def credentials_path() -> Path:
    custom = os.environ.get("NOVA_FCM_CREDENTIALS")
    return Path(custom).expanduser() if custom else settings.data_path / "firebase" / "service-account.json"


def _credentials() -> dict[str, Any] | None:
    try:
        data = json.loads(credentials_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if data.get("type") != "service_account" or not all(data.get(k) for k in ("project_id", "private_key",
                                                                                "client_email")):
        return None
    return data


def google_services_path() -> Path:
    custom = os.environ.get("NOVA_GOOGLE_SERVICES")
    return Path(custom).expanduser() if custom else settings.data_path / "firebase" / "google-services.json"


def _app_project() -> str | None:
    """Projet Firebase avec lequel l'appli est construite (google-services.json de la machine maison)."""
    try:
        return json.loads(google_services_path().read_text(encoding="utf-8"))["project_info"]["project_id"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def status() -> dict[str, Any]:
    """Pour le Studio : FCM est-il prêt sur cette machine maison (et pour quel projet) ? `mismatch` : la clé de
    service et le google-services.json (celui de l'appli) viennent de deux projets différents."""
    creds = _credentials()
    project = creds.get("project_id") if creds else None
    app_project = _app_project()
    return {"configured": creds is not None, "project_id": project,
            "mismatch": bool(project and app_project and project != app_project)}


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _access_token(creds: dict[str, Any]) -> str:
    """Jeton OAuth de la clé de service (JWT signé RS256), gardé jusqu'à 1 minute avant son expiration."""
    with _lock:
        if _token.get("value") and _token.get("email") == creds["client_email"] and _token["exp"] - 60 > time.time():
            return str(_token["value"])
        now = int(time.time())
        header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
        claims = _b64url(json.dumps({"iss": creds["client_email"], "scope": SCOPE, "aud": TOKEN_URL,
                                     "iat": now, "exp": now + 3600}).encode())
        key = serialization.load_pem_private_key(creds["private_key"].encode(), password=None)
        signature = key.sign(f"{header}.{claims}".encode(), padding.PKCS1v15(), hashes.SHA256())  # type: ignore[union-attr,call-arg]
        assertion = f"{header}.{claims}.{_b64url(signature)}"
        r = httpx.post(TOKEN_URL, data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                                        "assertion": assertion}, timeout=15)
        r.raise_for_status()
        body = r.json()
        _token.update(value=body["access_token"], exp=now + int(body.get("expires_in", 3600)),
                      email=creds["client_email"])
        return str(_token["value"])


def seal(key_b64: str, message: dict[str, Any]) -> dict[str, str]:
    """Chiffre le message pour un appareil (AES-256-GCM) : {"n": nonce, "c": chiffré + étiquette}, en base64."""
    key = base64.b64decode(key_b64)
    if len(key) != 32:
        raise ValueError("Clé d'appareil invalide")
    plain = json.dumps(message, ensure_ascii=False)
    while len(plain.encode("utf-8")) > MAX_PLAIN and len(message.get("body", "")) > 1:
        message = {**message, "body": message["body"][: len(message["body"]) // 2].rstrip() + "…"}
        plain = json.dumps(message, ensure_ascii=False)
    nonce = os.urandom(12)
    sealed = AESGCM(key).encrypt(nonce, plain.encode("utf-8"), None)
    return {"v": "1", "n": base64.b64encode(nonce).decode(), "c": base64.b64encode(sealed).decode()}


def send(token: str, key_b64: str, message: dict[str, Any]) -> str:
    """« ok », « dead » (jeton périmé : appli désinstallée, à retirer) ou « fail » (FCM non configuré, réseau)."""
    creds = _credentials()
    if creds is None:
        return "fail"
    try:
        data = seal(key_b64, message)
    except ValueError:
        return "dead"
    payload = {"message": {"token": token, "data": data,
                           "android": {"priority": "HIGH", "ttl": "43200s"}}}
    try:
        r = httpx.post(f"https://fcm.googleapis.com/v1/projects/{creds['project_id']}/messages:send",
                       headers={"Authorization": f"Bearer {_access_token(creds)}"}, json=payload, timeout=15)
    except Exception:  # noqa: BLE001 - un téléphone injoignable ne bloque pas les autres
        log.exception("fcm")
        return "fail"
    if r.status_code == 200:
        return "ok"
    detail = r.text[:300]
    # Jeton périmé, ou d'un autre projet Firebase (appli construite avec un autre google-services.json).
    if (r.status_code == 404 or "UNREGISTERED" in detail or "SENDER_ID_MISMATCH" in detail
            or (r.status_code == 400 and "registration token" in detail)):
        return "dead"
    log.warning("fcm refusé (%s) : %s", r.status_code, detail)
    return "fail"
