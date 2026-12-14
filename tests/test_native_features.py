"""Nova Studio : types de notification, réponse depuis une notification, fichiers partagés depuis le téléphone.
Données isolées (conftest), réseau simulé."""

import asyncio
import json

import pytest
from starlette.testclient import TestClient

from backend import push, sharing
from backend.main import app


def _client() -> TestClient:
    return TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420", headers={"X-Nova": "1"})


def test_types_et_reponse_dans_le_message(monkeypatch, data_dir):
    sent = []
    monkeypatch.setattr(push, "_subs_path", lambda: data_dir / "subs-kinds.json")
    monkeypatch.setattr(push, "_paired", lambda subs: subs)
    monkeypatch.setattr(push, "_send_one", lambda sub, payload: sent.append(json.loads(payload)) or "ok")
    push._save([{"endpoint": "https://push.example/1", "keys": {}}])
    for kw in ({"tag": "todo-4", "todo_id": 4}, {"tag": "ticket-12"}, {"tag": "conv-ab"}, {"tag": "morning"},
               {"tag": "ticket-12", "reply": "conv-xyz"}):
        asyncio.run(push.send_all("T", "B", **kw))
    assert [m["kind"] for m in sent] == ["reminder", "ticket", "session", "nova", "session"]
    assert sent[-1]["reply"] == "conv-xyz" and "reply" not in sent[0]


def test_reponse_depuis_une_notification(monkeypatch):
    from backend import main
    got = []

    async def handle(text, cid, mode, send, ticket=None):
        got.append((text, cid, mode.value))

    monkeypatch.setattr(main.agent, "handle", handle)
    cid = main.memory.ensure_conversation(None, "Question de test")
    client = _client()
    assert client.post(f"/api/chat/{cid}/reply", json={"text": "  oui, vas-y  "}).status_code == 200
    assert client.post("/api/chat/inconnue/reply", json={"text": "oui"}).status_code == 404
    assert client.post(f"/api/chat/{cid}/reply", json={"text": ""}).status_code == 422
    for _ in range(50):
        if got:
            break
        asyncio.run(asyncio.sleep(0.01))
    # Mode choisi dans le Studio (« Mac seulement » reste sur le Mac), et fin du tour notifiée ensuite.
    assert got and got[0][0] == "oui, vas-y" and got[0][1] == cid and got[0][2] == main.router.mode.value
    assert main.memory.get_meta(cid).get("notify_next") is True


def test_suite_depuis_une_notification_toujours_notifiee(monkeypatch):
    from backend import alerts, main
    sent = []

    async def fake(title, body, url, tag, reply=None):
        sent.append((title, reply))

    monkeypatch.setattr(alerts, "_notify", fake)
    alerts.setup(main.memory)
    cid = main.memory.ensure_conversation(None, "Courte")
    asyncio.run(alerts.turn_finished(cid, "Courte", None, "done", 20))
    assert sent == []                                  # tour court ordinaire : pas d'alerte
    main.memory.set_meta(cid, notify_next=True)
    asyncio.run(alerts.turn_finished(cid, "Courte", None, "awaiting", 20, "Et ensuite ?"))
    asyncio.run(alerts.turn_finished(cid, "Courte", None, "done", 20))
    assert sent == [("Tâche en attente de ta réponse", cid)]   # une fois, puis plus rien


def test_fichiers_partages(monkeypatch, data_dir, tmp_path):
    from backend import work
    from backend.config import settings
    monkeypatch.setattr(settings, "memory_dir", str(tmp_path / "memoire"), raising=False)
    monkeypatch.setattr(type(settings), "memory_path", property(lambda self: tmp_path / "memoire"), raising=False)
    client = _client()
    r = client.post("/api/share/files", files={"file": ("photo du reçu.jpg", b"\xff\xd8 image", "image/jpeg")})
    assert r.status_code == 200
    first = r.json()
    assert first["name"] == "photo du reçu.jpg" and first["size"] == 8 and len(first["id"]) == 16
    second = client.post("/api/share/files", files={"file": ("../../etc/passwd", b"x", "text/plain")}).json()
    assert second["name"] == "passwd"                       # jamais hors de son dossier
    assert {f["id"] for f in client.get("/api/share/files", params={"ids": f"{first['id']},{second['id']},zz"}).json()} \
        == {first["id"], second["id"]}
    assert client.post("/api/share/files", files={"file": ("vide.txt", b"", "text/plain")}).status_code == 400
    # Garder dans la mémoire : rangé dans Partages, plus en attente.
    kept = client.post(f"/api/share/files/{first['id']}/keep").json()
    assert (tmp_path / "memoire" / "Partages" / kept["name"]).read_bytes() == b"\xff\xd8 image"
    assert client.post(f"/api/share/files/{first['id']}/keep").status_code == 404
    # Joindre à un ticket : même chemin qu'un fichier déposé sur sa fiche.
    saved = []
    monkeypatch.setattr(work, "ticket_save_file", lambda n, name, data: saved.append((n, name, data)) or
                        {"name": name, "size": len(data), "path": "x"})

    async def no_comment(n, text):
        return None

    monkeypatch.setattr(work, "ticket_comment", no_comment)
    assert client.post(f"/api/share/files/{second['id']}/ticket", json={"number": 7}).status_code == 409  # pas de tickets
    monkeypatch.setattr(type(settings.work), "enabled", property(lambda self: True), raising=False)

    async def ticket_get(n):
        if n != 7:
            raise work.TicketNotFound("issue introuvable")
        return {"number": n}

    monkeypatch.setattr(work, "ticket_get", ticket_get)
    assert client.post(f"/api/share/files/{second['id']}/ticket", json={"number": 0}).status_code == 422
    # Numéro mal tapé : refusé, et le fichier reste partagé.
    assert client.post(f"/api/share/files/{second['id']}/ticket", json={"number": 9999}).status_code == 404
    assert client.post(f"/api/share/files/{second['id']}/ticket", json={"number": 7}).status_code == 200
    assert saved == [(7, "passwd", b"x")]
    assert client.post("/api/share/files/../keep").status_code in (404, 405)
    # Formulaire sans l'en-tête du Studio (page tierce) : refusé.
    bare = TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    assert bare.post("/api/share/files", files={"file": ("x.txt", b"x", "text/plain")}).status_code == 403
    with pytest.raises(LookupError):
        sharing._path("pas-un-id")
