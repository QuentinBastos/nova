"""Sessions « Confier à Claude » rangées par dépôt : chaque session note le dépôt des tickets au moment où elle
part ; la fiche d'un ticket et le tableau ne montrent que celles du dépôt actuel (le n° 12 d'un autre dépôt est un
autre ticket) ; les sessions d'avant, sans dépôt noté, sont rattachées une fois au dépôt actuel. Une ancienne
session reprise après un changement de dépôt reste une simple conversation. Les conversations, elles, restent toutes
dans la liste."""

import asyncio

import pytest
from starlette.testclient import TestClient

from backend import work
from backend.config import settings
from backend.router import Mode


def _client() -> TestClient:
    from backend.main import app

    return TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420", headers={"X-Nova": "1"})


@pytest.fixture
def nova(monkeypatch):
    from backend import main

    monkeypatch.setattr(work, "REPO", "moi/nova")
    monkeypatch.setattr(work, "_migrated", set())
    monkeypatch.setattr(type(settings.work), "enabled", property(lambda self: True), raising=False)
    calls = []
    monkeypatch.setattr(main.agent, "on_turn_finished", lambda *a: calls.append(a))

    async def handle(text, cid, mode, send, history, spoken, **_k):
        main.memory.add_message(cid, "assistant", "C'est fait.", "Claude Code")
        return cid

    monkeypatch.setattr(main.agent, "_handle", handle)
    made: list[str] = []
    yield main, calls, made
    for cid in made:
        main.memory.delete_conversation(cid)


async def _noop(ev):
    pass


def _confier(main, made, ticket=None, cid=None) -> str:
    cid = asyncio.run(main.agent.handle("Fais le ticket", cid, Mode.CLAUDE, _noop, ticket=ticket))
    made.append(cid)
    return cid


def _sessions(n: int) -> list[str]:
    return [s["conversation_id"] for s in _client().get(f"/api/tickets/{n}/sessions").json()]


def test_la_session_note_son_depot(nova):
    main, _calls, made = nova
    cid = _confier(main, made, ticket=12)
    assert main.memory.get_meta(cid)["ticket_repo"] == "moi/nova"


def test_changer_de_depot_ne_melange_pas_les_sessions(nova, monkeypatch):
    main, _calls, made = nova
    ancienne = _confier(main, made, ticket=12)
    assert _sessions(12) == [ancienne]
    monkeypatch.setattr(work, "REPO", "autre/depot")
    assert _sessions(12) == []
    nouvelle = _confier(main, made, ticket=12)
    assert _sessions(12) == [nouvelle]
    from backend import main as m
    assert m._last_session(12)["conversation_id"] == nouvelle
    # Revenu à l'ancien dépôt : ses sessions reviennent.
    monkeypatch.setattr(work, "REPO", "Moi/Nova")
    assert _sessions(12) == [ancienne]


def test_session_d_avant_rattachee_au_depot_actuel(nova, monkeypatch):
    main, _calls, made = nova
    cid = main.memory.ensure_conversation(None, "Ticket 5")
    made.append(cid)
    main.memory.set_meta(cid, ticket=5, ticket_state="done")      # session d'avant : numéro seul
    assert _sessions(5) == [cid]
    assert main.memory.get_meta(cid)["ticket_repo"] == "moi/nova"
    monkeypatch.setattr(work, "REPO", "autre/depot")
    assert _sessions(5) == []


def test_ancienne_session_reprise_reste_une_conversation(nova, monkeypatch):
    main, calls, made = nova
    cid = _confier(main, made, ticket=12)
    monkeypatch.setattr(work, "REPO", "autre/depot")
    _confier(main, made, cid=cid)                                  # suite tapée dans la conversation
    assert calls[-1][2] is None                                    # pas d'alerte « ticket #12 » du nouveau dépôt
    meta = main.memory.get_meta(cid)
    assert (meta["ticket"], meta["ticket_repo"]) == (12, "moi/nova")
    assert _sessions(12) == []


def test_sans_depot_aucun_filtre(nova, monkeypatch):
    main, _calls, made = nova
    monkeypatch.setattr(work, "REPO", "")
    cid = _confier(main, made, ticket=3)
    assert _sessions(3) == [cid]


def test_relance_d_une_ancienne_session_previent_de_sa_fin(nova, monkeypatch):
    from backend import alerts

    main, _calls, made = nova
    cid = main.memory.ensure_conversation(None, "Ticket 12")
    made.append(cid)
    main.memory.set_meta(cid, ticket=12, ticket_repo="ancien/depot")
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
    # Plus suivie par un ticket du dépôt actuel : la relance prévient elle-même de la fin.
    assert sent == ["Claude reprend la session", "Claude a fini la session"]


def test_un_message_ne_rattache_pas_les_anciennes_sessions(nova, monkeypatch):
    main, _calls, made = nova
    cid = main.memory.ensure_conversation(None, "Ticket 5")
    made.append(cid)
    main.memory.set_meta(cid, ticket=5, ticket_state="done")
    monkeypatch.setattr(work, "REPO", "moi/nvoa")                 # faute de frappe, le temps d'un message
    _confier(main, made)                                          # message ordinaire, sans ticket
    assert "ticket_repo" not in main.memory.get_meta(cid)
    monkeypatch.setattr(work, "REPO", "moi/nova")
    assert _sessions(5) == [cid]


def test_rattachement_rate_ne_bloque_rien(nova, monkeypatch):
    main, _calls, made = nova

    def boom(repo):
        raise RuntimeError("database is locked")
    monkeypatch.setattr(main.memory, "assign_ticket_repo", boom)
    cid = _confier(main, made, ticket=4)
    assert _sessions(4) == [cid]


def test_restauration_rattache_les_sessions_de_la_copie(nova, monkeypatch):
    main, _calls, made = nova
    assert _sessions(99) == []                                    # rattachement déjà fait dans ce processus
    cid = main.memory.ensure_conversation(None, "Ticket 6")       # session revenue d'une vieille copie
    made.append(cid)
    main.memory.set_meta(cid, ticket=6)
    work.sessions_restored(main.memory)
    assert main.memory.get_meta(cid)["ticket_repo"] == "moi/nova"


def test_rubrique_autres_depots(nova, monkeypatch):
    main, _calls, made = nova

    def ailleurs(n):
        return [(s["conversation_id"], s["repo"]) for s in
                _client().get(f"/api/tickets/{n}/sessions?elsewhere=true").json()]
    ancienne = _confier(main, made, ticket=12)
    assert ailleurs(12) == []
    monkeypatch.setattr(work, "REPO", "autre/depot")
    nouvelle = _confier(main, made, ticket=12)
    # Jamais mêlées : la fiche garde les siennes, l'ancienne est à part, avec son dépôt.
    assert _sessions(12) == [nouvelle] and ailleurs(12) == [(ancienne, "moi/nova")]
    assert ailleurs(13) == []
    monkeypatch.setattr(work, "REPO", "")
    assert ailleurs(12) == []
