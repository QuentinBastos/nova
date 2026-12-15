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



def test_titre_coupe_entre_deux_mots():
    from backend.memory import conversation_title

    assert conversation_title("  Bonjour\n  toi ") == "Bonjour toi"
    assert conversation_title("") == "Conversation"
    long = "Cherche mes fiches de paie sur la machine et résume les dernières, puis range-les dans un dossier"
    t = conversation_title(long)
    assert t.endswith("…") and len(t) <= 81 and long.startswith(t[:-1]) and not t[:-1].endswith(" ")
    assert t[:-1].split()[-1] in long.split()   # dernier mot entier
    assert conversation_title("x" * 200) == "x" * 80 + "…"
