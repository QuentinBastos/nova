"""Rappels de la todo au changement d'heure (Europe/Paris) : l'instant du rappel (remind_ts) est gardé à côté de
l'heure murale (remind_at). Heure répétée d'automne, heure sautée de printemps, report d'une heure à cheval sur
le changement, rappels dus et rangement (retard, aujourd'hui), même règle dans le Studio (rules.ts, when.ts).

Le fuseau de la machine est simulé avec TZ et time.tzset (POSIX) ; l'heure courante est passée aux fonctions ou
remplacée le temps d'un appel."""

import json
import os
import shutil
import sqlite3
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from backend import main, work
from backend.config import settings

pytestmark = pytest.mark.skipif(not hasattr(time, "tzset"), reason="time.tzset absent (Windows)")

WORK_UI = Path(__file__).resolve().parent.parent / "livekit_app" / "components" / "studio" / "work"
NODE = shutil.which("node")


def _utc(*args: int) -> float:
    return datetime(*args, tzinfo=UTC).timestamp()


# Automne 2026 : le 25 octobre à 03:00 (heure d'été, 01:00 UTC), on revient à 02:00. 02:00 à 02:59 existent deux fois.
PREMIER_0215 = _utc(2026, 10, 25, 0, 15)   # 02:15 heure d'été (+02:00)
PREMIER_0245 = _utc(2026, 10, 25, 0, 45)   # 02:45 heure d'été
SECOND_0215 = _utc(2026, 10, 25, 1, 15)    # 02:15 heure d'hiver (+01:00)
# Printemps 2026 : le 29 mars à 02:00 (01:00 UTC), on passe à 03:00. 02:00 à 02:59 n'existent pas.


@pytest.fixture
def paris(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Paris")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.fixture
def todo_vide():
    with work._db() as con:
        con.execute("DELETE FROM todo")
    yield
    with work._db() as con:
        con.execute("DELETE FROM todo")


def _a(ts: float, monkeypatch) -> None:
    """Heure courante simulée pour work (time.time)."""
    monkeypatch.setattr(work.time, "time", lambda: ts)


# ---------------------------------------------------------------- heure répétée d'automne
def test_heure_repetee_premier_instant_encore_a_venir(paris):
    # Posé au premier 02:45 : le premier 02:15 est passé, c'est le second (30 min plus tard en temps réel).
    assert work._remind_pair("2026-10-25T02:15", now=PREMIER_0245) == ("2026-10-25T02:15", SECOND_0215)
    # Posé la veille au soir : le premier des deux passages.
    assert work._remind_pair("2026-10-25 02:15", now=_utc(2026, 10, 24, 20, 0)) == ("2026-10-25T02:15",
                                                                                     PREMIER_0215)
    # Les deux passés : le plus tardif (le rappel part tout de suite de toute façon).
    assert work._remind_pair("2026-10-25T02:15", now=_utc(2026, 10, 25, 5, 0))[1] == SECOND_0215
    # Instant donné par le client (offset ou remind_ts) : pris tel quel, affiché à l'heure murale.
    assert work._remind_pair("2026-10-25T02:15+02:00") == ("2026-10-25T02:15", PREMIER_0215)
    assert work._remind_pair("2026-10-25T02:15+01:00") == ("2026-10-25T02:15", SECOND_0215)
    assert work._remind_pair("", SECOND_0215 + 17) == ("2026-10-25T02:15", SECOND_0215)


def test_dans_30_min_au_premier_0245_ne_part_pas_trop_tot(paris, todo_vide, monkeypatch):
    """Le cas d'origine : « dans 30 min » au premier 02:45 donne 02:15, qui partait aussitôt (et en retard)."""
    _a(PREMIER_0245, monkeypatch)
    c = TestClient(main.app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420",
                   headers={"X-Nova": "1"})
    # Studio : heure murale pour l'affichage, instant exact (whenInstant) pour le déclenchement.
    t = c.post("/api/todos", json={"title": "Relancer", "remind_at": "2026-10-25T02:15",
                                   "remind_ts": PREMIER_0245 + 1800}).json()
    assert (t["remind_at"], t["remind_ts"]) == ("2026-10-25T02:15", SECOND_0215)
    # Client qui n'envoie que l'heure murale (MCP, ancienne appli) : même instant, par la règle du premier à venir.
    u = work.todo_add("Sans instant", remind_at="2026-10-25 02:15")
    assert u["remind_ts"] == SECOND_0215

    assert work.todo_pending_reminders() == []
    now = datetime.fromtimestamp(PREMIER_0245, UTC)
    assert work.todo_bucket(t, now) == "aujourdhui"
    assert work.todo_bucket(t, datetime(2026, 10, 25, 2, 45)) == "aujourdhui"  # heure murale, premier passage
    assert work.todos_urgent(now) and all(work.todo_bucket(x, now) != "retard" for x in work.todos_urgent(now))

    _a(SECOND_0215 - 60, monkeypatch)
    assert work.todo_pending_reminders() == []
    _a(SECOND_0215, monkeypatch)
    assert {r["id"] for r in work.todo_pending_reminders()} == {t["id"], u["id"]}
    assert work.todo_bucket(t, datetime.fromtimestamp(SECOND_0215 + 300, UTC)) == "retard"


# ---------------------------------------------------------------- heure sautée de printemps
def test_heure_sautee_decalee_en_avant(paris, todo_vide):
    assert work._remind_pair("2026-03-29T02:30") == ("2026-03-29T03:30", _utc(2026, 3, 29, 1, 30))
    assert work._remind_pair("2026-03-29T01:59") == ("2026-03-29T01:59", _utc(2026, 3, 29, 0, 59))
    assert work._remind_pair("2026-03-29T03:00") == ("2026-03-29T03:00", _utc(2026, 3, 29, 1, 0))
    t = work.todo_add("Printemps", remind_at="2026-03-29 02:00")
    assert (t["remind_at"], t["remind_ts"]) == ("2026-03-29T03:00", _utc(2026, 3, 29, 1, 0))


# ---------------------------------------------------------------- report d'une heure à cheval
def test_report_une_heure_a_cheval_sur_le_changement(paris, todo_vide, monkeypatch):
    _a(PREMIER_0215 - 600, monkeypatch)
    t = work.todo_add("Report", remind_at="2026-10-25T02:15")
    assert t["remind_ts"] == PREMIER_0215
    _a(PREMIER_0215 + 5, monkeypatch)
    due = work.todo_pending_reminders()
    assert [r["id"] for r in due] == [t["id"]]

    # « Reporter 1 h » de la notification : une heure réelle, même si l'heure murale revient la même.
    class Fige(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromtimestamp(PREMIER_0215 + 5, tz)

    monkeypatch.setattr(main, "datetime", Fige)
    c = TestClient(main.app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420",
                   headers={"X-Nova": "1"})
    r = c.post(f"/api/todos/{t['id']}/reminder", json={"action": "snooze"}).json()
    assert (r["remind_at"], r["remind_ts"], r["reminded"]) == ("2026-10-25T02:15", SECOND_0215, 0)

    # L'envoi du premier rappel se termine après le report : pas marqué (même heure murale, autre instant).
    assert work.todo_mark_reminded(t["id"], due[0]["remind_at"], due[0]["remind_ts"]) is False
    _a(PREMIER_0245, monkeypatch)
    assert work.todo_pending_reminders() == []
    _a(SECOND_0215, monkeypatch)
    again = work.todo_pending_reminders()
    assert [r["id"] for r in again] == [t["id"]]
    assert work.todo_mark_reminded(t["id"], again[0]["remind_at"], again[0]["remind_ts"]) is True
    assert work.todo_pending_reminders() == []


def test_modifier_l_heure_recalcule_l_instant(paris, todo_vide, monkeypatch):
    _a(PREMIER_0245, monkeypatch)
    t = work.todo_add("Modif", remind_at="2026-10-25T02:15", remind_ts=PREMIER_0215)
    assert t["remind_ts"] == PREMIER_0215
    t = work.todo_update(t["id"], remind_at="2026-10-25T02:20")
    assert t["remind_ts"] == _utc(2026, 10, 25, 1, 20)
    t = work.todo_update(t["id"], remind_at="")
    assert (t["remind_at"], t["remind_ts"]) == ("", None)
    with pytest.raises(ValueError):
        work.todo_update(t["id"], remind_ts="pas un nombre")


# ---------------------------------------------------------------- migration
def test_migration_calcule_l_instant_des_anciens_rappels(paris, todo_vide):
    now = time.time()
    with sqlite3.connect(settings.data_path / "tasks.db") as con:
        con.execute("INSERT INTO todo (title, remind_at, created_at, updated_at) VALUES (?,?,?,?)",
                    ("Ancien", "2026-12-20T09:00", now, now))
        con.execute("INSERT INTO todo (title, remind_at, created_at, updated_at) VALUES (?,?,?,?)",
                    ("Illisible", "pas une date", now, now))
    rows = {t["title"]: t for t in work.todo_list()}
    assert rows["Ancien"]["remind_ts"] == _utc(2026, 12, 20, 8, 0)
    assert rows["Illisible"]["remind_ts"] == -1      # marqué illisible : ni relu à chaque connexion, ni envoyé


def test_migration_d_une_base_sans_la_colonne(paris, tmp_path, monkeypatch):
    old = tmp_path / "tasks.db"
    with sqlite3.connect(old) as con:
        con.execute("""CREATE TABLE todo (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '', project TEXT NOT NULL DEFAULT 'perso',
            priority TEXT NOT NULL DEFAULT 'normale', due TEXT NOT NULL DEFAULT '', done_at REAL,
            created_at REAL NOT NULL, updated_at REAL NOT NULL, remind_at TEXT NOT NULL DEFAULT '',
            reminded INTEGER NOT NULL DEFAULT 0)""")
        con.execute("INSERT INTO todo (title, remind_at, created_at, updated_at) VALUES ('Vieux', "
                    "'2026-07-01T18:30', 0, 0)")
    monkeypatch.setattr(type(settings), "data_path", property(lambda self: tmp_path))
    assert work.todo_list(include_done=True)[0]["remind_ts"] == _utc(2026, 7, 1, 16, 30)


# ---------------------------------------------------------------- Studio : même règle
@pytest.mark.skipif(not NODE, reason="Node requis")
def test_studio_instant_exact_et_rangement(paris, tmp_path):
    for name in ("when.ts", "rules.ts"):
        shutil.copy(WORK_UI / name, tmp_path / name)
    (tmp_path / "essai.mts").write_text(f"""
import {{ parseWhen, whenInstant }} from './when.ts';
import {{ todoBucketAt }} from './rules.ts';
const now = new Date({PREMIER_0245 * 1000});
const w = parseWhen('Relancer dans 30 min', now);
const t = {{ due: '', remind_at: '2026-10-25T02:15', remind_ts: {SECOND_0215}, done: false }};
console.log(JSON.stringify({{
  remindAt: w?.remindAt, ts: whenInstant(w, now.getTime()),
  demain: whenInstant(parseWhen('Relancer demain 9h', now)),
  premier: todoBucketAt(t, '2026-10-25T02:45', {PREMIER_0245}),
  second: todoBucketAt(t, '2026-10-25T02:20', {SECOND_0215 + 300}),
  sansInstant: todoBucketAt({{ due: '', remind_at: '2026-10-25T02:15', done: false }}, '2026-10-25T02:45'),
}}));
""", encoding="utf-8")
    env = {**os.environ, "TZ": "Europe/Paris"}
    p = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60, env=env)
    if p.returncode and "strip-types" in p.stderr:
        pytest.skip("Node trop ancien pour --experimental-strip-types")
    assert p.returncode == 0, p.stderr
    out = json.loads(p.stdout.strip().splitlines()[-1])
    assert out == {"remindAt": "2026-10-25T02:15", "ts": SECOND_0215, "demain": None,
                   "premier": "aujourdhui", "second": "retard", "sansInstant": "retard"}
    # Le backend range pareil, aux mêmes instants.
    t = {"due": "", "remind_at": "2026-10-25T02:15", "remind_ts": SECOND_0215, "done": False}
    assert work.todo_bucket(t, datetime.fromtimestamp(PREMIER_0245, UTC)) == out["premier"]
    assert work.todo_bucket(t, datetime.fromtimestamp(SECOND_0215 + 300, UTC)) == out["second"]
    sans = {"due": "", "remind_at": "2026-10-25T02:15", "done": False}
    assert work.todo_bucket(sans, datetime(2026, 10, 25, 2, 45)) == "aujourdhui"  # instant relu : pas en retard


def test_heure_changee_sans_instant_recalculee(todo_vide):
    """Un ancien processus (nova-work d'avant la mise à jour) change remind_at sans remind_ts : l'instant suit."""
    t = work.todo_add("x", remind_at="2001-01-01 09:00")
    with work._db() as con:
        con.execute("UPDATE todo SET remind_at = '2099-01-01T09:00', reminded = 0 WHERE id = ?", (t["id"],))
        con.commit()
    assert work.todo_pending_reminders() == []          # pas l'ancien instant de 2001
    with work._db() as con:
        ts = con.execute("SELECT remind_ts FROM todo WHERE id = ?", (t["id"],)).fetchone()[0]
    assert ts > time.time()


def test_rappel_illisible_marque_une_fois(todo_vide):
    with work._db() as con:
        con.execute("INSERT INTO todo (title, remind_at, created_at, updated_at) VALUES ('x', 'n''importe', 0, 0)")
        con.commit()
    with work._db() as con:
        row = con.execute("SELECT remind_ts, reminded FROM todo").fetchone()
    assert tuple(row) == (-1, 1)
    assert work.todo_pending_reminders() == []


@pytest.mark.skipif(not NODE, reason="Node requis")
def test_ordre_des_taches_a_l_heure_repetee(tmp_path):
    """Studio : à l'heure répétée d'automne, 02:45 du premier passage passe avant 02:15 du second ; ailleurs,
    l'ordre reste celui de l'heure murale, sans date à la fin."""
    first = int(datetime(2026, 10, 25, 0, 45, tzinfo=UTC).timestamp())    # 02:45 heure d'été
    second = int(datetime(2026, 10, 25, 1, 15, tzinfo=UTC).timestamp())   # 02:15 heure d'hiver
    shutil.copy(WORK_UI / "rules.ts", tmp_path / "rules.ts")
    (tmp_path / "essai.mts").write_text(f"""
import {{ compareTodoWhen }} from './rules.ts';
const rows = [
  {{ id: 'sans', due: '', remind_at: '' }},
  {{ id: 'second', due: '', remind_at: '2026-10-25T02:15', remind_ts: {second} }},
  {{ id: 'apres', due: '2026-10-25', remind_at: '2026-10-25T09:00', remind_ts: -1 }},
  {{ id: 'premier', due: '', remind_at: '2026-10-25T02:45', remind_ts: {first} }},
  {{ id: 'veille', due: '2026-10-24', remind_at: '' }},
  {{ id: 'mural', due: '', remind_at: '2026-10-25T02:30' }},
];
console.log(JSON.stringify(rows.sort(compareTodoWhen).map((r) => r.id)));
""", encoding="utf-8")
    p = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    if p.returncode and "strip-types" in p.stderr:
        pytest.skip("Node trop ancien pour --experimental-strip-types")
    assert p.returncode == 0, p.stderr
    order = json.loads(p.stdout.strip().splitlines()[-1])
    assert order.index("premier") < order.index("second")
    assert order[0] == "veille" and order[-2:] == ["apres", "sans"]
