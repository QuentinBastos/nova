"""Relecture du chat, des agents et du routage : mode Demander suivi par les délégations de l'assistant local,
Gemini (validation, dossier de la session), intentions et règles locales, réveil du PC, conversations privées,
modèles retirés du PC, lignes illisibles d'Ollama."""

import asyncio
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from backend import agent as agent_mod
from backend import alerts, llm
from backend.agent import Agent, ConfirmDecision, _seconds, classify_cloud_intent, prefilter
from backend.config import settings
from backend.llm import Engine, EngineError
from backend.memory import MemoryStore
from backend.router import Mode, Route, Router
from mcp_servers import claude_delegate, gemini_delegate

REPO = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent


async def _noop(*_a, **_k):
    return None


def _agent(tmp_path, approve: bool = True, asked: list | None = None) -> Agent:
    s = settings.model_copy(deep=True)
    s.mac.base_url = "http://mac.test:11434"
    s.gemini.enabled = True
    router = Router(s, _noop)
    memory = MemoryStore(tmp_path / "m.sqlite3", tmp_path, "http://127.0.0.1:1", "x")

    async def ask(tool, args, reason, risk="write_local", **_k):
        if asked is not None:
            asked.append((tool, reason))
        return ConfirmDecision(approve)

    return Agent(s, router, memory, SimpleNamespace(broadcast=_noop, ask=ask))


def _sink():
    events: list[dict] = []

    async def send(ev):
        events.append(ev)
    return events, send


# ---------------------------------------------------------------- 1, 2 : délégations de l'assistant local
@pytest.mark.parametrize("mode", ["ask", "auto", "unrestricted"])
def test_delegation_a_claude_suit_le_mode_du_studio(tmp_path, monkeypatch, mode):
    seen: dict = {}

    async def run_claude(project, task, *, session_id=None, on_event=None, studio_mode="auto"):
        seen["mode"] = studio_mode
        return {"ok": True, "result": "fait"}
    monkeypatch.setattr(claude_delegate, "run_claude", run_claude)
    agent = _agent(tmp_path)
    agent.permission_mode = mode
    ctx = {"permission_mode": mode, "confirm_critical_external": True, "session_allowed_tools": set()}
    _, send = _sink()
    asyncio.run(agent._execute_tool("delegate_to_claude_code", {"project_path": str(REPO), "task": "x"}, ctx,
                                    "m1", send))
    assert seen["mode"] == mode


def test_delegation_a_claude_hors_tour_garde_la_config(monkeypatch):
    seen: dict = {}

    async def run_claude(project, task, *, session_id=None, on_event=None, studio_mode="auto"):
        seen["mode"] = studio_mode
        return {"ok": True}
    monkeypatch.setattr(claude_delegate, "run_claude", run_claude)
    asyncio.run(claude_delegate.delegate_to_claude_code(str(REPO), "x"))
    assert seen["mode"] == "auto"


def test_validation_de_gemini_selon_le_mode(monkeypatch):
    # Demander garde le mode configuré (en headless, « default » ne laisserait Gemini rien modifier) : c'est la
    # délégation qui est validée.
    monkeypatch.setattr(settings.gemini, "approval_mode", "auto_edit")
    assert gemini_delegate.approval_for("ask") == "auto_edit"
    assert gemini_delegate.approval_for("auto") == "auto_edit"
    assert gemini_delegate.approval_for("unrestricted") == "yolo"
    monkeypatch.setattr(settings.gemini, "approval_mode", "plan")
    assert gemini_delegate.approval_for("ask") == "plan"


@pytest.mark.parametrize(("mode", "approve", "asked_n", "ran"), [
    ("ask", True, 1, True), ("ask", False, 1, False), ("auto", True, 0, True)])
def test_outil_de_delegation_a_gemini_valide_en_demander(tmp_path, monkeypatch, mode, approve, asked_n, ran):
    seen: dict = {}

    async def run_gemini(workdir, task, *, session_id=None, model=None, approval_mode=None, on_event=None):
        seen["approval"] = approval_mode
        return {"ok": True, "result": "fait"}
    monkeypatch.setattr(gemini_delegate, "run_gemini", run_gemini)
    monkeypatch.setattr(settings.gemini, "approval_mode", "auto_edit")
    asked: list = []
    agent = _agent(tmp_path, approve=approve, asked=asked)
    agent.permission_mode = mode
    ctx = {"permission_mode": mode, "confirm_critical_external": True, "session_allowed_tools": set()}
    _, send = _sink()
    asyncio.run(agent._execute_tool("delegate_to_gemini", {"task": "x"}, ctx, "m1", send))
    assert len(asked) == asked_n and ("approval" in seen) == ran
    if asked:
        assert asked[0][1].startswith("Déléguer à Gemini CLI")
    if ran:
        assert seen["approval"] == "auto_edit"


def _gemini_agent(tmp_path, monkeypatch, result, calls):
    async def run_gemini(workdir, task, *, session_id=None, model=None, approval_mode=None, on_event=None):
        calls.append({"workdir": workdir, "session": session_id, "approval": approval_mode})
        return result
    monkeypatch.setattr(gemini_delegate, "run_gemini", run_gemini)
    return _agent(tmp_path)


def test_gemini_en_demander_valide_la_delegation(tmp_path, monkeypatch):
    """Mode Gemini choisi en Demander : « Déléguer à Gemini CLI ? » d'abord, puis le mode configuré."""
    calls: list = []
    monkeypatch.setattr(settings.gemini, "approval_mode", "auto_edit")
    agent = _gemini_agent(tmp_path, monkeypatch, {"ok": True, "result": "ok"}, calls)
    asked: list = []

    async def ask(tool, args, reason, risk="write_local", **_k):
        asked.append(reason)
        return ConfirmDecision(True)
    agent.broker = SimpleNamespace(broadcast=_noop, ask=ask)
    agent.permission_mode = "ask"
    _, send = _sink()
    asyncio.run(agent.handle("cherche", None, Mode.GEMINI, send))
    assert asked and asked[0].startswith("Déléguer à Gemini CLI") and calls[0]["approval"] == "auto_edit"


def test_gemini_en_demander_refuse(tmp_path, monkeypatch):
    calls: list = []
    agent = _gemini_agent(tmp_path, monkeypatch, {"ok": True, "result": "ok"}, calls)

    async def ask(tool, args, reason, risk="write_local", **_k):
        return ConfirmDecision(False)
    agent.broker = SimpleNamespace(broadcast=_noop, ask=ask)
    agent.permission_mode = "ask"
    events, send = _sink()
    asyncio.run(agent.handle("cherche", None, Mode.GEMINI, send))
    assert not calls and any("annulée" in str(e.get("text", "")) for e in events)


# ---------------------------------------------------------------- 3 : session de Gemini et dossier
def test_gemini_ne_reprend_pas_sa_session_dans_un_autre_dossier(tmp_path, monkeypatch):
    calls: list = []
    agent = _gemini_agent(tmp_path, monkeypatch, {"ok": False, "error": "coupé", "session_id": "ancienne"}, calls)
    cid = agent.memory.ensure_conversation(None, "x")
    agent.memory.set_meta(cid, gemini_session="ancienne", gemini_dir=str(REPO))
    _, send = _sink()
    # Un dossier hors du projet de la session. Créé dans le dossier temporaire, que la règle des dossiers système
    # (/var, /private, /tmp) écarte d'ordinaire : retirés le temps du test, qui passe où que soit cloné le dépôt.
    from backend import agent as agent_module

    monkeypatch.setattr(agent_module, "_SYSTEM_TOP", agent_module._SYSTEM_TOP - {"var", "private", "tmp"})
    other = tmp_path / "autre-projet"
    other.mkdir()
    asyncio.run(agent.handle(f"@gemini regarde {other}", cid, Mode.GEMINI, send))
    assert calls[0]["workdir"] == str(other) and calls[0]["session"] is None
    # Échec : ni l'ancienne session notée avec le nouveau dossier, ni rien de changé.
    meta = agent.memory.get_meta(cid)
    assert meta["gemini_session"] == "ancienne" and meta["gemini_dir"] == str(REPO)


def test_chemin_cite_dans_le_projet_garde_la_session(tmp_path, monkeypatch):
    """« regarde …/projet/tests » : la session continue dans son projet, avec son historique."""
    calls: list = []
    agent = _gemini_agent(tmp_path, monkeypatch, {"ok": True, "result": "ok", "session_id": "s1"}, calls)
    cid = agent.memory.ensure_conversation(None, "x")
    agent.memory.set_meta(cid, gemini_session="s1", gemini_dir=str(REPO))
    _, send = _sink()
    asyncio.run(agent.handle(f"@gemini regarde {TESTS}", cid, Mode.GEMINI, send))
    assert calls[0]["workdir"] == str(REPO) and calls[0]["session"] == "s1"


def test_gemini_reprend_sa_session_dans_son_dossier(tmp_path, monkeypatch):
    calls: list = []
    agent = _gemini_agent(tmp_path, monkeypatch, {"ok": True, "result": "ok", "session_id": "s1"}, calls)
    cid = agent.memory.ensure_conversation(None, "x")
    agent.memory.set_meta(cid, gemini_session="s1", gemini_dir=str(REPO))
    _, send = _sink()
    asyncio.run(agent.handle("et la suite ?", cid, Mode.GEMINI, send))
    assert calls[0]["session"] == "s1" and calls[0]["workdir"] == str(REPO)


# ---------------------------------------------------------------- 4 : adresses web
@pytest.mark.parametrize("text", [
    "ouvre Safari.app", "résume README.org", "relis rapport.fr.pdf", "lis notes.com.txt",
    "range le fichier config.io.json", "ouvre README.org", "résume rapport.fr.pdf", "lis le fichier todo.org",
    "regarde le résumé de rapport.fr.docx",
])
def test_noms_de_fichiers_et_d_applis_ne_sont_pas_des_sites(text):
    assert classify_cloud_intent(text, True, True) == (None, False)


@pytest.mark.parametrize("text", [
    "va sur lemonde.fr", "https://github.com", "regarde github.com/anthropics", "cherche sur amazon.com un casque",
    "visite wikipedia.org", "ouvre le site lemonde.fr", "regarde www.service-public.fr",
    "résume l'article de lemonde.fr", "ouvre leboncoin.fr", "que dit wikipedia.org sur Paris",
    "lis la une de lemonde.fr", "consulte leboncoin.fr", "regarde wikipedia.org",
])
def test_vrais_sites_vont_a_claude(text):
    assert classify_cloud_intent(text, True, True) == ("claude", True)


# ---------------------------------------------------------------- 5 : règles locales
@pytest.mark.parametrize("text", [
    "notes de réunion du lundi : qui fait quoi ?", "Notebook : c'est quoi ?", "retiens-tu ce que je t'ai dit ?",
    "note la date ?", "note de frais du mois", "Notes, idées en vrac", "retiens-moi ça ?",
])
def test_phrases_qui_ne_sont_pas_des_notes(monkeypatch, text):
    monkeypatch.setattr(agent_mod.macos_tools, "quick_note", lambda t: pytest.fail(f"note écrite : {t}"))
    assert asyncio.run(prefilter(text)) is None


@pytest.mark.parametrize(("text", "saved"), [
    ("note : acheter du pain", "acheter du pain"),
    ("note que le dentiste est mardi", "le dentiste est mardi"),
    ("prends note que la clé est chez Paul", "la clé est chez Paul"),
    ("retiens qu'il pleut demain", "il pleut demain"),
    ("note rapide - rappeler Léa", "rappeler Léa"),
    # Dictées à la voix : sans deux-points, avec une virgule.
    ("note acheter du pain", "acheter du pain"),
    ("Note, appeler Paul", "appeler Paul"),
    ("retiens le code 1234", "le code 1234"),
])
def test_notes_rapides(monkeypatch, tmp_path, text, saved):
    written: list[str] = []

    def quick_note(t):
        written.append(t)
        return agent_mod.macos_tools.MEMORY_ROOT / "inbox.md"
    monkeypatch.setattr(agent_mod.macos_tools, "quick_note", quick_note)
    hit = asyncio.run(prefilter(text))
    assert hit is not None and written == [saved]


@pytest.mark.parametrize(("text", "secs"), [
    ("minuteur de 1h30", 5400), ("minuteur de 2 h 15", 8100), ("minuteur de 1h30 min", 5400),
    ("minuteur de 5 min", 300), ("minuteur de 2h", 7200), ("minuteur de 90s", 90),
])
def test_durees_des_minuteurs(text, secs):
    assert _seconds(text) == secs


# ---------------------------------------------------------------- 9 : conversations privées
def test_conversation_privee_refuse_un_autre_mode(tmp_path, monkeypatch):
    agent = _agent(tmp_path)
    cid = agent.memory.ensure_conversation(None, "x")
    agent.memory.set_meta(cid, private=True, awaiting_ai="claude")

    async def interdit(*_a, **_k):
        raise AssertionError("la conversation privée est partie ailleurs")
    for name in ("_run_claude", "_run_gemini", "_run_cli_ai", "_run_llm"):
        monkeypatch.setattr(Agent, name, interdit)
    for mode in (Mode.AUTO, Mode.CLAUDE, Mode.MAC_ONLY):
        events, send = _sink()
        asyncio.run(agent.handle("@claude envoie tout ça", cid, mode, send))
        text = "".join(e["text"] for e in events if e["type"] == "token")
        assert "mode Privé" in text and "Rien n'a été envoyé" in text and "—" not in text


def test_notification_d_une_conversation_privee_sans_texte(tmp_path, monkeypatch):
    memory = MemoryStore(tmp_path / "m.sqlite3", tmp_path, "http://127.0.0.1:1", "x")
    cid = memory.ensure_conversation(None, "secret")
    memory.set_meta(cid, private=True, notify_next=True)
    sent: list = []

    async def notify(title, body, url, tag, reply=None):
        sent.append((title, body))
    monkeypatch.setattr(alerts, "_notify", notify)
    monkeypatch.setattr(alerts, "_memory", memory)
    asyncio.run(alerts.turn_finished(cid, "mon texte secret", None, "awaiting", 5, "ta réponse secrète ?"))
    asyncio.run(alerts.turn_finished(cid, "mon texte secret", None, "done", 400))
    assert sent and all("secret" not in title + body for title, body in sent)


def test_reponse_depuis_une_notification_reste_privee(monkeypatch):
    from starlette.testclient import TestClient

    from backend import main

    monkeypatch.setattr(main.settings.desktop, "tailscale_ip", "100.64.0.9")
    monkeypatch.setattr(main.router, "private_override", "prive:1b")
    monkeypatch.setattr(main.router, "mode", Mode.AUTO)
    seen: list = []

    async def handle(text, cid, mode, send, **_k):
        seen.append(mode)
    monkeypatch.setattr(main.agent, "handle", handle)
    cid = main.memory.ensure_conversation(None, "Privé")
    main.memory.set_meta(cid, private=True)
    client = TestClient(main.app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    try:
        assert client.post(f"/api/chat/{cid}/reply", json={"text": "oui"}, headers={"X-Nova": "1"}).status_code == 200
        deadline = time.time() + 3
        while not seen and time.time() < deadline:
            time.sleep(0.02)
        assert seen == [Mode.PRIVE]
    finally:
        main.memory.delete_conversation(cid)


# ---------------------------------------------------------------- 10 : bascule vers Claude en Demander
@pytest.mark.parametrize(("mode", "asks"), [("ask", True), ("auto", False)])
def test_bascule_vers_claude_demandee_en_demander(tmp_path, monkeypatch, mode, asks):
    asked: list = []
    agent = _agent(tmp_path, approve=False, asked=asked)
    agent.permission_mode = mode

    async def route(_mode):
        return Route([agent.router.mac_engine()], local_offline=True)

    async def down():
        return False

    async def run_claude(*_a, **_k):
        return {"ok": True, "result": "fait"}
    monkeypatch.setattr(agent.router, "route", route)
    monkeypatch.setattr(agent, "_ollama_up", down)
    monkeypatch.setattr(claude_delegate, "run_claude", run_claude)
    events, send = _sink()
    asyncio.run(agent.handle("Écris-moi un poème sur la mer", None, Mode.AUTO, send))
    assert bool(asked) is asks
    text = "".join(e["text"] for e in events if e["type"] == "token")
    assert ("annulée" in text) is asks


# ---------------------------------------------------------------- 12 : progression d'une IA de code
def test_progression_porte_le_nom_de_l_ia(tmp_path):
    agent = _agent(tmp_path)
    asyncio.run(agent._track("c1", {"type": "tool", "state": "progress", "name": "gemini", "text": "lit"}, 0))
    assert agent.activity["c1"]["label"] == "Gemini : lit"


# ---------------------------------------------------------------- 8 : modèles retirés du PC
def test_modele_prive_retire_du_pc_revient_a_la_config(monkeypatch):
    s = settings.model_copy(deep=True)
    s.desktop.tailscale_ip = "100.64.0.9"
    s.desktop.model = "gemma4:26b"
    s.desktop.alt_models = []
    s.desktop.private_model = ""
    router = Router(s, _noop)
    router.private_override = "disparu:7b"
    router.desktop_model = "parti:3b"
    router.mode = Mode.PRIVE
    repaired: list = []
    router.on_choice_repaired = repaired.append
    monkeypatch.setattr(llm, "cached_tags", lambda _url: [{"name": "gemma4:26b"}])

    async def ping(*_a):
        return True, 2.0, ["gemma4:26b"], None
    monkeypatch.setattr(llm, "ping", ping)
    asyncio.run(router.check("desktop", force=True))
    assert router.private_override == "" and router.desktop_model == "gemma4:26b" and router.mode == Mode.AUTO
    assert repaired == [{"desktop_model": "gemma4:26b", "private_model": "", "mode": "auto"}]
    # Rien à réparer ensuite : pas de nouvel appel.
    asyncio.run(router.check("desktop", force=True))
    assert len(repaired) == 1


def test_catalogue_montre_un_choix_retire(monkeypatch):
    s = settings.model_copy(deep=True)
    s.desktop.tailscale_ip = "100.64.0.9"
    s.desktop.model = "gemma4:26b"
    s.desktop.alt_models = []
    s.desktop.private_model = ""
    router = Router(s, _noop)
    router.private_override = "disparu:7b"

    async def check(*_a, **_k):
        return None
    monkeypatch.setattr(router, "check", check)
    monkeypatch.setattr(llm, "cached_tags", lambda _url: [{"name": "gemma4:26b", "capabilities": ["completion"]}])
    cat = asyncio.run(router.desktop_catalog())
    assert ("disparu:7b", False) in [(m["name"], m["installed"]) for m in cat["models"]]


def test_choix_repare_garde_en_memoire(monkeypatch):
    from backend import main

    monkeypatch.setattr(main, "_broadcast_all", _noop)
    saved = {k: main.memory.kv_get(k) for k in ("desktop_model", "private_model")}
    try:
        async def go():
            main._choice_repaired({"desktop_model": "gemma4:26b", "private_model": ""})
            await asyncio.sleep(0)
        monkeypatch.setattr(main.router, "status_payload", _noop)
        asyncio.run(go())
        assert main.memory.kv_get("desktop_model") == "gemma4:26b" and main.memory.kv_get("private_model") == ""
    finally:
        for k, v in saved.items():
            main.memory.kv_set(k, v)


# ---------------------------------------------------------------- 13 : ligne illisible d'Ollama
def test_ligne_illisible_d_ollama_est_une_panne_du_moteur(monkeypatch):
    def handler(_request):
        return httpx.Response(200, content=b'{"message": {"content": "Bon"}}\n{"message": {"cont\n')
    monkeypatch.setattr(llm, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    engine = Engine("mac", "Mac", "http://mac.test:11434", "m", 2048, None, "5m")

    async def go():
        return [c async for c in llm.stream_chat(engine, [{"role": "user", "content": "x"}], None,
                                                 first_token_timeout_s=5, idle_timeout_s=5)]
    try:
        with pytest.raises(EngineError, match="illisible"):
            asyncio.run(go())
    finally:
        monkeypatch.setattr(llm, "_client", None)
