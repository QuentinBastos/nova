"""Notifications du Mac par Nova.app (icône planète), avec repli sur osascript."""

import asyncio

import pytest
from starlette.testclient import TestClient

from backend import desktop_notify, devices, oskit
from backend.main import app


@pytest.fixture
def mac(monkeypatch):
    monkeypatch.setattr(oskit, "IS_MAC", True)
    monkeypatch.setattr(oskit, "IS_WIN", False)
    monkeypatch.setattr(oskit, "notifications_available", lambda: (True, "test"))
    calls = []

    async def fake_run(*args, **kwargs):
        calls.append(args)
        return 0, ""
    monkeypatch.setattr(oskit, "run", fake_run)
    return calls


def test_remise_a_nova_app():
    assert desktop_notify.deliver("Titre", "Texte") is False          # personne à l'écoute
    queue = desktop_notify.subscribe()
    try:
        assert desktop_notify.deliver("Titre", "Texte", "http://127.0.0.1:8430/?ticket=7") is True
        event = queue.get_nowait()
        assert event == {"type": "notify", "title": "Titre", "body": "Texte",
                         "url": "http://127.0.0.1:8430/?ticket=7", "sound": "Glass"}
    finally:
        desktop_notify.unsubscribe(queue)


def test_mac_passe_par_nova_app_sinon_osascript(mac, monkeypatch):
    monkeypatch.setattr(oskit, "desktop_sink", lambda *a: True)
    assert asyncio.run(oskit.notify("T", "x", url="/?ticket=7")) is True
    assert mac == []                                                    # pas d'osascript
    monkeypatch.setattr(oskit, "desktop_sink", lambda *a: False)
    assert asyncio.run(oskit.notify("T", "x")) is True
    assert mac and mac[0][0] == "osascript" and "T" in mac[0] and "x" in mac[0]


def test_outil_mcp_passe_par_le_backend(mac, monkeypatch):
    sent = []
    monkeypatch.setattr(oskit, "desktop_sink", None)
    monkeypatch.setattr(oskit, "_post_to_backend", lambda *a: sent.append(a) or True)
    assert asyncio.run(oskit.notify("T", "x", url="/?c=abc")) is True
    assert sent[0][3] == "http://127.0.0.1:8430/?c=abc" and mac == []


def test_routes_reservees_a_la_machine_maison():
    native = TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    r = native.post("/api/notify/desktop", json={"title": "T", "body": "x"})
    assert r.status_code == 200 and r.json() == {"delivered": False}
    # Un appareil appairé (téléphone) n'y a pas accès : réservé aux processus de la machine maison.
    token, _ = devices.register("Téléphone de test")
    phone = TestClient(app, client=("100.64.1.2", 50000))
    phone.cookies.set(devices.COOKIE, token)
    assert phone.get("/api/status").status_code == 200
    assert phone.post("/api/notify/desktop", json={"title": "T"}, headers={"X-Nova": "1"}).status_code == 403
    assert phone.get("/api/notify/stream").status_code == 403


def test_outil_mcp_envoie_le_jeton_local(monkeypatch):
    """Sans le jeton, POST /api/notify/desktop serait refusé dès que trust_local_clients est faux."""
    import io
    import urllib.request

    from backend import devices

    seen = {}

    def fake_urlopen(req, timeout):
        seen.update({k.lower(): v for k, v in req.header_items()})
        return io.BytesIO(b'{"delivered": true}')
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    token = devices.ensure_app_token()   # écrit d'habitude par le lifespan, ici dans le dossier de test
    assert token and devices.local_headers() == {"Authorization": f"Bearer {token}"}
    assert oskit._post_to_backend("T", "x", "Glass", None) is True
    assert seen["authorization"] == f"Bearer {token}"
    assert seen["x-nova"] == "1"


def test_interrupteur_linux_persistant(monkeypatch):
    """Comme launchctl enable/disable et schtasks /ENABLE//DISABLE : l'état survit au redémarrage."""
    for flag, value in (("IS_MAC", False), ("IS_WIN", False)):
        monkeypatch.setattr(oskit, flag, value)
    calls = []

    async def fake_run(*args, **kwargs):
        calls.append(args)
        return 0, ""
    monkeypatch.setattr(oskit, "run", fake_run)
    asyncio.run(oskit.service_set("voice", True))
    asyncio.run(oskit.service_set("voice", False))
    assert calls == [("systemctl", "--user", "enable", "--now", "nova-voice.service"),
                     ("systemctl", "--user", "disable", "--now", "nova-voice.service")]
