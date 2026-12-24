"""Spotify à la voix (« mets-moi du Zutomayo ») : l'API Web de Spotify pilote la lecture sur un appareil Spotify
ouvert (le téléphone, en général). Compte Premium requis par Spotify pour piloter la lecture.

Mise en place, une fois : une appli « Nova » créée par l'utilisateur sur developer.spotify.com (son Client ID, pas de
secret : connexion PKCE), avec comme adresses de retour celles du Studio (http://127.0.0.1:8430/… sur la machine
maison, https://<machine>.<tailnet>.ts.net:8430/… ailleurs, + /backend/api/spotify/callback). Le jeton de
renouvellement est gardé sur la machine maison (<données>/spotify.json, lisible par l'utilisateur seul).
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import secrets
import time
import unicodedata
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx

from .config import settings

log = logging.getLogger("nova.spotify")

AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
API = "https://api.spotify.com/v1"
SCOPES = ("user-read-playback-state user-modify-playback-state user-read-currently-playing "
          "playlist-read-private playlist-read-collaborative")
# Accès demandés par la première version (sans les playlists) : un compte relié avant n'a que ceux-là.
FIRST_SCOPES = "user-read-playback-state user-modify-playback-state user-read-currently-playing"
CALLBACK = "/backend/api/spotify/callback"
STATE_TTL_S = 600
_CLIENT_KEY = "spotify_client_id"
_CLIENT_ID = re.compile(r"^[0-9a-f]{32}$")

_memory: Any = None
_pending: dict[str, dict[str, Any]] = {}   # state -> {"verifier", "redirect", "at"}


class SpotifyError(RuntimeError):
    """Message lisible, rendu tel quel au modèle et au Studio."""


class SpotifyRestricted(SpotifyError):
    """Commande que Spotify refuse dans l'état actuel (« Restriction violated ») : pause déjà faite, publicité…"""


def setup(memory: Any) -> None:
    global _memory
    _memory = memory


def client_id() -> str:
    return str(_memory.kv_get(_CLIENT_KEY, "") or "") if _memory else ""


def set_client_id(value: str) -> None:
    value = value.strip().lower()
    if value and not _CLIENT_ID.match(value):
        raise ValueError("Client ID attendu : 32 caractères (0-9, a-f), copié depuis developer.spotify.com")
    if value != client_id():
        forget()          # autre appli Spotify : l'ancien compte relié ne vaut plus
    _memory.kv_set(_CLIENT_KEY, value)


def _token_file() -> Any:
    return settings.data_path / "spotify.json"


def _load() -> dict[str, Any] | None:
    try:
        data = json.loads(_token_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("refresh_token") else None


def _save(data: dict[str, Any]) -> None:
    path = _token_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def forget() -> None:
    _token_file().unlink(missing_ok=True)


def status() -> dict[str, Any]:
    tok = _load()
    granted = set(str((tok or {}).get("scope") or FIRST_SCOPES).split())
    return {"client_id": client_id(), "linked": tok is not None, "account": (tok or {}).get("account", ""),
            "callback": CALLBACK,
            # Relié avant l'ajout des playlists : « Relier de nouveau » pour les voir.
            "relink": tok is not None and not set(SCOPES.split()) <= granted}


# ---------------------------------------------------------------- connexion (PKCE)


def valid_origin(origin: str) -> bool:
    """Adresse du Studio d'où part la connexion, qui sera l'adresse de retour : la machine maison elle-même
    (http://127.0.0.1:port, seule adresse en clair acceptée par Spotify) ou le tailnet (https://….ts.net)."""
    u = urlparse(origin)
    if u.path not in ("", "/") or u.query or u.fragment or u.username or u.password:
        return False
    if u.scheme == "http":
        return u.hostname == "127.0.0.1"
    return u.scheme == "https" and bool(u.hostname) and str(u.hostname).endswith(".ts.net")


def login_url(origin: str) -> str:
    cid = client_id()
    if not cid:
        raise SpotifyError("Client ID de l'appli Spotify manquant (Réglages > Spotify)")
    if not valid_origin(origin):
        raise SpotifyError("Relie Spotify depuis la machine maison (127.0.0.1) ou par l'adresse Tailscale du Studio")
    now = time.time()
    for key in [k for k, v in _pending.items() if now - v["at"] > STATE_TTL_S]:
        _pending.pop(key, None)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(24)
    redirect = origin.rstrip("/") + CALLBACK
    _pending[state] = {"verifier": verifier, "redirect": redirect, "at": now}
    return AUTH_URL + "?" + urlencode({
        "client_id": cid, "response_type": "code", "redirect_uri": redirect, "scope": SCOPES, "state": state,
        "code_challenge_method": "S256", "code_challenge": challenge})


async def _token_request(data: dict[str, str]) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(TOKEN_URL, data=data)
    body = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
    if resp.status_code != 200:
        raise SpotifyError(f"Spotify a refusé la connexion : {body.get('error_description') or body.get('error') or resp.status_code}")
    return body


async def finish_login(state: str, code: str) -> dict[str, Any]:
    pending = _pending.pop(state, None)
    if not pending or time.time() - pending["at"] > STATE_TTL_S:
        raise SpotifyError("Lien de connexion expiré ou déjà utilisé : recommence depuis Réglages > Spotify")
    body = await _token_request({"grant_type": "authorization_code", "code": code, "client_id": client_id(),
                                 "redirect_uri": pending["redirect"], "code_verifier": pending["verifier"]})
    data = {"access_token": body["access_token"], "refresh_token": body["refresh_token"],
            "expires_at": time.time() + int(body.get("expires_in", 3600)) - 60, "scope": body.get("scope", SCOPES)}
    _save(data)
    try:
        me = await _api("GET", "/me")
        data["account"] = str(me.get("display_name") or me.get("id") or "")
        data["premium"] = me.get("product") == "premium"
        _save(data)
    except SpotifyError:
        pass
    return status()


async def _access_token() -> str:
    tok = _load()
    if not tok:
        raise SpotifyError("Spotify n'est pas relié à Nova (Réglages > Spotify)")
    if time.time() < float(tok.get("expires_at") or 0):
        return str(tok["access_token"])
    body = await _token_request({"grant_type": "refresh_token", "refresh_token": tok["refresh_token"],
                                 "client_id": client_id()})
    tok.update(access_token=body["access_token"], expires_at=time.time() + int(body.get("expires_in", 3600)) - 60)
    if body.get("refresh_token"):
        tok["refresh_token"] = body["refresh_token"]
    _save(tok)
    return str(tok["access_token"])


async def _api(method: str, path: str, params: dict[str, Any] | None = None,
               body: dict[str, Any] | None = None) -> dict[str, Any]:
    token = await _access_token()
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.request(method, API + path, params=params, json=body,
                                    headers={"Authorization": f"Bearer {token}"})
    if resp.status_code == 204 or not resp.content:
        return {}
    data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
    if resp.status_code >= 400:
        reason = (data.get("error") or {}).get("reason") if isinstance(data.get("error"), dict) else ""
        message = (data.get("error") or {}).get("message") if isinstance(data.get("error"), dict) else ""
        if reason == "PREMIUM_REQUIRED":
            raise SpotifyError("Spotify Premium est nécessaire pour piloter la lecture")
        if reason == "NO_ACTIVE_DEVICE" or resp.status_code == 404:
            raise SpotifyError("Aucun appareil Spotify ouvert : ouvre Spotify sur ton téléphone, puis redemande")
        if resp.status_code == 403 and "restriction" in str(message).lower():
            raise SpotifyRestricted("Spotify n'accepte pas cette commande pour ce qui joue en ce moment")
        raise SpotifyError(f"Spotify : {message or resp.status_code}")
    return data


async def _set_playing(on: bool, params: dict[str, Any] | None = None) -> None:
    """Lecture ou pause. Déjà dans cet état (pause faite sur le téléphone, écran de Nova pas encore relu), Spotify
    refuse la commande : ce qui est demandé est pourtant fait, ce n'est pas une erreur."""
    try:
        await _api("PUT", f"/me/player/{'play' if on else 'pause'}", params=params)
    except SpotifyRestricted:
        if bool((await _api("GET", "/me/player")).get("is_playing")) != on:
            raise


# ---------------------------------------------------------------- lecture


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    return re.sub(r"[^a-z0-9]+", "", "".join(c for c in text if not unicodedata.combining(c)))


async def _device() -> dict[str, Any]:
    """L'appareil qui joue déjà, sinon le téléphone, sinon le premier ouvert."""
    devices = (await _api("GET", "/me/player/devices")).get("devices") or []
    usable = [d for d in devices if not d.get("is_restricted")]
    if not usable:
        raise SpotifyError("Aucun appareil Spotify ouvert : ouvre Spotify sur ton téléphone, puis redemande")
    for test in (lambda d: d.get("is_active"), lambda d: d.get("type") == "Smartphone", lambda d: True):
        found = next((d for d in usable if test(d)), None)
        if found:
            return found
    return usable[0]


def pick(results: dict[str, Any], query: str, kind: str) -> tuple[str, str]:
    """Ce qu'on joue pour `query` : (uri, description). `kind` « auto » : l'artiste si son nom est celui demandé
    (« Zutomayo » ↔ « ZUTOMAYO »), sinon le morceau le plus pertinent."""
    def first(section: str) -> dict[str, Any] | None:
        items = [i for i in (results.get(section) or {}).get("items") or [] if i]
        return items[0] if items else None

    artist, track = first("artists"), first("tracks")
    album, playlist = first("albums"), first("playlists")
    if kind == "artist" or (kind == "auto" and artist and _plain(artist["name"]) == _plain(query)):
        if artist:
            return artist["uri"], f"les titres de {artist['name']}"
    if kind == "album" and album:
        return album["uri"], f"l'album {album['name']} de {', '.join(a['name'] for a in album.get('artists', []))}"
    if kind == "playlist" and playlist:
        return playlist["uri"], f"la playlist {playlist['name']}"
    if track:
        return track["uri"], f"{track['name']} de {', '.join(a['name'] for a in track.get('artists', []))}"
    if artist:
        return artist["uri"], f"les titres de {artist['name']}"
    raise SpotifyError(f"Rien trouvé sur Spotify pour « {query} »")


async def play(query: str, kind: str = "auto") -> dict[str, Any]:
    query = " ".join(query.split())[:200]
    if not query:
        await _set_playing(True, {"device_id": (await _device())["id"]})
        return {"ok": True, "said": "Lecture reprise"}
    # Sans « market=from_token » : il demande l'accès au profil privé (user-read-private), refusé (403) sinon.
    found = await _api("GET", "/search", params={"q": query, "type": "artist,track,album,playlist", "limit": 3})
    uri, label = pick(found, query, kind)
    device = await _device()
    body = {"uris": [uri]} if uri.startswith("spotify:track:") else {"context_uri": uri}
    await _api("PUT", "/me/player/play", params={"device_id": device["id"]}, body=body)
    return {"ok": True, "said": f"Je lance {label} sur {device.get('name') or 'Spotify'}"}


async def control(action: str, volume: int | None = None) -> dict[str, Any]:
    if action == "pause":
        await _set_playing(False)
        return {"ok": True, "said": "Musique en pause"}
    if action == "next":
        await _api("POST", "/me/player/next")
        return {"ok": True, "said": "Morceau suivant"}
    if action == "previous":
        await _api("POST", "/me/player/previous")
        return {"ok": True, "said": "Morceau précédent"}
    if action == "volume":
        level = max(0, min(100, int(volume if volume is not None else 50)))
        await _api("PUT", "/me/player/volume", params={"volume_percent": level})
        return {"ok": True, "said": f"Volume à {level} %"}
    if action == "now_playing":
        data = await _api("GET", "/me/player/currently-playing")
        item = data.get("item") or {}
        if not item:
            return {"ok": True, "said": "Rien ne joue sur Spotify en ce moment"}
        artists = ", ".join(a["name"] for a in item.get("artists", []))
        state = "en lecture" if data.get("is_playing") else "en pause"
        return {"ok": True, "said": f"{item.get('name')} de {artists} ({state})"}
    raise SpotifyError(f"Action inconnue : {action}")


# ---------------------------------------------------------------- vue Musique du Studio

_URI = re.compile(r"^spotify:(track|artist|album|playlist):[A-Za-z0-9]{1,64}$")


def _image(images: Any, size: int = 300) -> str:
    """L'image la plus proche de `size` px (les pochettes viennent en 640, 300 et 64)."""
    imgs = [i for i in images or [] if isinstance(i, dict) and i.get("url")]
    if not imgs:
        return ""
    return min(imgs, key=lambda i: abs(int(i.get("width") or size) - size))["url"]


def _artists(item: dict[str, Any]) -> str:
    return ", ".join(a.get("name", "") for a in item.get("artists") or [] if isinstance(a, dict))


async def player() -> dict[str, Any]:
    """Ce qui joue : morceau, pochette, avancée, appareil, volume, aléatoire ; {} si rien."""
    # Sans `additional_types`, Spotify rend un morceau vide pendant un podcast : « Rien ne joue », sans pause.
    data = await _api("GET", "/me/player", params={"additional_types": "track,episode"})
    if not data:
        return {}
    item = data.get("item") or {}
    show = item.get("show") or {}   # épisode de podcast : le nom et l'image de l'émission
    images = (item.get("album") or {}).get("images") or item.get("images") or show.get("images")
    device = data.get("device") or {}
    return {
        "playing": bool(data.get("is_playing")),
        "progress_ms": int(data.get("progress_ms") or 0),
        "shuffle": bool(data.get("shuffle_state")),
        "item": {"name": item.get("name", ""), "artists": _artists(item) or show.get("name", ""), "uri": item.get("uri", ""),
                 "album": (item.get("album") or {}).get("name", ""),
                 "image": _image(images),
                 "duration_ms": int(item.get("duration_ms") or 0)} if item else None,
        "device": {"id": device.get("id"), "name": device.get("name", ""), "type": device.get("type", ""),
                   "volume": device.get("volume_percent"),
                   "volume_ok": bool(device.get("supports_volume", True))} if device else None,
    }


async def devices() -> list[dict[str, Any]]:
    out = []
    for d in (await _api("GET", "/me/player/devices")).get("devices") or []:
        if d.get("is_restricted"):
            continue
        out.append({"id": d.get("id"), "name": d.get("name", ""), "type": d.get("type", ""),
                    "active": bool(d.get("is_active"))})
    return out


async def search_all(query: str) -> dict[str, list[dict[str, Any]]]:
    """Artistes, morceaux, albums et playlists pour `query`, avec leur image, à toucher pour les jouer."""
    query = " ".join(query.split())[:200]
    if not query:
        return {"artists": [], "tracks": [], "albums": [], "playlists": []}
    found = await _api("GET", "/search", params={"q": query, "type": "artist,track,album,playlist", "limit": 6})

    def items(section: str) -> list[dict[str, Any]]:
        return [i for i in (found.get(section) or {}).get("items") or [] if isinstance(i, dict)]

    return {
        "artists": [{"name": a["name"], "uri": a["uri"], "image": _image(a.get("images"), 160)}
                    for a in items("artists")],
        "tracks": [{"name": t["name"], "uri": t["uri"], "artists": _artists(t),
                    "image": _image((t.get("album") or {}).get("images"), 64)} for t in items("tracks")],
        "albums": [{"name": a["name"], "uri": a["uri"], "artists": _artists(a), "image": _image(a.get("images"), 160)}
                   for a in items("albums")],
        "playlists": [{"name": p["name"], "uri": p["uri"], "image": _image(p.get("images"), 160),
                       "owner": (p.get("owner") or {}).get("display_name", "")} for p in items("playlists")],
    }


async def playlists() -> list[dict[str, Any]]:
    """Les playlists de l'utilisateur (les siennes et celles qu'il suit), 50 au plus."""
    data = await _api("GET", "/me/playlists", params={"limit": 50})
    return [{"name": p.get("name", ""), "uri": p.get("uri", ""), "image": _image(p.get("images"), 160),
             "tracks": int(((p.get("tracks") or p.get("items") or {}).get("total")) or 0)}
            for p in data.get("items") or [] if isinstance(p, dict) and p.get("uri")]


async def play_uri(uri: str, device_id: str | None = None) -> dict[str, Any]:
    """Joue un élément touché dans la vue Musique (morceau, artiste, album, playlist)."""
    if not _URI.match(uri):
        raise SpotifyError("Élément Spotify invalide")
    device = device_id or (await _device())["id"]
    body = {"uris": [uri]} if uri.startswith("spotify:track:") else {"context_uri": uri}
    await _api("PUT", "/me/player/play", params={"device_id": device}, body=body)
    return {"ok": True}


async def studio_control(action: str, *, volume: int | None = None, position_ms: int | None = None,
                         state: bool | None = None, device_id: str | None = None) -> dict[str, Any]:
    """Boutons de la vue Musique : en plus de control(), reprise, aléatoire, position, changement d'appareil."""
    if action == "resume":
        await _set_playing(True)
    elif action == "shuffle":
        await _api("PUT", "/me/player/shuffle", params={"state": "true" if state else "false"})
    elif action == "seek":
        await _api("PUT", "/me/player/seek", params={"position_ms": max(0, int(position_ms or 0))})
    elif action == "transfer":
        if not device_id:
            raise SpotifyError("Appareil manquant")
        await _api("PUT", "/me/player", body={"device_ids": [device_id], "play": True})
    else:
        return await control(action, volume)
    return {"ok": True}
