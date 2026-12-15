"""Notifications de l'appli Android par Firebase Cloud Messaging (backend/fcm.py, push.py) : chiffrement de bout en
bout, abonnement, envoi, jeton périmé, routes. Aucun appel à Google : le réseau est simulé."""

import base64
import json
import os

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from starlette.testclient import TestClient

from backend import fcm, push
from backend.main import app


def _key() -> str:
    return base64.b64encode(os.urandom(32)).decode()


def _open(key_b64: str, data: dict[str, str]) -> dict:
    plain = AESGCM(base64.b64decode(key_b64)).decrypt(base64.b64decode(data["n"]), base64.b64decode(data["c"]), None)
    return json.loads(plain)


@pytest.fixture
def creds(tmp_path, monkeypatch):
    """Clé de service factice (clé RSA de test), sans réseau."""
    pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    path = tmp_path / "service-account.json"
    path.write_text(json.dumps({"type": "service_account", "project_id": "nova-test", "private_key": pem,
                                "client_email": "sa@nova-test.iam.gserviceaccount.com"}), encoding="utf-8")
    monkeypatch.setenv("NOVA_FCM_CREDENTIALS", str(path))
    fcm._token.clear()
    yield path
    fcm._token.clear()


class FakeResponse:
    def __init__(self, status: int, body: dict | None = None):
        self.status_code = status
        self._body = body or {}
        self.text = json.dumps(self._body)

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


def test_google_ne_voit_que_du_chiffre():
    key = _key()
    data = fcm.seal(key, {"title": "Rappel : banque", "body": "Payer le loyer", "url": "/?view=todo"})
    assert "banque" not in json.dumps(data) and "loyer" not in json.dumps(data)
    assert _open(key, data) == {"title": "Rappel : banque", "body": "Payer le loyer", "url": "/?view=todo"}
    with pytest.raises(Exception):  # noqa: B017 - toute erreur de déchiffrement convient
        _open(_key(), data)                    # une autre clé ne lit rien


def test_message_trop_long_raccourci_sous_la_limite_fcm():
    key = _key()
    data = fcm.seal(key, {"title": "T", "body": "é" * 5000})
    assert len(json.dumps({"data": data}).encode()) < 4096
    assert _open(key, data)["body"].endswith("…")


def test_cle_d_appareil_invalide_refusee():
    with pytest.raises(ValueError):
        fcm.seal(base64.b64encode(b"court").decode(), {"title": "x"})
    with pytest.raises(ValueError):
        push.subscribe_native("jeton", base64.b64encode(b"court").decode())


def test_statut_sans_et_avec_cle(creds, monkeypatch):
    monkeypatch.setenv("NOVA_GOOGLE_SERVICES", str(creds.parent / "absent.json"))
    assert fcm.status() == {"configured": True, "project_id": "nova-test", "mismatch": False}
    # google-services.json (celui de l'appli) d'un autre projet que la clé de service : signalé.
    gs = creds.parent / "google-services.json"
    gs.write_text(json.dumps({"project_info": {"project_id": "autre-projet"}}), encoding="utf-8")
    monkeypatch.setenv("NOVA_GOOGLE_SERVICES", str(gs))
    assert fcm.status()["mismatch"] is True
    monkeypatch.setenv("NOVA_FCM_CREDENTIALS", str(creds.parent / "absent.json"))
    assert fcm.status()["configured"] is False


def test_envoi_chiffre_et_jeton_perime_retire(creds, monkeypatch, data_dir):
    sent = []
    responses = {"ok-token": FakeResponse(200, {"name": "m1"}),
                 "dead-token": FakeResponse(404, {"error": {"status": "NOT_FOUND", "details": "UNREGISTERED"}}),
                 "other-project": FakeResponse(403, {"error": {"status": "PERMISSION_DENIED",
                                                               "details": "SENDER_ID_MISMATCH"}})}

    def fake_post(url, **kw):
        if url == fcm.TOKEN_URL:
            assert kw["data"]["grant_type"].endswith("jwt-bearer") and kw["data"]["assertion"].count(".") == 2
            return FakeResponse(200, {"access_token": "acces", "expires_in": 3600})
        assert url == "https://fcm.googleapis.com/v1/projects/nova-test/messages:send"
        assert kw["headers"]["Authorization"] == "Bearer acces"
        sent.append(kw["json"]["message"])
        return responses[kw["json"]["message"]["token"]]
    monkeypatch.setattr(fcm.httpx, "post", fake_post)
    subs_file = data_dir / "push_subscriptions.json"
    before = subs_file.read_text(encoding="utf-8") if subs_file.exists() else None
    try:
        subs_file.write_text("[]", encoding="utf-8")
        k1, k2 = _key(), _key()
        push.subscribe_native("ok-token", k1, "Pixel", None)
        push.subscribe_native("dead-token", k2, "Vieux", None)
        push.subscribe_native("other-project", _key(), "Autre projet", None)
        import asyncio
        ok = asyncio.run(push.send_all("Rappel", "Payer le loyer", url="/?view=todo", tag="todo-1"))
        assert ok == 1
        by_token = {m["token"]: m for m in sent}
        assert "loyer" not in json.dumps(by_token["ok-token"])
        assert _open(k1, by_token["ok-token"]["data"])["body"] == "Payer le loyer"
        assert by_token["ok-token"]["android"]["priority"] == "HIGH"
        remaining = [s["endpoint"] for s in json.loads(subs_file.read_text(encoding="utf-8"))]
        assert remaining == ["fcm:ok-token"]   # jeton périmé ou d'un autre projet Firebase : retiré
    finally:
        if before is None:
            subs_file.unlink(missing_ok=True)
        else:
            subs_file.write_text(before, encoding="utf-8")


def test_un_seul_abonnement_d_appli_par_appareil(data_dir):
    subs_file = data_dir / "push_subscriptions.json"
    before = subs_file.read_text(encoding="utf-8") if subs_file.exists() else None
    try:
        subs_file.write_text("[]", encoding="utf-8")
        push.subscribe_native("ancien", _key(), "Pixel", "dev-1")
        push.subscribe_native("nouveau", _key(), "Pixel", "dev-1")    # jeton renouvelé par Firebase
        push.subscribe_native("autre", _key(), "Autre", "dev-2")
        assert sorted(s["endpoint"] for s in json.loads(subs_file.read_text(encoding="utf-8"))) == [
            "fcm:autre", "fcm:nouveau"]
        assert push.forget_device("dev-1") == 1                         # appareil retiré : plus d'envoi vers lui
    finally:
        if before is None:
            subs_file.unlink(missing_ok=True)
        else:
            subs_file.write_text(before, encoding="utf-8")


def test_routes(creds, monkeypatch, data_dir):
    monkeypatch.setenv("NOVA_GOOGLE_SERVICES", str(creds.parent / "absent.json"))
    client = TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    assert client.get("/api/push/native").json() == {"configured": True, "project_id": "nova-test",
                                                     "mismatch": False}
    subs_file = data_dir / "push_subscriptions.json"
    before = subs_file.read_text(encoding="utf-8") if subs_file.exists() else None
    try:
        r = client.post("/api/push/native", json={"token": "t", "key": _key(), "label": "Appli"})
        assert r.status_code == 200
        assert client.post("/api/push/native", json={"token": "t", "key": "pas-une-cle"}).status_code == 400
        # Appli construite pour un autre projet Firebase : refusée, avec la marche à suivre.
        r = client.post("/api/push/native", json={"token": "t", "key": _key(), "project": "autre-projet"})
        assert r.status_code == 409 and "reconstruis" in r.json()["detail"]
        monkeypatch.setenv("NOVA_FCM_CREDENTIALS", str(creds.parent / "absent.json"))
        assert client.post("/api/push/native", json={"token": "t", "key": _key()}).status_code == 409
    finally:
        if before is None:
            subs_file.unlink(missing_ok=True)
        else:
            subs_file.write_text(before, encoding="utf-8")


def test_releve_sans_firebase(monkeypatch, data_dir):
    """Sans Firebase, l'appli relève ses notifications : elles attendent pour son appareil seul, jusqu'à ce qu'elle
    dise les avoir reçues (une relève perdue en route est refaite)."""
    monkeypatch.setattr(push, "_subs_path", lambda: data_dir / "subs-poll.json")
    monkeypatch.setattr(push, "_outbox_path", lambda: data_dir / "outbox-poll.json")
    monkeypatch.setattr(push, "_paired", lambda subs: subs)
    with pytest.raises(ValueError):
        push.subscribe_poll("Appli", None)           # appareil inconnu : pas de file à son nom
    push.subscribe_native("jeton", _key(), "Appli", "tel-1")
    push.subscribe_poll("Appli (Pixel)", "tel-1")    # remplace l'abonnement FCM du même appareil
    push.subscribe_poll("Autre", "tel-2")
    assert sorted(s["endpoint"] for s in push._load()) == ["poll:tel-1", "poll:tel-2"]
    import asyncio
    assert asyncio.run(push.send_all("Rappel", "Payer le loyer", url="/?view=todo", todo_id=4)) == 2
    got = push.queued("tel-1")
    assert [(m["title"], m["todo_id"]) for m in got["messages"]] == [("Rappel", 4)]
    assert push.queued("tel-1")["messages"] == got["messages"]       # pas confirmée : encore là
    assert push.queued("tel-1", got["last"]) == {"messages": [], "last": got["last"]}   # reçue : partie
    push.forget_device("tel-2")                      # appareil retiré : sa file part avec lui
    assert push.queued("tel-2")["messages"] == [] and [s["endpoint"] for s in push._load()] == ["poll:tel-1"]
    # Au plus 30 notifications gardées, et pas plus de 12 h ; « id » toujours croissant.
    for i in range(35):
        push._queue("tel-1", {"title": str(i)})
    data = push._outbox_load()
    ids = [m["id"] for m in data["tel-1"]]
    assert ids == sorted(set(ids))
    data["tel-1"][0]["at"] -= 13 * 3600
    push._outbox_save(data)
    assert [m["title"] for m in push.queued("tel-1")["messages"]] == [str(i) for i in range(6, 35)]


def test_routes_releve_et_boutons_des_rappels(monkeypatch, data_dir):
    from backend import main, work
    monkeypatch.setattr(push, "_subs_path", lambda: data_dir / "subs-routes.json")
    monkeypatch.setattr(push, "_outbox_path", lambda: data_dir / "outbox-routes.json")
    monkeypatch.setattr(main, "_device_of", lambda request, allow_query=False: "tel-9")
    client = TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    assert client.post("/api/push/native", json={"mode": "poll", "label": "Appli"}).status_code == 200
    push._queue("tel-9", {"title": "Rappel"})
    got = client.get("/api/push/poll").json()
    assert got["messages"] == [{"title": "Rappel"}]
    assert client.get("/api/push/poll", params={"after": got["last"]}).json()["messages"] == []
    calls = []
    monkeypatch.setattr(work, "todo_update", lambda todo_id, **f: calls.append((todo_id, f)) or {"id": todo_id})
    assert client.post("/api/todos/7/reminder", json={"action": "done"}).status_code == 200
    assert client.post("/api/todos/7/reminder", json={"action": "snooze"}).status_code == 200
    assert client.post("/api/todos/7/reminder", json={"action": "supprimer"}).status_code == 422
    assert calls[0][1]["done"] is True and calls[0][1]["remind_at"] is None
    assert calls[1][1]["done"] is None and calls[1][1]["remind_at"]


def test_releve_sans_appairage(monkeypatch, data_dir):
    """Appairage coupé : la file de relève porte l'identifiant de l'installation de l'appli."""
    from backend.config import settings
    monkeypatch.setattr(push, "_subs_path", lambda: data_dir / "subs-libre.json")
    monkeypatch.setattr(push, "_outbox_path", lambda: data_dir / "outbox-libre.json")
    monkeypatch.setattr(settings.security, "device_pairing", False)
    client = TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    install = "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0"
    assert client.post("/api/push/native", json={"mode": "poll", "label": "Appli"}).status_code == 400
    assert client.post("/api/push/native", json={"mode": "poll", "install": "x;rm"}).status_code == 400
    assert client.post("/api/push/native", json={"mode": "poll", "install": install}).status_code == 200
    assert [s["endpoint"] for s in push._paired(push._load())] == [f"poll:app-{install}"]
    push._queue(f"app-{install}", {"title": "Rappel"})
    assert client.get("/api/push/poll", params={"install": install}).json()["messages"] == [{"title": "Rappel"}]
    assert client.get("/api/push/poll", params={"install": "autre-install"}).json()["messages"] == []
