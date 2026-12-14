"""Recherche des conversations sans casse ni accents : on tape au téléphone « video » ou « ETE »."""

from backend.memory import MemoryStore


def _store(tmp_path):
    return MemoryStore(tmp_path / "m.sqlite3", tmp_path, "http://127.0.0.1:1", "x")


def test_titre_et_messages_sans_accents(tmp_path):
    m = _store(tmp_path)
    a = m.ensure_conversation(None, "Vidéos du créneau de midi")
    b = m.ensure_conversation(None, "Courses")
    m.add_message(b, "user", "Prévoir le goûter de l'ÉTÉ pour les enfants")
    c = m.ensure_conversation(None, "Autre chose")
    m.add_message(c, "user", "rien à voir")
    ids = lambda q: {r["id"] for r in m.list_conversations(query=q)}   # noqa: E731
    assert ids("video") == {a} and ids("VIDÉO") == {a}
    assert ids("ete") == {b} and ids("goûter") == {b} and ids("gouter") == {b}
    hit = next(r for r in m.list_conversations(query="ete") if r["id"] == b)
    assert "ÉTÉ" in hit["excerpt"]
    assert ids("100%") == set() and ids("a_b") == set()   # jokers de LIKE pris à la lettre

