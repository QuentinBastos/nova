"""Cinquième tour (agents de relecture et test au navigateur sur une copie jetable) : tâches répétées et
notifications, tickets (réponses partielles de GitHub, relecture ratée, étapes), sauvegardes, appareils, commandes
arrêtées, phrases de date du Studio."""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from backend import devices, maintenance, work
from mcp_servers import macos_tools

ROOT = Path(__file__).resolve().parents[1]
WORK_UI = ROOT / "livekit_app" / "components" / "studio" / "work"
NODE = shutil.which("node")


def _client() -> TestClient:
    from backend.main import app

    return TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420", headers={"X-Nova": "1"})


# ---------------------------------------------------------------- tâches répétées
def test_notification_d_une_fois_deja_cochee_sans_effet():
    c = _client()
    t = work.todo_add(title="Quotidien", remind_at="2099-01-05T09:00", recur="jour")
    try:
        with work._db() as db:
            db.execute("UPDATE todo SET reminded = 1 WHERE id = ?", (t["id"],))
        done = c.patch(f"/api/todos/{t['id']}", json={"done": True}).json()   # coché dans le Studio
        assert done["remind_at"] == "2099-01-06T09:00"
        with work._db() as db:   # au-delà de la fenêtre de 10 minutes
            db.execute("UPDATE todo SET recur_done_at = recur_done_at - 3600 WHERE id = ?", (t["id"],))
        # « Fait » puis « Reporter » de la notification d'hier, toujours affichée : rien ne bouge.
        for action in ("done", "snooze"):
            r = c.post(f"/api/todos/{t['id']}/reminder", json={"action": action}).json()
            assert r["remind_at"] == "2099-01-06T09:00"
        r = c.patch(f"/api/todos/{t['id']}", json={"done": True, "from_notification": True}).json()
        assert r["remind_at"] == "2099-01-06T09:00"
        # Le rappel suivant sonne : sa notification compte de nouveau.
        assert work.todo_mark_reminded(t["id"], "2099-01-06T09:00")
        r = c.post(f"/api/todos/{t['id']}/reminder", json={"action": "done"}).json()
        assert r["remind_at"] == "2099-01-07T09:00"
    finally:
        work.todo_delete(t["id"])


def test_report_passe_minuit_puis_fait_decale_l_echeance_d_un_jour():
    t = work.todo_add(title="Soir", remind_at="2099-01-10T23:30", due="2099-01-10", recur="jour")
    try:
        work.todo_update(t["id"], remind_at="2099-01-11T00:35", keep_anchor=True)   # « Reporter 1 h »
        out = work.todo_update(t["id"], done=True)
        assert out["remind_at"] == "2099-01-11T23:30" and out["due"] == "2099-01-11"
    finally:
        work.todo_delete(t["id"])


def test_ajout_d_une_serie_deja_commencee_decale_l_echeance():
    t = work.todo_add(title="Hebdo", remind_at="2020-01-06T09:00", due="2020-01-06", recur="semaine",
                      remind_ts=time.mktime((2020, 1, 6, 9, 0, 0, 0, 0, -1)))
    try:
        days = (work.date.fromisoformat(t["due"]) - work.date.fromisoformat(t["remind_at"][:10])).days
        assert t["remind_at"] > "2020-01-06" and days == 0
    finally:
        work.todo_delete(t["id"])


def test_fait_et_plus_de_repetition_termine_la_tache():
    t = work.todo_add(title="Fin", remind_at="2099-01-05T09:00", recur="jour")
    try:
        out = work.todo_update(t["id"], done=True, recur="")
        assert out["done"] and out["recur"] == "" and out["remind_at"] == "2099-01-05T09:00"
    finally:
        work.todo_delete(t["id"])


def test_repetition_avec_seulement_l_instant_et_rappel_efface():
    t = work.todo_add(title="Sans rappel")
    try:
        ts = time.mktime((2099, 1, 5, 14, 30, 0, 0, 0, -1))
        out = work.todo_update(t["id"], remind_ts=ts, recur="jour")   # accepté : l'instant est un rappel
        assert out["recur"] == "jour" and out["remind_at"] == "2099-01-05T14:30"
        with work._db() as db:
            assert db.execute("SELECT recur_anchor FROM todo WHERE id = ?", (t["id"],)).fetchone()[0] \
                == "2099-01-05T14:30"
        cleared = work.todo_update(t["id"], remind_at="")   # rappel effacé : plus de répétition
        assert cleared["recur"] == "" and cleared["remind_at"] == ""
        with pytest.raises(ValueError):
            work.todo_update(t["id"], remind_at="", recur="semaine")
    finally:
        work.todo_delete(t["id"])


# ---------------------------------------------------------------- tickets
def test_graphql_garde_les_donnees_malgre_une_pr_illisible(monkeypatch):
    monkeypatch.setattr(work.settings.work, "github_repo", "moi/depot")
    seen = {}

    async def fake_gh(*args, stdin=None, json_ok=False):
        seen["json_ok"] = json_ok
        return json.dumps({"data": {"repository": {"issue": {"n": 1}}},
                           "errors": [{"message": "SAML", "path": ["repository", "issue", "timelineItems"]}]})

    monkeypatch.setattr(work, "_run_gh", fake_gh)
    out = asyncio.run(work._graphql("query"))
    assert out["repository"]["issue"] == {"n": 1} and seen["json_ok"]


def test_ticket_absent_dans_un_lien_message_en_francais(monkeypatch):
    monkeypatch.setattr(work.settings.work, "github_repo", "moi/depot")

    async def fake_gh(*args, stdin=None, json_ok=False):
        return json.dumps({"data": {"repository": {"i3": {"id": "X"}, "i999": None}},
                           "errors": [{"type": "NOT_FOUND",
                                       "message": "Could not resolve to an Issue with the number of 999."}]})

    monkeypatch.setattr(work, "_run_gh", fake_gh)
    with pytest.raises(ValueError, match="#999 introuvable"):
        asyncio.run(work._node_ids(3, 999))


def test_ecriture_faite_mais_relecture_ratee_rend_un_avertissement(monkeypatch):
    async def fail(number):
        raise RuntimeError("gh : délai dépassé")

    monkeypatch.setattr(work, "ticket_get", fail)
    out = asyncio.run(work.ticket_reread(7))
    assert out["saved"] and out["number"] == 7 and "relue" in out["warning"]


def test_etapes_sur_une_ligne_et_jamais_vides():
    assert work._steps_md(["a\n- [x] piège", "  ", "b"]) == "- [ ] a - [x] piège\n- [ ] b"
    assert work._steps_md(["", "\n"]) == ""


# ---------------------------------------------------------------- sauvegardes, appareils
def test_copie_de_securite_interrompue_nettoyee(tmp_path):
    (tmp_path / ".2020-01-01-avant-restauration-101010.tmp").mkdir()
    (tmp_path / ".2020-01-02.tmp").mkdir()
    maintenance._prune_debris(tmp_path, "2026-12-15")
    assert list(tmp_path.iterdir()) == []


def test_noms_de_sauvegarde_en_francais():
    assert maintenance._label("2026-12-15") == "15 décembre 2026"
    assert maintenance._label("2026-02-01-avant-restauration-191542") == "1 février 2026, avant restauration (19 h 15)"
    assert maintenance._label("autre") == "autre"


def test_nom_d_appareil_invisible_refuse():
    token, dev = devices.register("Tél\x00​\nde Léa", "browser")
    try:
        assert dev["label"] == "Télde Léa"
        with pytest.raises(ValueError):
            devices.rename(dev["id"], "\x00\x01")
        c = _client()
        r = c.patch(f"/api/devices/{dev['id']}", json={"label": "\x00"}, headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 400
    finally:
        devices.revoke(dev["id"])


# ---------------------------------------------------------------- commande arrêtée
@pytest.mark.skipif(sys.platform == "win32", reason="sleep et touch : Unix")
def test_commande_arretee_avec_le_tour(tmp_path):
    mark = tmp_path / "F"

    async def go():
        task = asyncio.create_task(macos_tools.run_shell(f"sleep 2; touch {mark}", cwd=str(tmp_path)))
        await asyncio.sleep(0.8)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(2.5)

    asyncio.run(go())
    assert not mark.exists()


# ---------------------------------------------------------------- Studio (Node)
@pytest.mark.skipif(not NODE, reason="Node requis")
def test_phrases_de_date_cinquieme_tour(tmp_path):
    shutil.copy(WORK_UI / "when.ts", tmp_path / "when.ts")
    (tmp_path / "essai.mts").write_text("""
import { parseWhen, stripWhen } from './when.ts';
const now = new Date(2026, 11, 15, 19, 0);
const w = (t: string, n = now) => { const r = parseWhen(t, n); return r ? [r.remindAt, r.recur ?? '', stripWhen(t, r.match)] : null; };
console.log(JSON.stringify([
  w('Fête tous les ans le 14 février'), w('Loyer chaque mois le 5 à 10h'), w('Sport toutes les semaines le lundi'),
  w('Anniv le 3 mars chaque année'), w('ce soir à 2h'), w('demain soir à 1h30'), w('ce soir à 9h'),
  w('Rdv 15/01 à 10h'), w('Anniv 1er mars'), w('Rdv lundi en huit'), w('Rdv ce mardi'), w('1/2 litre de lait'),
  w('lundi 9h', new Date(2026, 11, 14, 1, 0)),
]));
""", encoding="utf-8")
    out = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts")],
                         capture_output=True, text=True, encoding="utf-8", timeout=60,
                         env={**os.environ, "TZ": "Europe/Paris"})
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == [
        ["2027-02-14T09:00", "an", "Fête"], ["2027-01-05T10:00", "mois", "Loyer"],
        ["2026-12-21T09:00", "semaine", "Sport"], ["2027-03-03T09:00", "an", "Anniv"],
        ["2026-12-16T02:00", "", ""], ["2026-12-17T01:30", "", ""], ["2026-12-15T21:00", "", ""],
        ["2027-01-15T10:00", "", "Rdv"], ["2027-03-01T09:00", "", "Anniv"], ["2026-12-28T09:00", "", "Rdv"],
        ["2026-12-22T09:00", "", "Rdv"], None,
        ["2026-12-14T09:00", "", ""],
    ]


# ---------------------------------------------------------------- sixième tour : restes du cinquième
def test_question_d_une_ia_de_code_montree_sans_chat_qui_suit(monkeypatch):
    """Tour que personne ne suit (réponse depuis une notification, session après un rechargement) : la question
    part quand même à tous les écrans, reste listée pour ceux qui se reconnectent, et la réponse revient."""
    from backend import main

    seen: list[dict] = []

    async def hook(ev):
        seen.append(ev)

    monkeypatch.setattr(main.agent, "question_hook", hook)
    monkeypatch.setattr(main.agent.memory, "has_conversation", lambda cid: cid == "conv-q")
    main.agent._agent_emit.pop("conv-q", None)
    args = {"questions": [{"question": "Quelle base ?", "options": [{"label": "SQLite"}, {"label": "Postgres"}]}]}

    async def go():
        task = asyncio.create_task(main.agent.ask_agent_question("conv-q", "q1", args))
        await asyncio.sleep(0.05)
        pending = main.agent.pending_questions()
        assert [q["id"] for q in pending] == ["q1"] and pending[0]["conversation_id"] == "conv-q"
        assert main.agent.answer_agent_question("conv-q", "q1", {"Quelle base ?": "SQLite"})
        return await task

    try:
        assert asyncio.run(go()) == {"Quelle base ?": "SQLite"}
    finally:
        main.agent.activity.pop("conv-q", None)   # activité d'un tour fictif : sinon « travail en cours » ensuite
    assert [e["type"] for e in seen] == ["agent_question", "agent_question_resolved"]
    assert main.agent.pending_questions() == []


def test_traitement_d_une_note_restauree_n_ecrit_plus(tmp_path, monkeypatch):
    from backend import notes

    monkeypatch.setattr(notes, "root", lambda: tmp_path)
    nid = "20261215-1015-essai-abc123"
    d = tmp_path / nid
    d.mkdir()
    (d / "note.json").write_text(json.dumps({"id": nid, "title": "Restaurée", "step": "done"}), encoding="utf-8")
    token = notes._job.set(notes._generation)   # traitement commencé avant la restauration
    try:
        notes.replaced()
        with pytest.raises(notes.NoteNotFound):
            notes._update(nid, step="error")
        with pytest.raises(notes.NoteNotFound):
            notes._write_md(nid, "écrasée")
        notes._progress(nid, 0.5)   # avancement : ignoré sans erreur
    finally:
        notes._job.reset(token)
    assert json.loads((d / "note.json").read_text(encoding="utf-8"))["step"] == "done"
    assert not (d / "note.md").exists()
    assert notes._update(nid, title="Restaurée")["step"] == "done"   # hors traitement : écritures normales


# ---------------------------------------------------------------- tickets testés au navigateur (dépôt jetable)
def test_etiquette_absente_creee_puis_ticket_cree(monkeypatch):
    monkeypatch.setattr(work.settings.work, "github_repo", "moi/depot")
    monkeypatch.setattr(work, "REPO", "moi/depot")
    calls: list[tuple] = []

    async def fake_gh(*args, stdin=None, json_ok=False):
        calls.append(args)
        if args[:2] == ("issue", "create") and not any(c[:2] == ("label", "create") for c in calls):
            raise RuntimeError("could not add label: 'plan' not found")
        return "https://github.com/moi/depot/issues/9\n"

    async def fake_reread(number):
        return {"number": number}

    monkeypatch.setattr(work, "_run_gh", fake_gh)
    monkeypatch.setattr(work, "ticket_reread", fake_reread)
    out = asyncio.run(work.ticket_create("Plan", labels=["plan"]))
    assert out["number"] == 9
    label = [c for c in calls if c[:2] == ("label", "create")]
    assert len(label) == 1 and label[0][2] == "plan" and "--force" not in label[0]   # jamais repeinte


def test_puces_tapees_devant_les_etapes_retirees():
    assert work._steps_md(["- Une", "[ ] Deux", "1. Trois", "- [x] Quatre", "Cinq - six"]) == \
        "- [ ] Une\n- [ ] Deux\n- [ ] Trois\n- [ ] Quatre\n- [ ] Cinq - six"


# ---------------------------------------------------------------- copie des sauvegardes hors de la machine
def test_copie_des_sauvegardes_ailleurs_sans_les_secrets(tmp_path, monkeypatch):
    from backend.config import settings
    from backend.memory import MemoryStore

    data = tmp_path / "donnees"
    data.mkdir()
    monkeypatch.setattr(type(settings), "data_path", property(lambda self: data))
    monkeypatch.setattr(settings, "memory_dir", str(tmp_path / "memoire"))
    monkeypatch.setattr(maintenance, "LOCAL_CONFIG_PATH", tmp_path / "absent.yaml")
    (data / "devices.json").write_text("{}", encoding="utf-8")
    disque = tmp_path / "disque"
    disque.mkdir()
    store = MemoryStore(data / "nova.sqlite3", settings.memory_path, "http://127.0.0.1:1", "x")
    try:
        with pytest.raises(ValueError):
            maintenance.check_mirror(str(data / "backups"))        # dans les données de Nova : refusé
        with pytest.raises(ValueError):
            maintenance.check_mirror("relatif/dossier")
        with pytest.raises(ValueError):
            maintenance.check_mirror(str(tmp_path / "absent"))
        store.kv_set(maintenance.MIRROR_KEY, str(disque))
        made = maintenance.backup_now(store)
        copy = disque / maintenance.MIRROR_FOLDER / made["day"]
        assert (copy / "nova.sqlite3").is_file() and not (copy / "devices.json").exists()
        state = store.kv_get(maintenance.MIRROR_STATE_KEY)
        assert state["error"] is None and state["day"] == made["day"]
        # Disque débranché : la sauvegarde réussit quand même, l'échec de la copie est noté.
        store.kv_set(maintenance.MIRROR_KEY, str(tmp_path / "debranche"))
        maintenance.backup_now(store)
        assert "introuvable" in store.kv_get(maintenance.MIRROR_STATE_KEY)["error"]
    finally:
        store.close() if hasattr(store, "close") else None


# ---------------------------------------------------------------- recherche globale (⌘K)
def test_recherche_globale_taches_conversations_et_source_en_panne(monkeypatch):
    from backend import main, recherche

    t = work.todo_add(title="Réviser l'Été indien", notes="paroles")
    try:
        async def panne():
            raise RuntimeError("GitHub injoignable")

        monkeypatch.setattr(recherche.work.settings.work, "github_repo", "moi/depot")
        monkeypatch.setattr(recherche.work, "ticket_board", panne)
        out = asyncio.run(recherche.search("ete INDIEN", main.memory))
        assert [x["id"] for x in out["todos"]] == [t["id"]]
        assert out["tickets"] == []   # source en panne : vide, sans faire tomber les autres
        assert asyncio.run(recherche.search("e", main.memory))["todos"] == []   # trop court
    finally:
        work.todo_delete(t["id"])


def test_revue_de_la_semaine_compte_les_fois_des_taches_repetees():
    simple = work.todo_add(title="Simple de la semaine")
    serie = work.todo_add(title="Série de la semaine", remind_at="2099-01-05T09:00", recur="jour")
    try:
        before = work.week_review()
        work.todo_update(simple["id"], done=True)
        work.todo_update(serie["id"], done=True)   # repart au lendemain : compte quand même comme faite
        after = work.week_review()
        assert after["done"] == before["done"] + 2
        assert "Série de la semaine" in after["done_titles"] and after["added"] >= 2
    finally:
        work.todo_delete(simple["id"])
        work.todo_delete(serie["id"])


def test_revue_compte_chaque_fois_meme_apres_le_rappel_suivant(monkeypatch):
    """« Médicament » coché lundi, puis mardi : 2 dans la revue, même si le rappel du lendemain est parti entre-temps
    (il remettait recur_done_at à vide : la revue comptait 0). « Annuler » retire la dernière fois."""
    clock = {"t": 4_000_000_000.0}
    monkeypatch.setattr(work.time, "time", lambda: clock["t"])
    serie = work.todo_add(title="Médicament de la revue", remind_at="2099-01-05T09:00", recur="jour")
    try:
        before = work.week_review(now=clock["t"] + 3 * 86400)["done"]
        row = work.todo_update(serie["id"], done=True)           # lundi
        work.todo_mark_reminded(serie["id"], row["remind_at"], row.get("remind_ts"))   # rappel de mardi parti
        clock["t"] += 86400
        work.todo_update(serie["id"], done=True)                 # mardi
        assert work.week_review(now=clock["t"] + 86400)["done"] == before + 2
        work.todo_update(serie["id"], done=False)                # « Annuler » mardi
        assert work.week_review(now=clock["t"] + 86400)["done"] == before + 1
    finally:
        work.todo_delete(serie["id"])


def test_revue_garde_les_fois_d_une_serie_arretee(monkeypatch):
    """Coché lundi et mardi, puis « Fait, et ne plus répéter » mercredi : 3 dans la revue (avant : 1, les fois
    d'avant disparaissaient quand la tâche était finie)."""
    clock = {"t": 4_100_000_000.0}
    monkeypatch.setattr(work.time, "time", lambda: clock["t"])
    serie = work.todo_add(title="Série arrêtée de la revue", remind_at="2099-02-05T09:00", recur="jour")
    try:
        before = work.week_review(now=clock["t"] + 3 * 86400)["done"]
        for _ in range(2):
            work.todo_update(serie["id"], done=True)
            clock["t"] += 86400
        work.todo_update(serie["id"], done=True, recur="")       # fini pour de bon
        assert work.week_review(now=clock["t"] + 86400)["done"] == before + 3
    finally:
        work.todo_delete(serie["id"])


def test_journal_des_fois_repris_une_seule_fois():
    """Mise à jour : à la création de todo_recur_log, la dernière fois cochée connue (recur_done_at) y entre, une
    seule fois, même si la base est rouverte aussitôt."""
    serie = work.todo_add(title="Série reprise du journal", remind_at="2099-03-05T09:00", recur="jour")
    try:
        with work._db() as con:
            con.execute("DROP TABLE todo_recur_log")
            con.execute("UPDATE todo SET recur_done_at = 4200000000 WHERE id = ?", (serie["id"],))
        for _ in range(2):
            with work._db() as con:
                rows = con.execute("SELECT at FROM todo_recur_log WHERE todo_id = ?", (serie["id"],)).fetchall()
        assert [r["at"] for r in rows] == [4200000000]
    finally:
        work.todo_delete(serie["id"])


def test_debut_de_serie_donne_par_le_studio():
    """« le 31 de chaque mois » tapé en avril : premier rappel le 30 avril, début de série le 31 mars. Les fois
    suivantes repartent du 31 (31 mai), au lieu de rester au 30. Un début de série incohérent (après le premier
    rappel) est ignoré."""
    t = work.todo_add(title="Loyer de la série", remind_at="2099-04-30T09:00", recur="mois",
                      recur_anchor="2099-03-31T09:00")
    bad = work.todo_add(title="Série au début faux", remind_at="2099-04-30T09:00", recur="mois",
                        recur_anchor="2099-05-31T09:00")
    try:
        nxt = work.todo_update(t["id"], done=True)
        assert nxt["remind_at"] == "2099-05-31T09:00"
        assert work.todo_update(bad["id"], done=True)["remind_at"] == "2099-05-30T09:00"
    finally:
        work.todo_delete(t["id"])
        work.todo_delete(bad["id"])


def test_debut_de_serie_garde_au_rappel_renvoye_et_a_l_heure_du_rappel():
    """Relecture à froid : le même rappel renvoyé tel quel (un outil qui renvoie toute la tâche) ne fait pas
    perdre le début de série ; une ancre sans heure prend celle du rappel (pas minuit)."""
    t = work.todo_add(title="Loyer renvoyé", remind_at="2099-04-30T09:00", recur="mois",
                      recur_anchor="2099-03-31T09:00")
    nue = work.todo_add(title="Loyer sans heure", remind_at="2099-04-30T09:00", recur="mois",
                        recur_anchor="2099-03-31")
    try:
        same = work.todo_update(t["id"], title="Loyer renvoyé !", remind_at="2099-04-30T09:00")
        assert same["series_start"] == "2099-03-31T09:00"
        assert work.todo_update(t["id"], done=True)["remind_at"] == "2099-05-31T09:00"
        assert nue["series_start"] == "2099-03-31T09:00"
        assert work.todo_update(nue["id"], done=True)["remind_at"] == "2099-05-31T09:00"
        moved = work.todo_update(t["id"], remind_at="2099-06-10T09:00")   # nouvelle date : la série en repart
        assert moved["series_start"] == ""
    finally:
        work.todo_delete(t["id"])
        work.todo_delete(nue["id"])


def test_releve_android_sans_rappels_perimes():
    """Appli sans Firebase (relève toutes les 15 min) : les rappels d'une tâche faite, supprimée ou déjà cochée
    ailleurs depuis ne sont plus montrés en retard."""
    from backend import main

    ouverte = work.todo_add(title="Toujours à faire")
    faite = work.todo_add(title="Faite entre-temps")
    serie = work.todo_add(title="Série cochée ailleurs", remind_at="2099-01-05T09:00", recur="jour")
    try:
        work.todo_update(faite["id"], done=True)
        work.todo_update(serie["id"], done=True)   # passe à la fois suivante : l'ancien rappel est périmé
        avant = 1.0   # mis en file avant que la série soit cochée
        msgs = [{"title": "Rappel", "todo_id": t["id"], "queued_at": avant} for t in (ouverte, faite, serie)]
        kept = main._still_current([*msgs, {"title": "Autre"}])
        assert [m.get("todo_id") for m in kept] == [ouverte["id"], None]
        # Rappel de la nouvelle fois mis en file après la coche (avant qu'elle soit marquée donnée) : gardé.
        apres = [{"title": "Rappel", "todo_id": serie["id"], "queued_at": 9e12}]
        assert main._still_current(apres) == apres
    finally:
        for t in (ouverte, faite, serie):
            work.todo_delete(t["id"])
