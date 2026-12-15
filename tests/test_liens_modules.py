"""Liens entre les modules : une tâche liée à une page de notes et à la conversation du chat d'où elle vient, et les
outils de l'IA qui créent ces liens (todo_add page=…, note_search, note_read, note_create, note_append)."""

import pytest
from fastapi.testclient import TestClient

from backend import notes, work
from backend.events import current_conversation
from mcp_servers import work_tools


def _fn(tool):
    return getattr(tool, "fn", tool)


@pytest.fixture
def native():
    from backend.main import app

    return TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")


@pytest.fixture
def page():
    made: list[str] = []

    def make(title="Page", **kw):
        meta = notes.create(title, source="texte", **kw)
        made.append(meta["id"])
        return meta

    yield make
    for nid in reversed(made):
        for fn in (notes.delete, notes.purge):
            try:
                fn(nid)
            except (notes.NoteNotFound, ValueError):
                pass


@pytest.fixture
def cleanup_todos():
    ids: list[int] = []
    yield ids
    for i in ids:
        try:
            work.todo_delete(i)
        except work.TodoNotFound:
            pass


def test_tache_liee_a_une_page_et_une_conversation(page, cleanup_todos):
    p = page("Anglais")
    t = work.todo_add("Rendre la rédaction", note=p["id"], conversation="abc123")
    cleanup_todos.append(t["id"])
    assert t["note"] == p["id"] and t["conversation"] == "abc123"
    assert [x["id"] for x in work.todo_list(note=p["id"])] == [t["id"]]
    assert [x["id"] for x in work.todo_list(conversation="abc123")] == [t["id"]]
    assert work.todo_update(t["id"], note="")["note"] is None          # délier
    with pytest.raises(ValueError):
        work.todo_add("x", note="../../etc")
    with pytest.raises(ValueError):
        work.todo_update(t["id"], conversation="a b")


def test_api_titres_des_liens(native, page, cleanup_todos):
    from backend.main import memory

    p = page("Cours d'anglais", icon="🇬🇧")
    cid = memory.ensure_conversation(None, "Prépare mes devoirs d'anglais")
    r = native.post("/api/todos", json={"title": "Exercice 3", "note": p["id"], "conversation": cid})
    assert r.status_code == 200
    t = r.json()
    cleanup_todos.append(t["id"])
    assert t["note_title"] == "Cours d'anglais" and t["note_icon"] == "🇬🇧"
    assert t["conversation_title"]
    rows = native.get(f"/api/todos?include_done=true&note={p['id']}").json()
    assert [x["id"] for x in rows] == [t["id"]]
    assert native.post("/api/todos", json={"title": "x", "note": "pas-une-page"}).status_code == 400
    # Page à la corbeille : la pastille disparaît (pas de titre), le lien reste pour une restauration.
    notes.delete(p["id"])
    row = next(x for x in native.get("/api/todos").json() if x["id"] == t["id"])
    assert row["note"] == p["id"] and row["note_title"] is None
    notes.restore(p["id"])
    memory.delete_conversation(cid)


def test_ia_lie_la_tache_a_la_page_et_a_la_conversation(page, cleanup_todos, monkeypatch):
    monkeypatch.setattr(work_tools, "_changed", lambda *a, **k: None)
    p = page("Anglais")
    token = current_conversation.set("conv42")
    try:
        t = _fn(work_tools.todo_add)(title="Apprendre le vocabulaire", page="anglais", remind_at="")
    finally:
        current_conversation.reset(token)
    cleanup_todos.append(t["id"])
    assert t["note"] == p["id"] and t["conversation"] == "conv42"
    with pytest.raises(ValueError, match="introuvable"):
        _fn(work_tools.todo_add)(title="x", page="Page qui n'existe pas")
    rows = _fn(work_tools.todo_list)(page=p["id"])
    assert [x["id"] for x in rows] == [t["id"]]


def test_conversation_du_claude_lance_par_nova(page, cleanup_todos, monkeypatch):
    monkeypatch.setattr(work_tools, "_changed", lambda *a, **k: None)
    monkeypatch.setenv("NOVA_CONVERSATION_ID", "conv-claude")
    t = _fn(work_tools.todo_add)(title="Relancer Paul")
    cleanup_todos.append(t["id"])
    assert t["conversation"] == "conv-claude" and t["note"] is None


def test_outils_notes_de_l_ia(page, cleanup_todos, monkeypatch):
    monkeypatch.setattr(work_tools, "_changed", lambda *a, **k: None)
    parent = page("Cours")
    made = _fn(work_tools.note_create)(title="Anglais", markdown="## Vocabulaire\n- apple", parent="Cours")
    try:
        assert made["parent"] == parent["id"]
        _fn(work_tools.note_append)(page="Anglais", markdown="- pear")
        assert notes.detail(made["id"])["markdown"] == "## Vocabulaire\n- apple\n\n- pear\n"
        t = work.todo_add("Réviser", note=made["id"])
        cleanup_todos.append(t["id"])
        read = _fn(work_tools.note_read)(page="anglais")
        assert read["id"] == made["id"] and read["todos"][0]["title"] == "Réviser"
        assert "donnée" in read["note"]
        assert any(s["id"] == made["id"] for s in _fn(work_tools.note_read)(page="Cours")["subpages"])
        hits = _fn(work_tools.note_search)(query="pear")
        assert hits[0]["id"] == made["id"] and hits[0]["title"] == "Anglais"
        with pytest.raises(ValueError):
            _fn(work_tools.note_append)(page="Inconnue", markdown="x")
    finally:
        for fn in (notes.delete, notes.purge):
            try:
                fn(made["id"])
            except (notes.NoteNotFound, ValueError):
                pass


def test_actions_proposees_une_fois(native, page):
    p = page("Réunion")
    r = native.patch(f"/api/notes/{p['id']}", json={"actions_seen": True})
    assert r.status_code == 200 and r.json()["actions_seen"] is True


def test_outils_notes_montres_au_modele_local():
    from backend.config import settings

    for name in ("note_search", "note_read", "note_create", "note_append"):
        assert name in settings.agent.local_tools


def test_titre_partiel_ambigu_refuse(page):
    a = page("Réunion lundi")
    page("Réunion mardi")
    with pytest.raises(ValueError, match="Plusieurs pages"):
        notes.find("réunion")
    assert notes.find("lundi")["id"] == a["id"]           # partiel mais unique : accepté
    assert notes.find("Réunion lundi")["id"] == a["id"]   # titre exact


def test_conversation_au_nom_inattendu_sans_lien(cleanup_todos, monkeypatch):
    """Conversation vocale au nom de salon libre : la tâche est créée, simplement sans lien."""
    monkeypatch.setattr(work_tools, "_changed", lambda *a, **k: None)
    monkeypatch.setenv("NOVA_CONVERSATION_ID", "livekit-salon du soir.1")
    t = _fn(work_tools.todo_add)(title="Rappeler Léa")
    cleanup_todos.append(t["id"])
    assert t["conversation"] is None


def test_ajout_a_une_page_par_le_backend(native, page):
    p = page("Journal", markdown="Lundi")
    r = native.post(f"/api/notes/{p['id']}/append", json={"markdown": "Mardi"})
    assert r.status_code == 200
    assert notes.detail(p["id"])["markdown"] == "Lundi\n\nMardi\n"
    assert native.post("/api/notes/20990101-0000-x-000000/append", json={"markdown": "x"}).status_code == 404
