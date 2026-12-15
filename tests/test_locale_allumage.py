"""Mode Locale avec l'IA de la machine maison coupée : Nova l'allume au lieu d'échouer, ou dit quoi faire."""

import asyncio
from types import SimpleNamespace

import pytest

from backend import llm, services
from backend.agent import Agent
from backend.config import settings
from backend.llm import ChatChunk
from backend.memory import MemoryStore
from backend.router import Mode, Router


def _agent(tmp_path, base_url="http://127.0.0.1:11434"):
    s = settings.model_copy(deep=True)
    s.mac.base_url = base_url
    s.mac.label = "Mac test"
    s.desktop.tailscale_ip = ""
    seen: list[dict] = []

    async def broadcast(ev):
        seen.append(ev)

    router = Router(s, broadcast)
    memory = MemoryStore(tmp_path / "m.sqlite3", tmp_path, "http://127.0.0.1:1", "x")

    async def _noop(*_a, **_k):
        return None

    agent = Agent(s, router, memory, SimpleNamespace(broadcast=_noop, ask=_noop))
    agent.broadcasts = seen
    return agent


@pytest.fixture
def world(monkeypatch):
    state = SimpleNamespace(up=False, started=[], start_ok=True, calls=0, up_after_start=True)

    async def ping(url, _timeout):
        return (True, 2.0, [], None) if state.up else (False, None, [], "ConnectError")

    async def stream_chat(engine, messages, tools=None, **_k):
        state.calls += 1
        yield ChatChunk(content="OK", done=True, eval_count=1, eval_duration_ns=10**8)

    async def set_group(group, enabled):
        state.started.append((group, enabled))
        if state.start_ok and state.up_after_start:
            state.up = True
        return {"ok": state.start_ok, "error": None if state.start_ok else "service non installé"}

    async def no_claude(*_a, **_k):
        raise AssertionError("le mode Locale ne passe jamais à Claude")

    monkeypatch.setattr(llm, "ping", ping)
    monkeypatch.setattr(llm, "stream_chat", stream_chat)
    monkeypatch.setattr(services, "set_group", set_group)
    monkeypatch.setattr(Agent, "_run_claude", no_claude)
    return state


def _turn(agent, wait_s=None):
    events: list[dict] = []

    async def send(ev):
        events.append(ev)

    async def run():
        if wait_s is not None:
            real = agent._start_local_ai
            agent._start_local_ai = lambda: real(wait_s=wait_s)
        await agent.handle("Bonjour", None, Mode.MAC_ONLY, send)

    asyncio.run(run())
    return events, "".join(e["text"] for e in events if e["type"] == "token")


def test_ia_coupee_est_allumee_puis_repond(tmp_path, world):
    agent = _agent(tmp_path)
    _events, text = _turn(agent)
    assert world.started == [("ollama", True)]
    assert text == "OK" and world.calls == 1
    assert any(e.get("type") == "notice" and "J'allume" in e["text"] for e in agent.broadcasts)


def test_ia_deja_allumee_rien_a_demarrer(tmp_path, world):
    world.up = True
    _, text = _turn(_agent(tmp_path))
    assert world.started == [] and text == "OK"


def test_allumage_impossible_message_clair(tmp_path, world):
    world.start_ok = False
    _, text = _turn(_agent(tmp_path))
    assert world.calls == 0
    assert "coupée" in text and "Réglages > Services" in text and "service non installé" in text
    assert "ConnectError" not in text


def test_ia_qui_ne_repond_pas_apres_allumage(tmp_path, world):
    world.up_after_start = False
    _, text = _turn(_agent(tmp_path), wait_s=0.01)
    assert world.calls == 0 and "ne répond toujours pas" in text


def test_ia_sur_une_autre_machine_pas_allumee(tmp_path, world):
    _, text = _turn(_agent(tmp_path, "http://192.168.1.20:11434"))
    assert world.started == [] and world.calls == 0
    assert "autre machine" in text
