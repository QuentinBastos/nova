"""Outils todo de l'agent (MCP nova-work, aussi servis au modèle local) : date de début de série (recur_anchor),
avec les mêmes bornes que l'API du Studio, pour que « le 31 de chaque mois » demandé en avril revienne au 31 ; une
ancre hors bornes est refusée ; un ancien rappel renvoyé d'une tâche répétée (copie lue avant que la tâche passe à
la fois suivante) est refusé au lieu de la ramener en arrière."""

import time
from datetime import datetime

import pytest

from backend import work
from mcp_servers import work_tools

pytestmark = pytest.mark.skipif(not hasattr(time, "tzset"), reason="time.tzset absent (Windows)")


@pytest.fixture
def outils(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Paris")
    time.tzset()
    monkeypatch.setattr(work_tools, "_changed", lambda *a, **k: None)
    with work._db() as con:
        con.execute("DELETE FROM todo")
    yield
    with work._db() as con:
        con.execute("DELETE FROM todo")
    monkeypatch.undo()
    time.tzset()


def _a(monkeypatch, *args: int) -> None:
    ts = datetime(*args).timestamp()
    monkeypatch.setattr(work.time, "time", lambda: ts)


def _cocher(monkeypatch, todo_id: int, *at: int) -> str:
    _a(monkeypatch, *at)
    return work_tools.todo_update(todo_id, done=True)["remind_at"]


def test_le_31_tient_apres_les_mois_courts(outils, monkeypatch):
    _a(monkeypatch, 2026, 4, 15, 12)
    t = work_tools.todo_add("Payer le loyer", remind_at="2026-04-30 09:00", recur="mois", recur_anchor="2026-03-31")
    assert (t["remind_at"], t["series_start"]) == ("2026-04-30T09:00", "2026-03-31T09:00")
    assert _cocher(monkeypatch, t["id"], 2026, 4, 30, 10) == "2026-05-31T09:00"
    assert _cocher(monkeypatch, t["id"], 2026, 5, 31, 10) == "2026-06-30T09:00"
    assert _cocher(monkeypatch, t["id"], 2026, 6, 30, 10) == "2026-07-31T09:00"


def test_sans_ancre_comme_avant(outils, monkeypatch):
    _a(monkeypatch, 2026, 4, 15, 12)
    t = work_tools.todo_add("Payer le loyer", remind_at="2026-04-30 09:00", recur="mois")
    assert t["series_start"] == ""
    assert _cocher(monkeypatch, t["id"], 2026, 4, 30, 10) == "2026-05-30T09:00"


@pytest.mark.parametrize(("anchor", "recur"), [
    ("2025-03-31", "mois"),        # plus d'un an avant le premier rappel
    ("2026-05-31", "mois"),        # après le premier rappel
    ("31 mars", "mois"),           # illisible
    ("2026-03-31", ""),            # pas une tâche répétée
])
def test_ancre_hors_bornes_refusee(outils, monkeypatch, anchor, recur):
    _a(monkeypatch, 2026, 4, 15, 12)
    with pytest.raises(ValueError, match=r"[Dd]ébut de (la )?série"):
        work_tools.todo_add("Payer le loyer", remind_at="2026-04-30 09:00", recur=recur, recur_anchor=anchor)
    assert work.todo_list(include_done=True) == []


def test_ancre_posee_apres_coup(outils, monkeypatch):
    _a(monkeypatch, 2026, 4, 15, 12)
    t = work_tools.todo_add("Payer le loyer", remind_at="2026-04-30 09:00", recur="mois")
    t = work_tools.todo_update(t["id"], recur_anchor="2026-03-31")
    assert (t["remind_at"], t["series_start"]) == ("2026-04-30T09:00", "2026-03-31T09:00")
    assert _cocher(monkeypatch, t["id"], 2026, 4, 30, 10) == "2026-05-31T09:00"
    with pytest.raises(ValueError, match=r"[Dd]ébut de (la )?série"):
        work_tools.todo_update(t["id"], recur_anchor="2024-01-31")
    simple = work_tools.todo_add("Appeler", remind_at="2026-04-30 09:00")
    with pytest.raises(ValueError, match=r"[Dd]ébut de (la )?série"):
        work_tools.todo_update(simple["id"], recur_anchor="2026-04-01")


def test_ancien_rappel_renvoye_refuse(outils, monkeypatch):
    _a(monkeypatch, 2026, 12, 1, 8)
    t = work_tools.todo_add("Médicament", remind_at="2026-12-01 09:00", recur="jour")
    for at in ((2026, 12, 1, 9, 0, 10), (2026, 12, 2, 9, 0, 10)):
        _a(monkeypatch, *at)
        for r in work.todo_pending_reminders():
            work.todo_mark_reminded(r["id"], r["remind_at"], r["remind_ts"])
    # La tâche en est au 2 ; un agent qui avait lu la liste le 1er renvoie l'ancien rappel avec un nouveau titre.
    _a(monkeypatch, 2026, 12, 2, 10)
    with pytest.raises(ValueError, match="déjà passé"):
        work_tools.todo_update(t["id"], title="Médicament du matin", remind_at="2026-12-01 09:00")
    cur = work.todo_list()[0]
    assert (cur["title"], cur["remind_at"], cur["reminded"]) == ("Médicament", "2026-12-02T09:00", 1)
    # Le rappel actuel renvoyé tel quel, ou un rappel à venir : accepté.
    assert work_tools.todo_update(t["id"], title="Médicament du matin", remind_at="2026-12-02 09:00")["reminded"] == 1
    assert work_tools.todo_update(t["id"], remind_at="2026-12-03 08:30")["remind_at"] == "2026-12-03T08:30"


def _deux_fois_sonnee(monkeypatch) -> dict:
    _a(monkeypatch, 2026, 12, 1, 8)
    t = work_tools.todo_add("Médicament", remind_at="2026-12-01 09:00", recur="jour")
    for at in ((2026, 12, 1, 9, 0, 10), (2026, 12, 2, 9, 0, 10)):
        _a(monkeypatch, *at)
        for r in work.todo_pending_reminders():
            work.todo_mark_reminded(r["id"], r["remind_at"], r["remind_ts"])
    _a(monkeypatch, 2026, 12, 2, 10)
    return t


def test_ancien_rappel_refuse_meme_avec_la_repetition(outils, monkeypatch):
    t = _deux_fois_sonnee(monkeypatch)
    with pytest.raises(ValueError, match="prochaine heure à venir"):
        work_tools.todo_update(t["id"], title="Médicament", remind_at="2026-12-01 09:00", recur="jour")
    assert work.todo_pending_reminders() == []


def test_coche_avec_le_rappel_recopie(outils, monkeypatch):
    t = _deux_fois_sonnee(monkeypatch)
    assert work_tools.todo_update(t["id"], done=True, remind_at="2026-12-01 09:00")["remind_at"] == "2026-12-03T09:00"


def test_ancre_et_coche_dans_le_meme_appel_refusees(outils, monkeypatch):
    _a(monkeypatch, 2026, 4, 15, 12)
    t = work_tools.todo_add("Payer le loyer", remind_at="2026-04-30 09:00", recur="mois")
    with pytest.raises(ValueError, match="appel à part"):
        work_tools.todo_update(t["id"], done=True, recur_anchor="2026-03-31")


def test_ancre_hors_de_la_serie_refusee(outils, monkeypatch):
    # Lundi 28 décembre, chaque semaine ; un mercredi n'est pas une fois de cette série.
    _a(monkeypatch, 2026, 12, 23, 12)
    with pytest.raises(ValueError, match=r"[Dd]ébut de (la )?série"):
        work_tools.todo_add("Réunion", remind_at="2026-12-28 09:00", recur="semaine", recur_anchor="2026-12-23")
