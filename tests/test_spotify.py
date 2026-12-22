"""Spotify à la voix : connexion PKCE, choix de ce qu'on joue et de l'appareil, renouvellement du jeton, erreurs dites
en français. Spotify est simulé (aucun réseau), les données sont celles des tests (conftest)."""

import asyncio
import base64
import hashlib
import json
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
        if url.path == "/v1/me/player/devices":
            return httpx.Response(200, json={"devices": self.devices})
        if url.path == "/v1/search":
            return httpx.Response(200, json=self.search)
        if url.path.startswith("/v1/me/player"):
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
