"""Conversations (troisième relecture) : pages de la liste avec un curseur, 404 pour une conversation inconnue
(lecture et suppression), et message d'une réponse dont la conversation a été supprimée pendant qu'elle s'écrivait."""

import logging

import pytest
from starlette.testclient import TestClient

from backend.main import app, memory


def _client() -> TestClient:
    return TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420", headers={"X-Nova": "1"})


@pytest.fixture
def futures():
    """Sept conversations placées en tête de liste (dates dans le futur), dont deux à la même date : l'ordre
    départage par identifiant. Supprimées à la fin."""
    ids = []
    for i, at in enumerate([9e9 + 7, 9e9 + 6, 9e9 + 5, 9e9 + 5, 9e9 + 4, 9e9 + 3, 9e9 + 2]):
        cid = memory.create_conversation(f"Pagination zorglub {i}")
        memory._q("UPDATE conversations SET updated_at=? WHERE id=?", (at, cid))
        ids.append(cid)
    expected = [r["id"] for r in memory._q(
        f"SELECT id FROM conversations WHERE id IN ({','.join('?' * len(ids))}) ORDER BY updated_at DESC, id DESC",
        tuple(ids))]
    yield expected
    for cid in ids:
        memory.delete_conversation(cid)


def _walk(client, **params):
    seen, cursor, pages = [], None, 0
    while True:
        query = {"paged": "1", **params}
        if cursor:
            query["before"] = cursor
        r = client.get("/api/conversations", params=query)
        assert r.status_code == 200, r.text
        page = r.json()
        seen += [c["id"] for c in page["conversations"]]
        pages += 1
        cursor = page["next"]
        if not cursor or pages > 50:
            return seen, pages


def test_pages_de_la_liste_sans_trou_ni_doublon(futures):
    client = _client()
    first = client.get("/api/conversations", params={"paged": "1", "limit": 3}).json()
    assert [c["id"] for c in first["conversations"]] == futures[:3]
    assert first["next"]
    second = client.get("/api/conversations", params={"before": first["next"], "limit": 3}).json()
    assert [c["id"] for c in second["conversations"]] == futures[3:6]
    # Parcours complet par pages de 2 : les sept, dans l'ordre, chacune une fois, puis le reste de la base.
    seen, _ = _walk(client, limit=2)
    assert seen[:7] == futures and len(seen) == len(set(seen))


def test_liste_sans_curseur_inchangee(futures):
    client = _client()
    r = client.get("/api/conversations", params={"limit": 3})
    assert isinstance(r.json(), list) and [c["id"] for c in r.json()] == futures[:3]
    # limit=0 ou négatif : ramené à 1 (et à 200 au plus).
    assert len(client.get("/api/conversations", params={"limit": 0}).json()) == 1
    assert len(client.get("/api/conversations", params={"limit": -5}).json()) == 1


@pytest.mark.parametrize("cursor", ["abc", "12.5", ",x", "nan,x", "inf,x", "1.5,"])
def test_curseur_invalide(cursor):
    r = _client().get("/api/conversations", params={"before": cursor})
    assert r.status_code == 400
    assert "Curseur" in r.json()["detail"]


def test_pages_de_la_recherche(futures):
    seen, pages = _walk(_client(), q="zorglub", limit=3)
    assert seen == futures and pages == 3


def test_conversation_inconnue_404():
    client = _client()
    r = client.get("/api/conversations/inexistante-zorglub")
    assert r.status_code == 404 and r.json()["detail"] == "Conversation introuvable"
    assert client.delete("/api/conversations/inexistante-zorglub").status_code == 404
    cid = memory.create_conversation("À supprimer")
    assert client.get(f"/api/conversations/{cid}").status_code == 200
    assert client.delete(f"/api/conversations/{cid}").json() == {"ok": True}
    assert client.get(f"/api/conversations/{cid}").status_code == 404
    assert client.delete(f"/api/conversations/{cid}").status_code == 404


def test_message_d_une_conversation_supprimee_sans_trace(caplog):
    """Suppression pendant une réponse : le message final n'a plus de conversation. Une ligne expliquée, pas
    d'erreur de clé étrangère avec sa pile d'appels."""
    cid = memory.create_conversation("Supprimée en route")
    assert memory.add_message(cid, "user", "Bonjour") is True
    memory.delete_conversation(cid)
    with caplog.at_level(logging.DEBUG, logger="nova.memory"):
        assert memory.add_message(cid, "assistant", "*(Réponse arrêtée)*", "Nova") is False
    assert not any(r.exc_info for r in caplog.records)
    assert not any(r.levelno >= logging.WARNING for r in caplog.records)
    assert any("supprimée pendant la réponse" in r.getMessage() for r in caplog.records)
    assert memory.messages(cid) == [] and not memory.has_conversation(cid)


def test_message_d_une_conversation_existante_toujours_garde():
    cid = memory.create_conversation("Gardée")
    try:
        assert memory.add_message(cid, "user", "Salut") is True
        assert [m["content"] for m in memory.messages(cid)] == ["Salut"]
    finally:
        memory.delete_conversation(cid)
