"""Mode « Privé » : modèle sans filtre du PC, sans aucun outil, jamais envoyé ailleurs (ni cloud, ni Mac)."""

import asyncio
from types import SimpleNamespace

import pytest

from backend import agent as agent_mod
from backend import llm, setup
from backend.agent import Agent
from backend.config import settings
from backend.llm import ChatChunk, EngineError
from backend.memory import MemoryStore
from backend.router import Mode, Router, short_model_name

PRIVATE = "hf.co/auteur/modele-prive-GGUF:Q4_K_M"


def _settings(private: str = PRIVATE, pc: bool = True):
    s = settings.model_copy(deep=True)
    s.desktop.tailscale_ip = "pc.test" if pc else ""
    s.desktop.private_model = private
    s.desktop.label = "Tour de jeu"
    s.mac.base_url = "http://mac.test:11434"
    return s


async def _noop(*_a, **_k):
    return None


def _agent(tmp_path, s) -> Agent:
    router = Router(s, _noop)
    memory = MemoryStore(tmp_path / "m.sqlite3", tmp_path, "http://127.0.0.1:1", "x")
    broker = SimpleNamespace(broadcast=_noop, ask=_noop)
    return Agent(s, router, memory, broker)


@pytest.fixture
def world(monkeypatch):
    """PC et Mac simulés : `online` dit qui répond, `calls` garde chaque requête de chat (moteur, outils)."""
    state = SimpleNamespace(online={"pc.test": True, "mac.test": True}, calls=[], fail=None)

    async def ping(url, _timeout):
        up = any(host in url and on for host, on in state.online.items())
        return (True, 3.0, [], None) if up else (False, None, [], "ConnectError")

    async def stream_chat(engine, messages, tools=None, **_k):
        state.calls.append(SimpleNamespace(engine=engine, messages=messages, tools=tools))
        if state.fail:
            raise state.fail
        yield ChatChunk(content="Réponse privée.", done=True, eval_count=10, eval_duration_ns=10**8)

    monkeypatch.setattr(llm, "ping", ping)
    monkeypatch.setattr(llm, "stream_chat", stream_chat)
    # Agent d'alimentation du PC (Windows allumé) : muet par défaut, comme un PC en veille.
    state.power = False

    async def power_agent_alive(_self, force=False):
        return state.power
    monkeypatch.setattr(Router, "power_agent_alive", power_agent_alive)

    # Aucune IA cloud ne doit jamais être appelée en mode Privé.
    async def interdit(*_a, **_k):
        raise AssertionError("délégation cloud en mode Privé")

    for name in ("_run_claude", "_run_gemini", "_run_cli_ai"):
        monkeypatch.setattr(Agent, name, interdit)
    return state


def _turn(agent: Agent, text: str) -> list[dict]:
    events: list[dict] = []

    async def send(ev):
        events.append(ev)

    asyncio.run(agent.handle(text, None, Mode.PRIVE, send))
    return events


def _done(events: list[dict]) -> dict:
    return next(e for e in events if e["type"] == "done")


def _text(events: list[dict]) -> str:
    return "".join(e["text"] for e in events if e["type"] == "token")


def test_nom_court_du_modele():
    assert short_model_name(PRIVATE) == "modele-prive"
    assert short_model_name("gemma4:26b") == "gemma4:26b"


def test_prive_va_au_modele_prive_sans_outils(tmp_path, world):
    agent = _agent(tmp_path, _settings())
    events = _turn(agent, "Raconte-moi une histoire.")
    assert len(world.calls) == 1
    call = world.calls[0]
    assert call.engine.model == PRIVATE and call.engine.key == "desktop"
    assert call.tools is None
    system = call.messages[0]["content"]
    assert call.messages[0]["role"] == "system" and "aucun outil" in system
    assert "delegate_to_claude_code" not in system and "todo_add" not in system
    assert all("tool_calls" not in m and m["role"] != "tool" for m in call.messages)
    done = _done(events)
    assert done["engine"] == "Privé · modele-prive" and done["model"] == PRIVATE
    assert _text(events) == "Réponse privée."


def test_historique_garde_comme_les_autres_tours_locaux(tmp_path, world):
    agent = _agent(tmp_path, _settings())
    events: list[dict] = []

    async def send(ev):
        events.append(ev)

    async def deux_tours():
        cid = await agent.handle("Premier message.", None, Mode.PRIVE, send)
        await agent.handle("Second message.", cid, Mode.PRIVE, send)

    asyncio.run(deux_tours())
    contents = [m["content"] for m in world.calls[1].messages]
    assert "Premier message." in contents and "Réponse privée." in contents and contents[-1] == "Second message."


def test_prive_refuse_sans_modele_prive(tmp_path, world):
    s = _settings(private="")
    agent = _agent(tmp_path, s)
    assert not agent.router.mode_available(Mode.PRIVE)
    events = _turn(agent, "Bonjour")
    assert world.calls == []
    assert "pas configuré" in _text(events) and _done(events)["engine"] == "Privé"
    # Sans PC non plus : le mode n'existe pas, et un mode par défaut « prive » retombe en Auto.
    s = _settings(pc=False)
    s.router.default_mode = "prive"
    router = Router(s, _noop)
    assert not router.mode_available(Mode.PRIVE) and router.mode == Mode.AUTO
    status = asyncio.run(router.status_payload())
    assert status["nodes"]["desktop"]["private_model"] == ""


def test_api_mode_refuse_prive_sans_modele():
    from starlette.testclient import TestClient

    from backend.main import app

    client = TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    r = client.post("/api/mode", json={"mode": "prive"})
    assert r.status_code == 400 and "Privé" in r.json()["detail"]


def test_pc_hors_ligne_jamais_de_bascule(tmp_path, world):
    world.online["pc.test"] = False   # le Mac répond, lui : il ne doit pas servir de secours
    agent = _agent(tmp_path, _settings())
    events = _turn(agent, "Raconte-moi une histoire.")
    assert world.calls == []
    text = _text(events)
    assert "Tour de jeu est en veille ou injoignable" in text and "rien n'a été envoyé" in text
    assert "\u2014" not in text
    assert _done(events)["offer_wake"] is True
    assert any(e["type"] == "desktop_offline" for e in events)


def test_pc_lent_pas_en_veille_ne_propose_pas_le_reveil(tmp_path, world):
    """Un premier jeton trop lent marque le PC hors ligne en cache : le tour suivant le sonde vraiment."""
    agent = _agent(tmp_path, _settings())
    agent.router.mark_offline("desktop", "délai dépassé")
    events = _turn(agent, "Raconte-moi une histoire.")
    assert len(world.calls) == 1 and world.calls[0].engine.model == PRIVATE
    assert not _done(events).get("offer_wake")


def test_pc_allume_sans_ollama_ne_propose_pas_le_reveil(tmp_path, world):
    world.online["pc.test"] = False
    world.power = True
    agent = _agent(tmp_path, _settings())
    events = _turn(agent, "Raconte-moi une histoire.")
    assert world.calls == [] and "allumé" in _text(events) and not _done(events).get("offer_wake")
    assert not any(e["type"] == "desktop_offline" for e in events)


def test_panne_pc_allume_sans_offre_de_reveil(tmp_path, world):
    world.fail = EngineError("délai dépassé")
    agent = _agent(tmp_path, _settings())
    events = _turn(agent, "Raconte-moi une histoire.")
    assert _done(events)["offer_wake"] is False


def test_conversation_marquee_privee(tmp_path, world):
    agent = _agent(tmp_path, _settings())
    events: list[dict] = []

    async def send(ev):
        events.append(ev)

    cid = asyncio.run(agent.handle("Bonjour", None, Mode.PRIVE, send))
    assert agent.memory.get_meta(cid)["private"] is True


def test_panne_en_cours_de_reponse_sans_bascule(tmp_path, world):
    world.fail = EngineError("délai dépassé")
    agent = _agent(tmp_path, _settings())
    events = _turn(agent, "Raconte-moi une histoire.")
    assert len(world.calls) == 1 and world.calls[0].engine.model == PRIVATE   # ni le Mac ni le cloud ensuite
    assert "Rien n'a été envoyé à un autre moteur" in _text(events)


@pytest.mark.parametrize("text", [
    "@claude refactor le projet ~/Code/app",
    "demande à gemini une étude de marché",
    "@codex corrige le bug",
    "regarde https://exemple.test et résume",
    "mon mot de passe bancaire est dans mes notes",
])
def test_ia_nommee_ou_intention_cloud_reste_privee(tmp_path, world, text):
    agent = _agent(tmp_path, _settings())
    events = _turn(agent, text)
    assert len(world.calls) == 1 and world.calls[0].engine.model == PRIVATE and world.calls[0].tools is None
    assert world.calls[0].messages[-1]["content"] == text
    assert _done(events)["engine"].startswith("Privé")


def test_reponse_a_une_question_d_ia_reste_privee(tmp_path, world):
    """Le tour d'avant attendait Claude : en Auto la réponse lui reviendrait, en Privé jamais."""
    agent = _agent(tmp_path, _settings())
    cid = agent.memory.ensure_conversation(None, "x")
    agent.memory.set_meta(cid, awaiting_ai="claude")
    events: list[dict] = []

    async def send(ev):
        events.append(ev)

    asyncio.run(agent.handle("oui, pousse", cid, Mode.PRIVE, send))
    assert len(world.calls) == 1 and world.calls[0].engine.model == PRIVATE


def test_reveil_du_pc_seule_regle_locale(tmp_path, world, monkeypatch):
    world.online["pc.test"] = False
    agent = _agent(tmp_path, _settings())
    asked: list[str] = []

    async def prefilter(text, allow_sleep=True):
        asked.append(text)
        return agent_mod.RuleHit("Je réveille Tour de jeu.")

    monkeypatch.setattr(agent_mod, "prefilter", prefilter)
    assert _text(_turn(agent, "réveille le PC")) == "Je réveille Tour de jeu."
    _turn(agent, "quelle heure est-il")   # autre règle locale : pas en mode Privé
    assert asked == ["réveille le PC"] and world.calls == []


def test_pas_de_prechauffage_avec_les_outils(tmp_path, world):
    agent = _agent(tmp_path, _settings())
    assert asyncio.run(agent.prime(Mode.PRIVE)) is None


def test_assistant_ecrit_le_modele_prive():
    desk = {"enabled": True, "tailscale_ip": "100.101.102.103", "private_model": PRIVATE}
    out = setup.build_local(setup.SetupBody(ai="local", desktop=desk), current_mode="prive")
    assert out["desktop"]["private_model"] == PRIVATE and out["router"]["default_mode"] == "prive"
    # Champ absent (ancien client) : inchangé ; vide : retiré, et le mode Privé n'est plus gardé.
    out = setup.build_local(setup.SetupBody(ai="local", desktop={**desk, "private_model": None}))
    assert "private_model" not in out["desktop"]
    out = setup.build_local(setup.SetupBody(ai="local", desktop={**desk, "private_model": ""}), current_mode="prive")
    assert out["desktop"]["private_model"] == "" and out["router"]["default_mode"] == "mac_only"
    with pytest.raises(ValueError):
        setup.build_local(setup.SetupBody(ai="local", desktop={**desk, "private_model": "a b; rm"}))


def _turn_mode(agent: Agent, text: str, mode: Mode) -> list[dict]:
    events: list[dict] = []

    async def send(ev):
        events.append(ev)

    asyncio.run(agent.handle(text, None, mode, send))
    return events


def test_mode_pc_gpu_pc_en_veille_propose_le_reveil(tmp_path, world):
    world.online["pc.test"] = False
    events = _turn_mode(_agent(tmp_path, _settings()), "Bonjour", Mode.PC_FIXE)
    assert world.calls == []
    assert "Tour de jeu ne répond pas (éteint ou en veille)" in _text(events) and _done(events)["offer_wake"] is True


def test_mode_pc_gpu_pc_allume_sans_ia_ne_propose_pas_le_reveil(tmp_path, world):
    world.online["pc.test"] = False
    world.power = True   # Windows allumé (en jeu), Ollama arrêté
    events = _turn_mode(_agent(tmp_path, _settings()), "Bonjour", Mode.PC_FIXE)
    assert "allumé mais son IA ne répond pas" in _text(events)
    assert not _done(events).get("offer_wake")
