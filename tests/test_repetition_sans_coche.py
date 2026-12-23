"""Tâche répétée dont le rappel a sonné sans être cochée : elle sonne de nouveau à la fois suivante, sans devenir
deux lignes. Jours ouvrés (jours fériés sautés), changement d'heure, minuit, et coupure de la machine (Nova
éteinte deux jours : une seule notification pour les fois manquées, pas une rafale)."""

import time
from datetime import UTC, datetime

import pytest

from backend import work

pytestmark = pytest.mark.skipif(not hasattr(time, "tzset"), reason="time.tzset absent (Windows)")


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


def _local(*args: int) -> float:
    """Instant d'une heure murale de Paris (TZ posée par la fixture)."""
    return datetime(*args).timestamp()


def _a(ts: float, monkeypatch) -> None:
    monkeypatch.setattr(work.time, "time", lambda: ts)


def _sonne(monkeypatch, ts: float) -> list[str]:
    """Rappels dus à `ts`, donnés aussitôt (comme la boucle des rappels) : leurs heures murales."""
    _a(ts, monkeypatch)
    due = work.todo_pending_reminders()
    for t in due:
        assert work.todo_mark_reminded(t["id"], t["remind_at"], t["remind_ts"]) is True
    return [t["remind_at"] for t in due]


def _lignes() -> int:
    with work._db() as con:
        return con.execute("SELECT count(*) FROM todo").fetchone()[0]


def test_sonne_chaque_jour_sans_etre_cochee(paris, todo_vide, monkeypatch):
    _a(_local(2026, 12, 1, 8), monkeypatch)
    work.todo_add("Médicament", remind_at="2026-12-01T09:00", recur="jour", due="2026-12-01")
    assert _sonne(monkeypatch, _local(2026, 12, 1, 9, 0, 10)) == ["2026-12-01T09:00"]
    assert _sonne(monkeypatch, _local(2026, 12, 1, 20)) == []
    assert _sonne(monkeypatch, _local(2026, 12, 2, 8, 59)) == []
    assert _sonne(monkeypatch, _local(2026, 12, 2, 9, 0, 10)) == ["2026-12-02T09:00"]
    # Jamais deux fois la même fois.
    assert _sonne(monkeypatch, _local(2026, 12, 2, 9, 1)) == []
    assert _sonne(monkeypatch, _local(2026, 12, 2, 23, 59)) == []
    assert _lignes() == 1
    t = work.todo_list()[0]
    assert (t["remind_at"], t["due"], t["done"]) == ("2026-12-02T09:00", "2026-12-02", False)


def test_une_fois_sautee_ne_compte_pas_comme_faite(paris, todo_vide, monkeypatch):
    _a(_local(2026, 12, 1, 8), monkeypatch)
    work.todo_add("Médicament", remind_at="2026-12-01T09:00", recur="jour")
    _sonne(monkeypatch, _local(2026, 12, 1, 9, 0, 10))
    _sonne(monkeypatch, _local(2026, 12, 2, 9, 0, 10))
    assert work.week_review(now=_local(2026, 12, 2, 12))["done"] == 0


def test_coupure_de_deux_jours_une_seule_notification(paris, todo_vide, monkeypatch):
    _a(_local(2026, 12, 1, 8), monkeypatch)
    work.todo_add("Arroser", remind_at="2026-12-01T09:00", recur="jour")
    assert _sonne(monkeypatch, _local(2026, 12, 1, 9, 0, 10)) == ["2026-12-01T09:00"]
    # Nova éteinte du 1er au soir au 4 à 9 h 30 : la fois du jour, une seule.
    assert _sonne(monkeypatch, _local(2026, 12, 4, 9, 30)) == ["2026-12-04T09:00"]
    assert _sonne(monkeypatch, _local(2026, 12, 4, 9, 31)) == []
    assert _lignes() == 1


def test_coupure_avant_le_premier_rappel_pas_de_rafale(paris, todo_vide, monkeypatch):
    _a(_local(2026, 12, 1, 8), monkeypatch)
    work.todo_add("Arroser", remind_at="2026-12-01T09:00", recur="jour")
    # Machine éteinte avant 9 h le 1er, rallumée le 3 à 10 h : une notification, pour la fois du 3.
    assert _sonne(monkeypatch, _local(2026, 12, 3, 10)) == ["2026-12-03T09:00"]
    assert _sonne(monkeypatch, _local(2026, 12, 3, 10, 1)) == []


def test_jours_ouvres_sautent_le_ferie_et_le_week_end(paris, todo_vide, monkeypatch):
    # Jeudi 24 décembre 2026 ; vendredi 25 : Noël ; samedi, dimanche ; lundi 28.
    _a(_local(2026, 12, 24, 8), monkeypatch)
    work.todo_add("Point du matin", remind_at="2026-12-24T09:00", recur="ouvres")
    assert _sonne(monkeypatch, _local(2026, 12, 24, 9, 0, 10)) == ["2026-12-24T09:00"]
    for day in (25, 26, 27):
        assert _sonne(monkeypatch, _local(2026, 12, day, 9, 30)) == []
    assert _sonne(monkeypatch, _local(2026, 12, 28, 9, 0, 10)) == ["2026-12-28T09:00"]


def test_changement_d_heure_garde_l_heure_murale(paris, todo_vide, monkeypatch):
    # 25 octobre 2026 : passage à l'heure d'hiver. 9 h reste 9 h (8 h UTC au lieu de 7 h UTC).
    _a(_local(2026, 10, 24, 8), monkeypatch)
    work.todo_add("Médicament", remind_at="2026-10-24T09:00", recur="jour")
    assert _sonne(monkeypatch, _local(2026, 10, 24, 9, 0, 10)) == ["2026-10-24T09:00"]
    assert _sonne(monkeypatch, datetime(2026, 10, 25, 7, 30, tzinfo=UTC).timestamp()) == []
    assert _sonne(monkeypatch, datetime(2026, 10, 25, 8, 0, 10, tzinfo=UTC).timestamp()) == ["2026-10-25T09:00"]


def test_minuit_et_semaine(paris, todo_vide, monkeypatch):
    _a(_local(2026, 12, 1, 23), monkeypatch)
    work.todo_add("Sauvegarde", remind_at="2026-12-01T23:59", recur="semaine")
    assert _sonne(monkeypatch, _local(2026, 12, 1, 23, 59, 10)) == ["2026-12-01T23:59"]
    assert _sonne(monkeypatch, _local(2026, 12, 2, 0, 1)) == []
    assert _sonne(monkeypatch, _local(2026, 12, 8, 23, 58)) == []
    assert _sonne(monkeypatch, _local(2026, 12, 8, 23, 59, 10)) == ["2026-12-08T23:59"]


def test_cochee_reste_comme_avant(paris, todo_vide, monkeypatch):
    _a(_local(2026, 12, 1, 8), monkeypatch)
    t = work.todo_add("Médicament", remind_at="2026-12-01T09:00", recur="jour")
    _sonne(monkeypatch, _local(2026, 12, 1, 9, 0, 10))
    _a(_local(2026, 12, 1, 10), monkeypatch)
    work.todo_update(t["id"], done=True)
    assert _sonne(monkeypatch, _local(2026, 12, 1, 20)) == []
    assert _sonne(monkeypatch, _local(2026, 12, 2, 9, 0, 10)) == ["2026-12-02T09:00"]
    assert work.week_review(now=_local(2026, 12, 2, 12))["done"] == 1


def test_rappel_reporte_au_dela_de_la_fois_suivante(paris, todo_vide, monkeypatch):
    _a(_local(2026, 12, 1, 8), monkeypatch)
    t = work.todo_add("Appeler", remind_at="2026-12-01T09:00", recur="jour")
    _sonne(monkeypatch, _local(2026, 12, 1, 9, 0, 10))
    # Reporté au lendemain 10 h depuis la notification (seule cette fois bouge, pas la série) : la fois de 9 h ne
    # sonne pas en plus, le report sonne à 10 h, puis la série reprend à 9 h.
    work.todo_update(t["id"], remind_at="2026-12-02T10:00", keep_anchor=True)
    assert _sonne(monkeypatch, _local(2026, 12, 2, 9, 5)) == []
    assert _sonne(monkeypatch, _local(2026, 12, 2, 10, 0, 10)) == ["2026-12-02T10:00"]
    assert _sonne(monkeypatch, _local(2026, 12, 3, 9, 0, 10)) == ["2026-12-03T09:00"]


def test_annuler_apres_la_fois_suivante_ne_resonne_pas(paris, todo_vide, monkeypatch):
    _a(_local(2026, 12, 1, 8), monkeypatch)
    t = work.todo_add("Médicament", remind_at="2026-12-01T09:00", recur="jour")
    _sonne(monkeypatch, _local(2026, 12, 1, 9, 0, 10))
    # Cochée juste avant 9 h le 2 : elle passe au 2, qui sonne ; « Annuler » arrive après.
    _a(_local(2026, 12, 2, 8, 59, 50), monkeypatch)
    work.todo_update(t["id"], done=True)
    assert _sonne(monkeypatch, _local(2026, 12, 2, 9, 0, 5)) == ["2026-12-02T09:00"]
    _a(_local(2026, 12, 2, 9, 0, 15), monkeypatch)
    work.todo_update(t["id"], done=False)
    assert _sonne(monkeypatch, _local(2026, 12, 2, 9, 0, 35)) == []
    assert _sonne(monkeypatch, _local(2026, 12, 2, 18)) == []


def test_vieille_ligne_sans_debut_de_serie_garde_le_31(paris, todo_vide, monkeypatch):
    _a(_local(2026, 1, 30), monkeypatch)
    t = work.todo_add("Loyer", remind_at="2026-01-31T09:00", recur="mois")
    with work._db() as con:   # ligne d'avant la colonne recur_anchor
        con.execute("UPDATE todo SET recur_anchor = '' WHERE id = ?", (t["id"],))
    assert _sonne(monkeypatch, _local(2026, 1, 31, 9, 0, 10)) == ["2026-01-31T09:00"]
    assert _sonne(monkeypatch, _local(2026, 2, 28, 9, 0, 10)) == ["2026-02-28T09:00"]
    assert _sonne(monkeypatch, _local(2026, 3, 28, 9, 0, 10)) == []
    assert _sonne(monkeypatch, _local(2026, 3, 31, 9, 0, 10)) == ["2026-03-31T09:00"]


# ---------------------------------------------------------------- « en retard » d'une tâche répétée
@pytest.mark.parametrize(("now", "recur", "remind", "due", "attendu"), [
    ((2026, 12, 23, 14, 0), "jour", "2026-12-23T09:00", "", "aujourdhui"),             # a sonné ce matin : encore du jour
    ((2026, 12, 23, 14, 0), "jour", "2026-12-23T09:00", "2026-12-23", "aujourdhui"),
    ((2026, 12, 24, 8, 0), "jour", "2026-12-23T09:00", "", "retard"),                  # le lendemain, avant la suivante
    ((2026, 12, 23, 14, 0), "semaine", "2026-12-21T09:00", "", "retard"),              # lundi oubliée, on est mercredi
    ((2026, 12, 23, 14, 0), "", "2026-12-23T09:00", "", "retard"),                     # une seule fois : comme avant
    ((2026, 12, 23, 8, 0), "jour", "2026-12-23T09:00", "", "aujourdhui"),
])
def test_retard_d_une_tache_repetee_a_partir_du_lendemain(paris, tmp_path, now, recur, remind, due, attendu):
    """Même réponse dans le backend (todo_bucket) et dans le Studio (rules.ts)."""
    import json
    import shutil
    import subprocess
    from pathlib import Path

    t = {"done": False, "due": due, "remind_at": remind, "recur": recur,
         "remind_ts": datetime.fromisoformat(remind).timestamp()}
    assert work.todo_bucket(t, datetime(*now)) == attendu
    if not (node := shutil.which("node")):
        pytest.skip("node absent")
    src = Path(__file__).resolve().parent.parent / "livekit_app" / "components" / "studio" / "work" / "rules.ts"
    (tmp_path / "rules.ts").write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    wall = datetime(*now).strftime("%Y-%m-%dT%H:%M")
    (tmp_path / "t.mjs").write_text(
        'import { todoBucketAt } from "./rules.ts";\n'
        f"console.log(todoBucketAt({json.dumps(t)}, {json.dumps(wall)}, {_local(*now)}));", encoding="utf-8")
    out = subprocess.run([node, "--experimental-strip-types", "--no-warnings", str(tmp_path / "t.mjs")],
                         capture_output=True, text=True, timeout=30)
    assert out.stdout.strip() == attendu, out.stderr
