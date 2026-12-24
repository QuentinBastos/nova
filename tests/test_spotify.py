"""Spotify à la voix : connexion PKCE, choix de ce qu'on joue et de l'appareil, renouvellement du jeton, erreurs dites
en français. Spotify est simulé (aucun réseau), les données sont celles des tests (conftest)."""

import asyncio
import base64
import hashlib
import json
import os
import stat
import time
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from starlette.testclient import TestClient

from backend import main, spotify
from mcp_servers import music_tools

CID = "0123456789abcdef0123456789abcdef"


class FakeSpotify:
    """Comptes et API de Spotify simulés : enregistre les appels, rend des réponses écrites d'avance."""

    def __init__(self):
        self.calls: list[tuple[str, str, dict, object]] = []
        self.devices = [{"id": "mac", "type": "Computer", "name": "MacBook", "is_active": False},
                        {"id": "tel", "type": "Smartphone", "name": "Pixel 10 Pro", "is_active": False}]
        self.search = {"artists": {"items": [{"name": "ZUTOMAYO", "uri": "spotify:artist:zuto"}]},
                       "tracks": {"items": [{"name": "Byoushin wo Kamu", "uri": "spotify:track:byou",
                                             "artists": [{"name": "ZUTOMAYO"}]}]},
                       "albums": {"items": []}, "playlists": {"items": [None]}}
        self.state = None
        self.restricted = False
        self.verifier_ok = None
        self.tokens = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        body = request.content.decode() if request.content else ""
        self.calls.append((request.method, url.path, dict(url.params), body))
        if url.host == "accounts.spotify.com":
            form = parse_qs(body)
            self.tokens += 1
            if form["grant_type"] == ["authorization_code"]:
                self.verifier_ok = form.get("code_verifier", [""])[0]
                return httpx.Response(200, json={"access_token": "a1", "refresh_token": "r1", "expires_in": 3600})
            return httpx.Response(200, json={"access_token": "a2", "expires_in": 3600})
        if url.path == "/v1/me":
            return httpx.Response(200, json={"display_name": "Alex", "product": "premium"})
        if url.path == "/v1/me/player" and request.method == "GET":
            return httpx.Response(200, json=self.state) if self.state else httpx.Response(204)
        if url.path == "/v1/me/playlists":
            return httpx.Response(200, json={"items": [{"name": "Matin", "uri": "spotify:playlist:abc",
                                                        "images": [{"url": "https://i.scdn.co/m", "width": 300}],
                                                        "tracks": {"total": 12}}]})
        if url.path == "/v1/me/player/devices":
            return httpx.Response(200, json={"devices": self.devices})
        if url.path == "/v1/search":
            return httpx.Response(200, json=self.search)
        if url.path.startswith("/v1/me/player"):
            if self.restricted:   # réponse réelle de Spotify à une pause déjà faite
                return httpx.Response(403, json={"error": {"status": 403, "reason": "UNKNOWN",
                                                           "message": "Player command failed: Restriction violated"}})
            return httpx.Response(204)
        return httpx.Response(404, json={"error": {"status": 404, "message": "inconnu"}})


@pytest.fixture
def fake(monkeypatch, data_dir):
    sp = FakeSpotify()
    real = httpx.AsyncClient
    monkeypatch.setattr(spotify.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(sp.handler), **kw))
    spotify.setup(main.memory)
    spotify.forget()
    main.memory.kv_set("spotify_client_id", CID)
    yield sp
    spotify.forget()
    main.memory.kv_set("spotify_client_id", "")


def _link(sp):
    url = urlparse(spotify.login_url("http://127.0.0.1:8430"))
    q = parse_qs(url.query)
    asyncio.run(spotify.finish_login(q["state"][0], "code-de-spotify"))
    return q


@pytest.mark.parametrize("origin,ok", [
    ("http://127.0.0.1:8430", True), ("https://mac.tail1234.ts.net:8430", True),
    ("http://localhost:8430", False), ("http://mac.tail1234.ts.net:8430", False),
    ("https://evil.example", False), ("https://mac.ts.net:8430/chemin", False),
    ("https://x@mac.ts.net", False),
])
def test_adresses_de_retour(origin, ok):
    assert spotify.valid_origin(origin) is ok


def test_connexion_pkce_puis_jeton_garde(fake):
    q = _link(fake)
    assert q["client_id"] == [CID] and q["code_challenge_method"] == ["S256"]
    assert q["redirect_uri"] == ["http://127.0.0.1:8430/backend/api/spotify/callback"]
    expected = base64.urlsafe_b64encode(hashlib.sha256(fake.verifier_ok.encode()).digest()).rstrip(b"=").decode()
    assert q["code_challenge"] == [expected]               # le secret ne part qu'à l'échange, et correspond
    st = spotify.status()
    assert st["linked"] and st["account"] == "Alex"
    if os.name != "nt":   # Windows n'a pas les droits Unix
        assert stat.S_IMODE(spotify._token_file().stat().st_mode) == 0o600
    with pytest.raises(spotify.SpotifyError, match="expiré ou déjà utilisé"):
        asyncio.run(spotify.finish_login(q["state"][0], "encore"))   # un lien ne sert qu'une fois


def test_artiste_nomme_joue_sur_le_telephone(fake):
    _link(fake)
    said = asyncio.run(spotify.play("Zutomayo"))
    method, path, params, body = fake.calls[-1]
    assert (method, path, params) == ("PUT", "/v1/me/player/play", {"device_id": "tel"})
    assert json.loads(body) == {"context_uri": "spotify:artist:zuto"}
    assert said["said"] == "Je lance les titres de ZUTOMAYO sur Pixel 10 Pro"
    search = next(c for c in fake.calls if c[1] == "/v1/search")
    assert "market" not in search[2]       # « from_token » demanderait l'accès au profil privé : 403


def test_morceau_et_appareil_deja_actif(fake):
    _link(fake)
    fake.devices[0]["is_active"] = True
    asyncio.run(spotify.play("byoushin wo kamu"))
    _m, _p, params, body = fake.calls[-1]
    assert params == {"device_id": "mac"} and json.loads(body) == {"uris": ["spotify:track:byou"]}


def test_aucun_appareil_ouvert(fake):
    _link(fake)
    fake.devices = []
    with pytest.raises(spotify.SpotifyError, match="ouvre Spotify sur ton téléphone"):
        asyncio.run(spotify.play("Zutomayo"))


def test_jeton_renouvele(fake):
    _link(fake)
    tok = spotify._load()
    tok["expires_at"] = time.time() - 1
    spotify._save(tok)
    asyncio.run(spotify.control("pause"))
    assert spotify._load()["access_token"] == "a2" and spotify._load()["refresh_token"] == "r1"
    assert fake.calls[-1][:2] == ("PUT", "/v1/me/player/pause")


def test_commandes(fake):
    _link(fake)
    assert asyncio.run(spotify.control("volume", 130))["said"] == "Volume à 100 %"
    assert fake.calls[-1][2] == {"volume_percent": "100"}
    assert asyncio.run(spotify.control("next"))["said"] == "Morceau suivant"
    assert asyncio.run(spotify.control("now_playing"))["said"] == "Rien ne joue sur Spotify en ce moment"


@pytest.mark.parametrize("action,playing", [("pause", False), ("resume", True)])
def test_commande_deja_faite_ailleurs(fake, action, playing):
    """Pause faite sur le téléphone, puis Pause touchée dans Nova : Spotify refuse, mais c'est bien en pause."""
    _link(fake)
    fake.restricted, fake.state = True, {"is_playing": playing}
    assert asyncio.run(spotify.studio_control(action))["ok"] is True
    fake.state = {"is_playing": not playing}   # vrai refus : dit, et en français
    with pytest.raises(spotify.SpotifyError, match="n'accepte pas cette commande"):
        asyncio.run(spotify.studio_control(action))


def test_refus_de_spotify_dit_en_francais(fake):
    _link(fake)
    fake.restricted = True
    with pytest.raises(spotify.SpotifyError) as exc:
        asyncio.run(spotify.control("next"))
    assert "Restriction" not in str(exc.value) and "n'accepte pas" in str(exc.value)


def test_outil_sans_compte_relie(fake):
    out = asyncio.run(music_tools.music("play", "Zutomayo"))
    assert out == {"ok": False, "error": "Spotify n'est pas relié à Nova (Réglages > Spotify)"}


def test_client_id_et_routes(fake):
    client = TestClient(main.app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420",
                        headers={"X-Nova": "1"})
    assert client.post("/api/spotify/client", json={"client_id": "pas-un-id"}).status_code == 400
    assert client.post("/api/spotify/client", json={"client_id": CID.upper()}).json()["client_id"] == CID
    r = client.get("/api/spotify/login", params={"origin": "https://mac.tail1234.ts.net:8430"},
                   follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].startswith(spotify.AUTH_URL)
    assert client.get("/api/spotify/login", params={"origin": "https://evil.example"}).status_code == 400
    bad = client.get("/api/spotify/callback", params={"state": "inconnu", "code": "x"})
    assert bad.status_code == 400 and "expiré" in bad.text
    assert client.get("/api/spotify/callback", params={"error": "access_denied"}).status_code == 400
    assert "music" in main.settings.agent.local_tools


def test_etat_du_lecteur(fake):
    _link(fake)
    assert asyncio.run(spotify.player()) == {}                       # rien ne joue
    fake.state = {"is_playing": True, "progress_ms": 4000, "shuffle_state": False,
                  "item": {"name": "TAIDADA", "uri": "spotify:track:t", "duration_ms": 200000,
                           "artists": [{"name": "ZUTOMAYO"}],
                           "album": {"name": "Single", "images": [{"url": "https://i.scdn.co/640", "width": 640},
                                                                  {"url": "https://i.scdn.co/300", "width": 300}]}},
                  "device": {"id": "tel", "name": "Pixel 10 Pro", "type": "Smartphone", "volume_percent": 60,
                             "supports_volume": False}}
    st = asyncio.run(spotify.player())
    assert st["playing"] and st["item"]["image"] == "https://i.scdn.co/300" and st["item"]["artists"] == "ZUTOMAYO"
    assert st["device"] == {"id": "tel", "name": "Pixel 10 Pro", "type": "Smartphone", "volume": 60,
                            "volume_ok": False}


def test_podcast_en_lecture(fake):
    """Sans `additional_types`, Spotify rend un morceau vide pendant un podcast : la vue disait « Rien ne joue »."""
    _link(fake)
    fake.state = {"is_playing": True, "progress_ms": 1000,
                  "item": {"name": "Épisode 12", "uri": "spotify:episode:e", "duration_ms": 1800000, "images": [],
                           "show": {"name": "Le Podcast", "images": [{"url": "https://i.scdn.co/p", "width": 300}]}}}
    st = asyncio.run(spotify.player())
    assert fake.calls[-1][2] == {"additional_types": "track,episode"}
    assert (st["item"]["name"], st["item"]["artists"], st["item"]["image"]) == \
        ("Épisode 12", "Le Podcast", "https://i.scdn.co/p")
    fake.state = {"is_playing": True, "item": None}   # publicité : rien à montrer, mais ça joue
    assert asyncio.run(spotify.player())["playing"] is True


def test_recherche_playlists_et_lecture_touchee(fake):
    _link(fake)
    found = asyncio.run(spotify.search_all("zutomayo"))
    assert found["artists"][0] == {"name": "ZUTOMAYO", "uri": "spotify:artist:zuto", "image": ""}
    assert found["playlists"] == []                                   # Spotify rend parfois des trous (None)
    assert asyncio.run(spotify.playlists()) == [{"name": "Matin", "uri": "spotify:playlist:abc",
                                                  "image": "https://i.scdn.co/m", "tracks": 12}]
    asyncio.run(spotify.play_uri("spotify:playlist:abc"))
    assert json.loads(fake.calls[-1][3]) == {"context_uri": "spotify:playlist:abc"}
    for bad in ("spotify:user:x", "https://open.spotify.com/x", "spotify:track:../x"):
        with pytest.raises(spotify.SpotifyError):
            asyncio.run(spotify.play_uri(bad))


def test_boutons_de_la_vue(fake):
    _link(fake)
    asyncio.run(spotify.studio_control("transfer", device_id="mac"))
    assert fake.calls[-1][:2] == ("PUT", "/v1/me/player") and json.loads(fake.calls[-1][3]) == \
        {"device_ids": ["mac"], "play": True}
    asyncio.run(spotify.studio_control("shuffle", state=True))
    assert fake.calls[-1][2] == {"state": "true"}
    asyncio.run(spotify.studio_control("seek", position_ms=61000))
    assert fake.calls[-1][2] == {"position_ms": "61000"}
    with pytest.raises(spotify.SpotifyError):
        asyncio.run(spotify.studio_control("transfer"))


def test_relier_de_nouveau_pour_les_playlists(fake):
    _link(fake)
    assert spotify.status()["relink"] is False                       # relié avec tous les accès
    tok = spotify._load()
    tok.pop("scope")                                                 # relié par la première version
    spotify._save(tok)
    assert spotify.status()["relink"] is True


def test_routes_de_la_vue(fake):
    _link(fake)
    client = TestClient(main.app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420",
                        headers={"X-Nova": "1"})
    assert client.get("/api/spotify/player").json() == {}
    assert client.post("/api/spotify/control", json={"action": "pause"}).json()["ok"] is True
    assert client.post("/api/spotify/control", json={"action": "eject"}).status_code == 422
    fake.devices = []
    r = client.post("/api/spotify/play", json={"uri": "spotify:artist:zuto"})
    assert r.status_code == 409 and "ouvre Spotify" in r.json()["detail"]
