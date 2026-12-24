"""Audit du travail (todo, tickets, rappels, Aujourd'hui) : retard et « aujourd'hui » selon la même règle partout,
données de la todo vérifiées (400, 404), tickets créés sans doublon, étapes cochées sans se tromper, alertes sans
doublon. Jamais de vrai GitHub : `gh` et GraphQL sont simulés."""

import asyncio
import json
import shutil
import sqlite3
import subprocess
import time
from datetime import datetime
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from backend import alerts, work
from backend.config import settings

ROOT = Path(__file__).resolve().parent.parent
WORK_UI = ROOT / "livekit_app" / "components" / "studio" / "work"
NODE = shutil.which("node")


def _client() -> TestClient:
    from backend.main import app

    return TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420", headers={"X-Nova": "1"})


@pytest.fixture
def todo_vide():
    with work._db() as con:
        con.execute("DELETE FROM todo")
    yield
    with work._db() as con:
        con.execute("DELETE FROM todo")


# ---------------------------------------------------------------- 1 et 14. en retard / aujourd'hui
NOW = datetime(2026, 12, 14, 15, 0)


@pytest.mark.parametrize(("due", "remind", "attendu"), [
    ("2026-12-20", "2026-12-13T09:00", "bientot"),     # rappel passé, échéance à venir : pas en retard
    ("2026-12-20", "2026-12-14T09:00", "aujourdhui"),  # rappel du jour : aujourd'hui, pas en retard
    ("", "2026-12-14T09:00", "retard"),                # sans échéance, rappel passé
    ("", "2026-12-14T18:00", "aujourdhui"),
    ("2026-12-13", "", "retard"),
    ("2026-12-14", "2026-12-10T09:00", "aujourdhui"),  # échéance du jour, vieux rappel
    ("2027-03-01", "2026-12-16T09:00", "bientot"),
    ("2027-03-01", "", "plustard"),
    ("", "", "plustard"),
])
def test_rangement_des_taches(due, remind, attendu):
    assert work.todo_bucket({"due": due, "remind_at": remind, "done": False}, NOW) == attendu


def test_pastille_et_resume_du_matin_suivent_la_regle(todo_vide, monkeypatch):
    today = datetime.now().strftime("%Y-%m-%d")
    work.todo_add("Échéance future, vieux rappel", due="2099-01-01", remind_at="2001-01-01 09:00")
    work.todo_add("En retard", due="2001-01-01")
    work.todo_add("Du jour", due=today)
    monkeypatch.setattr(work, "_board_raw", None)
    assert work.attention_count() == 2
    monkeypatch.setattr(settings.work, "github_repo", "", raising=False)
    summary = asyncio.run(alerts.morning_summary())
    assert "1 en retard et 1 aujourd'hui (En retard, Du jour)" in summary["body"]


# ---------------------------------------------------------------- 16. une seule définition de « bloqué »
def _node(n, state="OPEN", labels=(), blocked_by=()):
    return {"number": n, "title": f"T{n}", "state": state, "body": "",
            "labels": {"nodes": [{"name": x} for x in labels]},
            "blockedBy": {"nodes": [{"number": b[0], "title": "", "state": b[1], "labels": {"nodes": []}}
                                    for b in blocked_by]}}


def test_bloque_par_un_ticket_ouvert_compte_partout(todo_vide, monkeypatch):
    monkeypatch.setattr(type(settings.work), "enabled", property(lambda self: True), raising=False)
    raw = [
        _node(1, labels=["bloqué"]),
        _node(2, labels=["en cours"], blocked_by=[(9, "OPEN")]),     # en cours, mais attend #9 : bloqué
        _node(3, labels=["en cours"], blocked_by=[(8, "CLOSED")]),   # son blocage est fini : en cours
        _node(4, state="CLOSED", labels=["bloqué"]),                 # fait : jamais bloqué
    ]
    monkeypatch.setattr(work, "_board_raw", (0.0, raw))
    assert work.attention_count() == 2
    rows = {r["number"]: r for r in (work._board_row(json.loads(json.dumps(n)), {}) for n in raw)}
    assert [n for n, r in rows.items() if r["blocked"]] == [1, 2]

    async def board(closed_days=14):
        return list(rows.values())
    monkeypatch.setattr(work, "ticket_board", board)
    body = asyncio.run(alerts.morning_summary())["body"]
    assert "1 ticket en cours, 2 bloqués" in body


# ---------------------------------------------------------------- 8 et 9. données vérifiées, 400 et 404
def test_todo_donnees_verifiees(todo_vide):
    c = _client()
    assert c.post("/api/todos", json={"title": "x", "due": "2026-13-45"}).status_code == 400
    assert c.post("/api/todos", json={"title": "x", "priority": "urgente"}).status_code == 400
    assert c.post("/api/todos", json={"title": "   "}).status_code == 400
    # Trop long : 400 avec une raison lisible (le Studio affiche le detail), plus un 422 de pydantic.
    r = c.post("/api/todos", json={"title": "x" * 20000})
    assert r.status_code == 400 and r.json()["detail"].startswith("Titre trop long")
    r = c.post("/api/todos", json={"title": "x", "notes": "n" * 20001})
    assert r.status_code == 400 and r.json()["detail"].startswith("Notes trop longues")
    r = c.post("/api/todos", json={"title": "x", "project": "p" * 100})
    assert r.status_code == 400 and "trop long" in r.json()["detail"]
    r = c.post("/api/todos", json={"title": "x", "priority": "u" * 5000})
    assert r.status_code == 400 and len(r.json()["detail"]) < 200
    assert c.post("/api/todos", json={"title": "x", "remind_at": "0002-12-14T09:00"}).status_code == 400
    t = c.post("/api/todos", json={"title": "  Payer  ", "due": "2026-12-15 18:00", "remind_at": "20261210"}).json()
    assert (t["title"], t["due"], t["remind_at"]) == ("Payer", "2026-12-15", "2026-12-10T09:00")
    tid = t["id"]
    assert c.patch(f"/api/todos/{tid}", json={"due": "pas-une-date"}).status_code == 400
    assert c.patch(f"/api/todos/{tid}", json={"title": "  "}).status_code == 400
    assert c.patch(f"/api/todos/{tid}", json={"priority": "énorme"}).status_code == 400
    assert c.patch(f"/api/todos/{tid}", json={"remind_at": "0002-12-14T09:00"}).status_code == 400
    assert work.todo_list()[0]["due"] == "2026-12-15"                       # rien n'a bougé
    assert c.patch("/api/todos/999999", json={"done": True}).status_code == 404
    assert c.patch(f"/api/todos/{tid}", json={"priority": "haute"}).json()["priority"] == "haute"
    assert c.delete(f"/api/todos/{tid}").json() == {"ok": True, "id": tid}
    assert c.delete(f"/api/todos/{tid}").status_code == 404
    # Outils MCP : mêmes vérifications (work.py).
    with pytest.raises(ValueError):
        work.todo_add("x", due="2026-02-30")
    with pytest.raises(work.TodoNotFound):
        work.todo_delete(tid)


# ---------------------------------------------------------------- 19. rappel déplacé pendant son envoi
def test_rappel_deplace_pendant_l_envoi_pas_marque(todo_vide):
    t = work.todo_add("Rappel", remind_at="2001-01-01 09:00")
    due = work.todo_pending_reminders()
    assert [r["id"] for r in due] == [t["id"]]
    # Un autre appareil reporte le rappel pendant l'envoi : il n'est pas marqué, il partira à sa nouvelle heure.
    work.todo_update(t["id"], remind_at="2099-01-01 09:00")
    assert work.todo_mark_reminded(t["id"], due[0]["remind_at"]) is False
    with sqlite3.connect(settings.data_path / "tasks.db") as con:
        assert con.execute("SELECT reminded FROM todo WHERE id = ?", (t["id"],)).fetchone()[0] == 0


def test_rappel_pas_perdu_si_nova_redemarre_pendant_l_envoi(todo_vide):
    t = work.todo_add("Rappel", remind_at="2001-01-01 09:00")
    assert [r["id"] for r in work.todo_pending_reminders()] == [t["id"]]
    # Arrêt avant l'envoi : rien n'a été marqué, le rappel est relu au démarrage suivant.
    due = work.todo_pending_reminders()
    assert [r["id"] for r in due] == [t["id"]]
    assert work.todo_mark_reminded(t["id"], due[0]["remind_at"]) is True
    assert work.todo_pending_reminders() == []


# ---------------------------------------------------------------- 4, 11 et 12. tickets (gh simulé)
@pytest.fixture
def gh(monkeypatch):
    calls = []
    state = {"body": "", "labels": [], "state": "OPEN"}

    async def fake_gh(*args, stdin=None):
        calls.append(args)
        if args[:2] == ("issue", "create"):
            return "https://github.com/o/r/issues/41\n"
        if args[:2] == ("issue", "view"):
            return json.dumps({"number": 7, "body": state["body"], "state": state["state"],
                               "labels": [{"name": x} for x in state["labels"]]})
        if args[:2] == ("issue", "edit"):
            if stdin is not None:
                state["body"] = stdin
            return ""
        if args[:2] == ("issue", "close"):
            state["state"] = "CLOSED"
            return ""
        return ""

    async def fake_get(number):
        return {"number": number}
    monkeypatch.setattr(work, "_run_gh", fake_gh)
    monkeypatch.setattr(work, "ticket_get", fake_get)
    return calls, state


def test_parent_inconnu_ne_cree_rien(gh, monkeypatch):
    calls, _ = gh

    async def node_ids(*numbers):
        raise ValueError(f"Ticket {numbers[0]} introuvable")
    monkeypatch.setattr(work, "_node_ids", node_ids)
    with pytest.raises(ValueError):
        asyncio.run(work.ticket_create("Partie 2", parent=999))
    assert not any(a[:2] == ("issue", "create") for a in calls)


def test_lien_au_parent_rate_rend_le_ticket_avec_un_avertissement(gh, monkeypatch):
    calls, _ = gh

    async def node_ids(*numbers):
        return ["id"] * len(numbers)

    async def link(*a, **k):
        raise RuntimeError("GitHub refuse le lien")
    monkeypatch.setattr(work, "_node_ids", node_ids)
    monkeypatch.setattr(work, "ticket_link", link)
    out = asyncio.run(work.ticket_create("Partie 2", parent=12))
    assert out["number"] == 41 and "parent #12" in out["warning"]
    assert sum(a[:2] == ("issue", "create") for a in calls) == 1


def test_etape_cochee_verifiee_par_son_texte(gh):
    _, state = gh
    state["body"] = "Exemple :\n```\n- [ ] pas une étape\n```\n## Étapes\n- [ ] a\n- [ ] b"
    assert [s["text"] for s in work.parse_steps(state["body"])] == ["a", "b"]
    asyncio.run(work.ticket_step(7, 1, True, "b"))
    assert "- [x] b" in state["body"] and "- [ ] pas une étape" in state["body"]
    with pytest.raises(ValueError, match="a changé"):
        asyncio.run(work.ticket_step(7, 0, True, "b"))           # l'étape 1 n'est plus « b »
    asyncio.run(work.ticket_step(7, 0))                         # ancien client : l'index seul
    assert "- [x] a" in state["body"]


def test_fermer_retire_les_etiquettes_de_statut(gh):
    calls, state = gh
    state["labels"] = ["bloqué", "bug"]
    out = asyncio.run(work.ticket_set_status(7, "fait"))
    assert out["previous_status"] == "bloqué"
    edit = next(a for a in calls if a[:2] == ("issue", "edit"))
    assert "--remove-label" in edit and "bloqué" in edit and "bug" not in edit


# ---------------------------------------------------------------- 15. « bloqué » une seule fois
def test_bloque_deja_bloque_ne_realerte_pas(monkeypatch):
    sent = []

    async def fake(title, body, url, tag, reply=None):
        sent.append(title)
    monkeypatch.setattr(alerts, "_notify", fake)
    monkeypatch.setattr(alerts, "get_settings", lambda: {"agents": True, "morning_time": ""})
    asyncio.run(alerts.ticket_status(5, "bloqué", "claude-code", previous="bloqué"))
    assert sent == []
    asyncio.run(alerts.ticket_status(5, "bloqué", "claude-code", previous="en cours"))
    assert sent == ["Ticket #5 bloqué"]


# ---------------------------------------------------------------- 6. session de ticket relancée : une alerte
def test_relance_d_une_session_de_ticket_une_seule_alerte(monkeypatch):
    from backend import main

    cid = main.memory.ensure_conversation(None, "Ticket 12")
    main.memory.set_meta(cid, ticket=12)
    sent = []

    async def notify_now(title, body, url, tag):
        sent.append(title)

    async def handle(text, cid, mode, send):
        return "fini"
    monkeypatch.setattr(alerts, "notify_now", notify_now)
    monkeypatch.setattr(alerts, "get_settings", lambda: {"agents": True, "morning_time": ""})
    monkeypatch.setattr(main.agent, "handle", handle)

    async def run():
        main._launch_turn("reprends", cid, main.Mode("claude"), "Claude reprend la session")
        await main._runs[cid]
    asyncio.run(run())
    assert sent == ["Claude reprend la session"]          # la fin : alerts.turn_finished, étiquette du ticket


# ---------------------------------------------------------------- 17 et 18. pièces jointes
def test_pieces_jointes_ticket_verifie_et_auteur(monkeypatch):
    from backend import sharing

    c = _client()
    monkeypatch.setattr(work, "ticket_save_file", lambda *a: pytest.fail("fichier écrit pour un ticket absent"))
    assert c.post("/api/tickets/7/files", files={"file": ("a.txt", b"x", "text/plain")}).status_code == 409
    monkeypatch.setattr(type(settings.work), "enabled", property(lambda self: True), raising=False)

    async def ticket_get(n):
        if n == 9:
            raise RuntimeError("gh : délai dépassé (GitHub ne répond pas)")
        if n != 7:
            raise work.TicketNotFound("introuvable")
        return {"number": n}
    monkeypatch.setattr(work, "ticket_get", ticket_get)

    async def no_gh(*a, **k):   # jamais le vrai gh (commentaire « fichier joint »)
        raise RuntimeError("gh simulé")
    monkeypatch.setattr(work, "_run_gh", no_gh)
    assert c.post("/api/tickets/8/files", files={"file": ("a.txt", b"x", "text/plain")}).status_code == 404
    # GitHub injoignable : pas « introuvable », 502 (envoi depuis le Studio et depuis le partage).
    r = c.post("/api/tickets/9/files", files={"file": ("a.txt", b"x", "text/plain")})
    assert r.status_code == 502 and "GitHub injoignable" in r.json()["detail"]
    r = c.post("/api/share/files/abcdef0123456789/ticket", json={"number": 9})
    assert r.status_code == 502
    actors = []
    monkeypatch.setattr(sharing, "to_ticket", lambda fid, n: actors.append(work.current_actor()) or {"name": "a"})

    async def no_comment(n, text):
        return None
    monkeypatch.setattr(work, "ticket_comment", no_comment)
    assert c.post("/api/share/files/abcdef0123456789/ticket", json={"number": 7}).status_code == 200
    assert actors == ["studio"]


def test_fichier_joint_par_un_outil_note_au_journal(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVA_ACTOR", "claude-code-cli")
    src = tmp_path / "log.txt"
    src.write_text("trace")
    work.ticket_attach_path(31, str(src))
    assert work.ticket_activity(31)[0]["action"] == "fichier joint : log.txt"


# ---------------------------------------------------------------- 2, 3, 1 et 16 côté Studio (Node)
needs_node = pytest.mark.skipif(not NODE, reason="Node requis")


@needs_node
def test_regles_du_studio(tmp_path):
    for name in ("when.ts", "rules.ts"):
        shutil.copy(WORK_UI / name, tmp_path / name)
    (tmp_path / "essai.mts").write_text("""
import { parseWhen, stripWhen } from './when.ts';
import { todoBucketAt, ticketBlocked, ticketRunning } from './rules.ts';
const at15 = new Date(2026, 11, 14, 15, 0);
const w = (t: string, now = at15) => parseWhen(t, now)?.remindAt ?? null;
const r = parseWhen('Payer 2h de parking demain', at15);
console.log(JSON.stringify({
  aujourdhui: w("Appeler Paul aujourd'hui"),
  aujourdhuiTot: w("Appeler Paul aujourd'hui", new Date(2026, 11, 14, 8, 10)),
  ceMatin: w('Rappeler ce matin', new Date(2026, 11, 14, 10, 20)),
  parking: w('Payer 2h de parking'),
  route: w('Faire 3 h de route'),
  parkingDemain: r?.remindAt, titre: r ? stripWhen('Payer 2h de parking demain', r.match) : '',
  a2h: w('Réunion à 2h'),
  demain2h: w('Décoller demain 2h'),
  h14: w('Réunion 14h', new Date(2026, 11, 14, 9)),
  bucket: todoBucketAt({ due: '2026-12-20', remind_at: '2026-12-13T09:00', done: false }, '2026-12-14T15:00'),
  bucketJour: todoBucketAt({ due: '2026-12-20', remind_at: '2026-12-14T09:00', done: false }, '2026-12-14T15:00'),
  bloque: ticketBlocked({ status: 'en cours', blocked_by: [{ status: 'à faire' }] }),
  enCours: ticketRunning({ status: 'en cours', blocked_by: [{ status: 'à faire' }] }),
}));
""", encoding="utf-8")
    p = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    if p.returncode and "strip-types" in p.stderr:
        pytest.skip("Node trop ancien pour --experimental-strip-types")
    assert p.returncode == 0, p.stderr
    out = json.loads(p.stdout.strip().splitlines()[-1])
    assert out == {
        "aujourdhui": "2026-12-14T16:00", "aujourdhuiTot": "2026-12-14T09:00", "ceMatin": "2026-12-14T11:00",
        "parking": None, "route": None, "parkingDemain": "2026-12-15T09:00", "titre": "Payer 2h de parking",
        "a2h": "2026-12-15T02:00", "demain2h": "2026-12-15T02:00", "h14": "2026-12-14T14:00",
        "bucket": "bientot", "bucketJour": "aujourdhui", "bloque": True, "enCours": False,
    }


@needs_node
def test_dates_dites_durees_et_heures_passees(tmp_path):
    """« dans 1h30 », « et demie », « demi-heure », heure déjà passée, « à minuit », « jeudi 7 janvier »."""
    shutil.copy(WORK_UI / "when.ts", tmp_path / "when.ts")
    (tmp_path / "essai.mts").write_text("""
import { parseWhen, stripWhen } from './when.ts';
const now = new Date(2026, 11, 15, 10, 0);
const w = (t: string, n = now) => parseWhen(t, n)?.remindAt ?? null;
const r = parseWhen('Appeler Paul dans 1 h 30', now);
console.log(JSON.stringify({
  h130: w('Rappelle-moi dans 1h30'), espaces: r?.remindAt, titre: r ? stripWhen('Appeler Paul dans 1 h 30', r.match) : '',
  demie: w('dans 1 heure et demie'), demiHeure: w('dans une demi-heure'),
  vol: w('Vol AF 1h30 retard'), episode: w('Regarder épisode 1:30'), route: w('1h30 de route'),
  demain130: w('Décoller demain 1h30'),
  soirPasse: w('ce soir à 18h', new Date(2026, 11, 15, 19, 0)), matinPasse: w("aujourd'hui à 8h"),
  minuit: w('ce soir à minuit'), jeudi: w('jeudi 7 janvier réunion'), lundi: w('Lundi 22 décembre'),
  mars: w('Acheter 2 mars'),
}));
""", encoding="utf-8")
    p = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    if p.returncode and "strip-types" in p.stderr:
        pytest.skip("Node trop ancien pour --experimental-strip-types")
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout.strip().splitlines()[-1]) == {
        "h130": "2026-12-15T11:30", "espaces": "2026-12-15T11:30", "titre": "Appeler Paul",
        "demie": "2026-12-15T11:30", "demiHeure": "2026-12-15T10:30",
        "vol": None, "episode": None, "route": None, "demain130": "2026-12-16T01:30",
        "soirPasse": "2026-12-15T20:00", "matinPasse": "2026-12-15T11:00",
        "minuit": "2026-12-16T00:00", "jeudi": "2027-01-07T09:00", "lundi": "2026-12-22T09:00",
        "mars": None,
    }


@pytest.mark.parametrize(("error", "missing"), [
    ("gh: Could not resolve to an Issue with the number of 999. (repository.issue)", True),
    ("NOT_FOUND", True),
    ("gh : délai dépassé (GitHub ne répond pas)", False),
    ("HTTP 401: Bad credentials", False),
])
def test_ticket_absent_ou_github_injoignable(monkeypatch, error, missing):
    """Un ticket vraiment absent lève TicketNotFound ; une panne de GitHub reste une erreur ordinaire."""
    monkeypatch.setattr(type(settings.work), "enabled", property(lambda self: True), raising=False)

    async def graphql(*a, **k):
        raise RuntimeError(error)
    monkeypatch.setattr(work, "_graphql", graphql)
    with pytest.raises(RuntimeError) as info:
        asyncio.run(work.ticket_get(999))
    assert isinstance(info.value, work.TicketNotFound) is missing


# ---------------------------------------------------------------- R7. limite de nouveau atteinte : pas « a échoué »
@pytest.mark.parametrize(("before", "expected"), [(None, "limit"), ({"provider": "claude", "at": 1.0}, "limit_again")])
def test_tour_arrete_par_sa_limite(monkeypatch, before, expected):
    from backend import main

    cid = main.memory.ensure_conversation(None, "Ticket 13")
    main.memory.set_meta(cid, ticket=13, limit=before)
    calls = []

    async def _handle(text, conv_id, mode, send, history, spoken, **_k):
        main.memory.set_meta(conv_id, ai_ok=False, limit={"provider": "claude", "at": time.time()})
    monkeypatch.setattr(main.agent, "_handle", _handle)
    monkeypatch.setattr(main.agent, "on_turn_finished", lambda *a: calls.append(a))
    asyncio.run(main.agent.handle("reprends", cid, main.Mode("claude"), lambda ev: asyncio.sleep(0)))
    assert calls[0][3] == expected
    sent = []

    async def notify(title, body, url, tag, reply=None):
        sent.append(title)
    monkeypatch.setattr(alerts, "_notify", notify)
    monkeypatch.setattr(alerts, "get_settings", lambda: {"agents": True, "morning_time": ""})
    asyncio.run(alerts.turn_finished(cid, "Ticket", 13, expected, 50))
    assert sent == [f"Claude {'a de nouveau atteint' if before else 'a atteint'} sa limite sur le ticket #13"]
    main.memory.delete_conversation(cid)


@needs_node
def test_rappels_en_un_geste(tmp_path):
    """Heures proposées dans le menu d'un ticket et la fiche d'une tâche, selon l'heure du Mac."""
    shutil.copy(WORK_UI / "clock.ts", tmp_path / "clock.ts")
    src = (WORK_UI / "reminders.ts").read_text(encoding="utf-8").replace("from './clock'", "from './clock.ts'")
    (tmp_path / "reminders.ts").write_text(src, encoding="utf-8")
    (tmp_path / "essai.mts").write_text("""
import { reminderPresets } from './reminders.ts';
const p = (d: Date) => reminderPresets(d).map((x) => `${x.label}=${x.at}`);
console.log(JSON.stringify({
  nuit: p(new Date(2026, 11, 15, 1, 16)),        // mardi 1 h 16
  apresMidi: p(new Date(2026, 11, 15, 15, 0)),   // mardi 15 h
  soir: p(new Date(2026, 11, 15, 20, 0)),        // mardi 20 h
  dimanche: p(new Date(2026, 11, 20, 15, 0)),    // dimanche : lundi 9h = demain 9h, pas de doublon
  lundiTot: p(new Date(2026, 11, 21, 7, 0)),     // lundi 7 h : lundi 9h = aujourd'hui
}));
""", encoding="utf-8")
    p = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    if p.returncode and "strip-types" in p.stderr:
        pytest.skip("Node trop ancien pour --experimental-strip-types")
    assert p.returncode == 0, p.stderr
    out = json.loads(p.stdout.strip().splitlines()[-1])
    assert out["nuit"] == ["Ce matin 9\u00a0h=2026-12-15T09:00", "Ce soir 18\u00a0h=2026-12-15T18:00", "Lundi 9\u00a0h=2026-12-21T09:00"]
    assert out["apresMidi"] == ["Ce soir 18\u00a0h=2026-12-15T18:00", "Demain 9\u00a0h=2026-12-16T09:00",
                                "Lundi 9\u00a0h=2026-12-21T09:00"]
    assert out["soir"] == ["Demain 9\u00a0h=2026-12-16T09:00", "Lundi 9\u00a0h=2026-12-21T09:00"]
    assert out["dimanche"] == ["Ce soir 18\u00a0h=2026-12-20T18:00", "Demain 9\u00a0h=2026-12-21T09:00"]
    assert out["lundiTot"] == ["Lundi 9\u00a0h=2026-12-21T09:00", "Ce soir 18\u00a0h=2026-12-21T18:00",
                               "Demain 9\u00a0h=2026-12-22T09:00"]   # dans l'ordre du temps


@needs_node
def test_saisie_dictee_et_nuit(tmp_path):
    """Phrase dictée : point final et « rappelle-moi de » retirés du titre ; après minuit, « demain » est le jour
    qui suit la nuit (comme « ce matin 9h » des rappels en un geste)."""
    shutil.copy(WORK_UI / "when.ts", tmp_path / "when.ts")
    (tmp_path / "essai.mts").write_text("""
import { parseWhen, stripWhen } from './when.ts';
const night = new Date(2026, 11, 15, 1, 30), day = new Date(2026, 11, 15, 15, 0);
const f = (t: string, now: Date) => { const r = parseWhen(t, now); return [r?.remindAt ?? null, r ? stripWhen(t, r.match) : t]; };
console.log(JSON.stringify([
  f("Rappelle-moi d'appeler le garage demain à 14h.", night),
  f("Appeler le garage demain à 14h.", day),
  f("rappelle moi de sortir les poubelles ce soir", day),
  f("N'oublie pas d'acheter du pain dans 2 heures.", day),
  f("Pense à Marie après-demain", night),
  f("Rappelle-moi demain", day),
]));
""", encoding="utf-8")
    p = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    if p.returncode and "strip-types" in p.stderr:
        pytest.skip("Node trop ancien pour --experimental-strip-types")
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout.strip().splitlines()[-1]) == [
        ["2026-12-15T14:00", "Appeler le garage"],
        ["2026-12-16T14:00", "Appeler le garage"],
        ["2026-12-15T20:00", "Sortir les poubelles"],
        ["2026-12-15T17:00", "Acheter du pain"],
        ["2026-12-16T09:00", "Pense à Marie"],
        ["2026-12-16T09:00", "Rappelle-moi"],
    ]


# ---------------------------------------------------------------- relecture des tickets
def test_etape_par_texte_vise_la_bonne(gh):
    _, state = gh
    state["body"] = "- [x] Écrire les tests\n- [ ] Lancer les tests"
    asyncio.run(work.ticket_step(7, "tests", True))
    assert state["body"] == "- [x] Écrire les tests\n- [x] Lancer les tests"
    state["body"] = "- [ ] Écrire les tests\n- [ ] Lancer les tests"
    with pytest.raises(ValueError, match="Plusieurs étapes"):
        asyncio.run(work.ticket_step(7, "tests", True))
    asyncio.run(work.ticket_step(7, "Lancer les tests", True))      # texte exact
    assert state["body"] == "- [ ] Écrire les tests\n- [x] Lancer les tests"


def test_etiquettes_de_statut_creees_sans_erreur(gh, monkeypatch):
    calls, _ = gh
    monkeypatch.setattr(work, "_labels_ready", set())
    asyncio.run(work._ensure_status_labels())
    creates = [a for a in calls if a[:2] == ("label", "create")]
    assert creates and all("--force" in a for a in creates)
    assert not any(a[:2] == ("label", "list") for a in calls)
    n = len(calls)
    asyncio.run(work._ensure_status_labels())            # une fois par processus
    assert len(calls) == n


def test_verrou_des_tickets_entre_processus(tmp_path):
    """Le verrou d'un ticket est aussi un fichier verrouillé : un autre processus attend son tour."""
    import sys
    import textwrap

    async def hold():
        async with work._body_lock(9):
            script = textwrap.dedent(f"""
                import sys, time
                sys.path.insert(0, {str(Path(__file__).resolve().parent.parent)!r})
                from backend import work
                t = time.time()
                f = work._lock_file(__import__('pathlib').Path({str(settings.data_path / 'locks' / 'ticket-9.lock')!r}))
                work._unlock_file(f)
                print(round(time.time() - t, 2))
            """)
            proc = await asyncio.create_subprocess_exec(sys.executable, "-c", script,
                                                        stdout=asyncio.subprocess.PIPE)
            await asyncio.sleep(1.0)
        out, _ = await proc.communicate()
        return float(out.decode().strip().splitlines()[-1])

    waited = asyncio.run(hold())
    # Sans verrou, ~0 s. Le chronomètre de l'autre processus ne part qu'après son démarrage et l'import du backend,
    # qui prennent une part de la seconde sous charge (0,75 s mesuré) : 0,3 s prouve l'attente, avec de la marge.
    assert waited >= 0.3
