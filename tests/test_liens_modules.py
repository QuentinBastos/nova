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
    page("Réunion lundi")                                 # même titre exact deux fois : refusé aussi
    with pytest.raises(ValueError, match="Plusieurs pages"):
        notes.find("Réunion lundi")
    assert notes.find(a["id"])["id"] == a["id"]           # l'identifiant reste sans ambiguïté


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


def test_ajout_incertain_jamais_double(page, monkeypatch):
    """Nova reçoit l'ajout mais répond trop tard : pas de seconde écriture hors de son verrou."""
    import urllib.error
    import urllib.request

    p = page("Devoirs", markdown="début")

    def slow(*_a, **_k):
        notes.append_markdown(p["id"], "Exercice 4")   # le backend l'a fait…
        raise urllib.error.URLError(TimeoutError("timed out"))   # … puis la réponse se perd

    monkeypatch.setattr(urllib.request, "urlopen", slow)
    with pytest.raises(ValueError, match="incertain"):
        work_tools._append_via_backend(p["id"], "Exercice 4")
    assert notes.detail(p["id"])["markdown"].count("Exercice 4") == 1

    def refused(*_a, **_k):
        raise urllib.error.URLError(ConnectionRefusedError(61, "refused"))

    monkeypatch.setattr(urllib.request, "urlopen", refused)
    work_tools._append_via_backend(p["id"], "Exercice 5")   # Nova coupé : écriture directe
    assert "Exercice 5" in notes.detail(p["id"])["markdown"]


def test_modification_tout_ou_rien(native, page):
    parent = page("Cours")
    child = page("Anglais", parent=parent["id"])
    r = native.patch(f"/api/notes/{parent['id']}", json={"title": "Renommé", "icon": "X", "parent": child["id"]})
    assert r.status_code == 400
    meta = notes.read(parent["id"])
    assert meta["title"] == "Cours" and meta.get("icon") != "X"
    rev = notes.detail(parent["id"]).get("rev") or 0
    r = native.patch(f"/api/notes/{parent['id']}",
                     json={"title": "Autre", "favorite": True, "markdown": "x", "base_rev": rev - 1})
    assert r.status_code == 409
    meta = notes.read(parent["id"])
    assert meta["title"] == "Cours" and not meta.get("favorite")
    r = native.patch(f"/api/notes/{parent['id']}", json={"title": "Autre", "markdown": "y", "base_rev": rev})
    assert r.status_code == 200 and r.json()["title"] == "Autre"
    assert notes.detail(parent["id"])["markdown"].strip() == "y"


def test_parent_absent_refuse_en_400(native, page):
    p = page("Seule")
    r = native.patch(f"/api/notes/{p['id']}", json={"parent": "20240101-1200-x-abcdef"})
    assert r.status_code == 400 and "parente" in r.json()["detail"]


def test_ticket_negatif_refuse_partout(cleanup_todos):
    with pytest.raises(ValueError):
        work.todo_add("t", ticket=-3)
    item = work.todo_add("t", ticket=0)
    cleanup_todos.append(item["id"])
    assert item["ticket"] is None
    with pytest.raises(ValueError):
        work.todo_update(item["id"], ticket=-1)


def test_copie_d_un_titre_long_garde_copie(page):
    p = page("x" * 130)
    c = notes.duplicate(p["id"])
    try:
        assert c["title"].endswith(" (copie)") and c["title"] != notes.read(p["id"])["title"]
        assert len(c["title"]) <= notes.TITLE_MAX
    finally:
        notes.delete(c["id"])
        notes.purge(c["id"])


def test_outils_de_fichiers_hors_de_la_boucle(page, monkeypatch):
    import asyncio
    import threading

    from mcp_servers import registry

    p = page("Fil")
    seen: list[bool] = []
    real = notes.find

    def spy(ref):
        seen.append(threading.current_thread() is threading.main_thread())
        return real(ref)

    monkeypatch.setattr(notes, "find", spy)
    out = asyncio.run(registry.call("note_read", {"page": p["id"]}))
    assert "Fil" in out and seen == [False]
