"""Base neuve ouverte deux fois en même temps (premier démarrage : backend et serveur MCP nova-work, ou deux
requêtes) : la seconde ouverture qui ajoute une colonne déjà ajoutée par la première n'échoue pas."""

import sqlite3

from backend import work


def test_colonne_deja_ajoutee_par_l_autre_ouverture(tmp_path, monkeypatch):
    monkeypatch.setattr(type(work.settings), "data_path", property(lambda self: tmp_path), raising=False)
    con = sqlite3.connect(tmp_path / "tasks.db")
    con.execute("CREATE TABLE todo (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, notes TEXT NOT NULL"
                " DEFAULT '', project TEXT NOT NULL DEFAULT 'perso', priority TEXT NOT NULL DEFAULT 'normale',"
                " due TEXT NOT NULL DEFAULT '', done_at REAL, created_at REAL NOT NULL, updated_at REAL NOT NULL)")
    con.commit()
    # L'autre ouverture a lu la liste des colonnes avant l'ajout, puis ajoute remind_at juste avant celle-ci.
    real = work.sqlite3.connect

    class Course:
        def __init__(self, c):
            self.c = c
            self.first = True

        def execute(self, sql, *a):
            if sql.startswith("PRAGMA table_info(todo)") and self.first:
                self.first = False
                rows = list(self.c.execute(sql, *a))
                con.execute("ALTER TABLE todo ADD COLUMN remind_at TEXT NOT NULL DEFAULT ''")
                con.commit()
                return rows
            return self.c.execute(sql, *a)

        def __getattr__(self, k):
            return getattr(self.c, k)

        def __setattr__(self, k, v):
            if k in ("c", "first"):
                object.__setattr__(self, k, v)
            else:
                setattr(self.c, k, v)

    monkeypatch.setattr(work.sqlite3, "connect", lambda *a, **k: Course(real(*a, **k)))
    db = work._db()
    cols = {r[1] for r in db.execute("PRAGMA table_info(todo)")}
    assert {"remind_at", "remind_ts", "recur_anchor"} <= cols


def test_autre_erreur_de_colonne_remonte(tmp_path):
    con = sqlite3.connect(tmp_path / "x.db")
    con.execute("CREATE TABLE t (id INTEGER)")
    try:
        work._add_column(con, "absente", "a", "TEXT")
    except sqlite3.OperationalError as exc:
        assert "no such table" in str(exc)
    else:
        raise AssertionError("erreur avalée")
    work._add_column(con, "t", "a", "TEXT")
    work._add_column(con, "t", "a", "TEXT")


def test_memoire_colonne_deja_ajoutee(tmp_path):
    from backend.memory import MemoryStore

    store = MemoryStore(tmp_path / "m.sqlite3", tmp_path / "mem", "http://127.0.0.1:9", "x")
    store._add_column("messages", "agent TEXT")              # déjà là : l'autre processus l'a ajoutée
    try:
        store._add_column("absente", "x TEXT")
    except sqlite3.OperationalError as exc:
        assert "no such table" in str(exc)
    else:
        raise AssertionError("erreur avalée")
