"""Sessions des IA de code : liste (Claude Code, Gemini CLI), reprise dans Nova, limite d'utilisation, relais vers
l'autre IA, relance à l'heure dite. Tout se passe dans des dossiers de test, jamais dans les vrais profils."""

import asyncio
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from starlette.testclient import TestClient

from backend import ai_sessions

SID = "3e54c244-916b-4b5d-941a-21b6d1ecf41b"
OTHER = "aaaaaaaa-1111-2222-3333-444444444444"


def _write(path: Path, records: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    return path


@pytest.fixture
def profiles(tmp_path, monkeypatch):
    """Profil de Nova et profil de la machine, vides ; un projet qui existe."""
    nova, mac = tmp_path / "nova-claude", tmp_path / "home-claude"
    project = tmp_path / "projet"
    project.mkdir()
    monkeypatch.setattr(ai_sessions, "claude_profiles",
                        lambda: [("nova", "Nova", nova), ("mac", "Claude Code de la machine", mac)])
    monkeypatch.setattr(ai_sessions, "gemini_root", lambda: tmp_path / "gemini-tmp")
    ai_sessions._cache.clear()
    return SimpleNamespace(nova=nova, mac=mac, project=project, root=tmp_path)


def _claude_session(root: Path, project: Path, sid: str = SID, limited: bool = False) -> Path:
    folder = re.sub(r"[^A-Za-z0-9]", "-", str(project))   # comme Claude Code, sous Windows aussi
    recs = [
        {"type": "user", "cwd": str(project), "sessionId": sid,
         "message": {"role": "user", "content": "<command-name>/clear</command-name>"}},
        {"type": "user", "cwd": str(project), "sessionId": sid,
         "message": {"role": "user", "content": "Ajoute un bouton Exporter"}},
        {"type": "ai-title", "aiTitle": "Bouton Exporter", "sessionId": sid},
        {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Edit", "input": {"file_path": f"{project}/app.py"}},
            {"type": "text", "text": "J'ai ajouté le bouton, il reste les tests."}]}},
    ]
    if limited:
        recs.append({"type": "assistant", "apiError": "usage_limit_reached", "isApiErrorMessage": True,
                     "quotaLimits": {"status": "rejected", "resetsAt": 1796950200},
                     "message": {"content": [{"type": "text",
                                              "text": "You've hit your 5-hour limit · resets 7:40pm (Europe/Paris)"}]}})
    return _write(root / "projects" / folder / f"{sid}.jsonl", recs)


# ---------------------------------------------------------------- limites
def test_heure_de_retour_lue_dans_le_message():
    now = datetime(2026, 12, 11, 15, 0, tzinfo=ZoneInfo("Europe/Paris")).timestamp()
    at = ai_sessions.parse_resets("You've hit your 5-hour limit · resets 7:40pm (Europe/Paris)", now)
    assert datetime.fromtimestamp(at, ZoneInfo("Europe/Paris")).strftime("%d %H:%M") == "11 19:40"
    # Heure déjà passée aujourd'hui : c'est demain.
    at = ai_sessions.parse_resets("resets 1:50am (Europe/Paris)", now)
    assert datetime.fromtimestamp(at, ZoneInfo("Europe/Paris")).strftime("%d %H:%M") == "12 01:50"
    assert ai_sessions.parse_resets("rien à voir") is None


def test_limite_reconnue():
    lim = ai_sessions.usage_limit("You've hit your session limit · resets 12:20pm (Europe/Paris)", 123.0)
    assert lim == {"provider": "claude", "message": "You've hit your session limit · resets 12:20pm (Europe/Paris)",
                   "resets_at": 123.0}
    assert ai_sessions.usage_limit("Erreur de syntaxe") is None
    assert ai_sessions.gemini_limit("429 RESOURCE_EXHAUSTED: Quota exceeded")["provider"] == "gemini"
    assert ai_sessions.find_resets_at({"x": [{"quotaLimits": {"status": "rejected", "resetsAt": 5}}]}) == 5.0
    assert ai_sessions.find_resets_at({"rate": {"status": "allowed", "resetsAt": 5}}) is None


# ---------------------------------------------------------------- liste
def test_liste_des_sessions_de_claude(profiles):
    _claude_session(profiles.mac, profiles.project, limited=True)
    _claude_session(profiles.nova, profiles.project, sid=OTHER)
    _write(profiles.nova / "projects" / "-ailleurs" / f"{OTHER[:-1]}5.jsonl",
           [{"type": "user", "cwd": "/dossier/disparu", "message": {"content": "x"}}])
    items = ai_sessions.list_claude()
    assert {s["id"] for s in items} == {SID, OTHER}   # le dossier disparu n'est pas proposé
    s = next(s for s in items if s["id"] == SID)
    assert s["profile"] == "mac" and s["title"] == "Bouton Exporter"
    assert s["first"] == "Ajoute un bouton Exporter"   # pas la commande /clear
    assert s["last"] == "J'ai ajouté le bouton, il reste les tests." and s["last_role"] == "assistant"
    assert s["limit"]["resets_at"] == 1796950200
    assert next(s for s in items if s["id"] == OTHER)["limit"] is None


def test_gros_fichier_lu_par_le_debut_et_la_fin(profiles, monkeypatch):
    monkeypatch.setattr(ai_sessions, "HEAD_BYTES", 2048)
    monkeypatch.setattr(ai_sessions, "TAIL_BYTES", 2048)
    path = _claude_session(profiles.nova, profiles.project)
    filler = [{"type": "assistant", "message": {"content": [{"type": "text", "text": "x" * 200}]}}] * 200
    end = {"type": "assistant", "message": {"content": [{"type": "text", "text": "Fin du travail."}]}}
    with path.open("a", encoding="utf-8") as f:
        f.write("\n".join(json.dumps(r) for r in [*filler, end]) + "\n")
    s = ai_sessions.list_claude()[0]
    assert s["first"] == "Ajoute un bouton Exporter" and s["last"] == "Fin du travail."


def test_sessions_de_gemini(profiles):
    chats = profiles.root / "gemini-tmp" / "projet"
    chats.mkdir(parents=True)
    (chats / ".project_root").write_text(str(profiles.project), encoding="utf-8")
    sid = "dd9e3629-28bd-4611-ad4b-d41ed93956fc"
    _write(chats / "chats" / f"session-2026-12-07T23-51-{sid[:8]}.jsonl", [
        {"sessionId": sid, "startTime": "2026-12-07T23:51:24Z", "kind": "main"},
        {"$set": {"messages": [{"type": "user", "content": [{"text": "<session_context>\nCLI"}]}]}},
        {"id": "1", "type": "user", "content": [{"text": "Résume le README"}]},
        {"id": "2", "type": "gemini", "content": "Le README décrit Nova."},
        {"id": "3", "type": "error", "content": "429 RESOURCE_EXHAUSTED: quota"},
    ])
    [s] = ai_sessions.list_gemini()
    assert s["id"] == sid and s["project"] == str(profiles.project) and s["first"] == "Résume le README"
    assert s["limit"]["provider"] == "gemini"
    assert ai_sessions.find_gemini(sid) == (chats / "chats" / f"session-2026-12-07T23-51-{sid[:8]}.jsonl",
                                            str(profiles.project))


# ---------------------------------------------------------------- reprise et relais
def test_session_de_la_machine_copiee_dans_le_profil_de_nova(profiles):
    original = _claude_session(profiles.mac, profiles.project)
    assert ai_sessions.adopt_claude(SID, "mac") == (SID, str(profiles.project))
    copy = profiles.nova / "projects" / original.parent.name / original.name
    assert copy.read_bytes() == original.read_bytes()
    assert ai_sessions.adopt_claude("../../etc", "mac") is None


def test_consigne_de_relais(profiles):
    _claude_session(profiles.nova, profiles.project, limited=True)
    prompt, project = ai_sessions.handoff_prompt("claude", SID)
    assert project == str(profiles.project)
    assert "limite d'utilisation atteinte" in prompt and "Ajoute un bouton Exporter" in prompt
    assert f"- {profiles.project}/app.py" in prompt and "[Claude] J'ai ajouté le bouton" in prompt
    assert "limite" not in ai_sessions.handoff_prompt("claude", SID, limited=False)[0]


# ---------------------------------------------------------------- dans Nova
def test_limite_gardee_et_dite_en_clair(tmp_path):
    from backend.agent import Agent
    from backend.memory import MemoryStore

    store = MemoryStore(tmp_path / "m.sqlite3", tmp_path, "http://127.0.0.1:1", "x")
    cid = store.create_conversation("x")
    fake = SimpleNamespace(memory=store, _available_ais=lambda: ["claude", "codex"], _copy_in=lambda _cid: None)
    resets = datetime.now().replace(hour=19, minute=40, second=0, microsecond=0).timestamp()
    text = Agent._limit_reached(fake, cid, {"provider": "claude", "message": "m", "resets_at": resets}, "tâche", "/p")
    assert "Claude a atteint sa limite d'utilisation." in text and "vers 19 h 40" in text
    assert "continuer tout de suite avec Codex" in text
    assert store.get_meta(cid)["limit"]["task"] == "tâche"


@pytest.fixture
def client(profiles, monkeypatch):
    from backend import main

    sent = []

    async def notify_now(*a):
        sent.append(a)

    monkeypatch.setattr(main.alerts, "notify_now", notify_now)
    c = TestClient(main.app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    c.sent = sent
    return c


def test_ouvrir_relayer_relancer(client, profiles, monkeypatch):
    from backend import main

    _claude_session(profiles.mac, profiles.project, limited=True)
    listed = client.get("/api/ai-sessions?provider=claude").json()
    assert listed[0]["conversation_id"] is None and listed[0]["limit"]
    r = client.post("/api/ai-sessions/open", json={"provider": "claude", "id": SID, "profile": "mac"}).json()
    cid = r["conversation_id"]
    assert r["mode"] == "claude"
    conv = client.get(f"/api/conversations/{cid}").json()
    assert conv["meta"]["claude_session"] == SID and conv["meta"]["limit"]["resets_at"] == 1796950200
    assert "compte Claude de Nova" in conv["messages"][0]["content"]
    # Une seconde ouverture retrouve la même conversation.
    assert client.post("/api/ai-sessions/open", json={"provider": "claude", "id": SID}).json()["conversation_id"] == cid
    assert client.get("/api/ai-sessions?provider=claude").json()[0]["conversation_id"] == cid

    h = client.post("/api/ai-sessions/handoff", json={"conversation_id": cid, "to": "codex"}).json()
    assert h["to"] == "codex" and "Ajoute un bouton Exporter" in h["prompt"]
    assert main.memory.get_meta(cid)["codex_dir"] == str(profiles.project)
    monkeypatch.setattr(main.agent, "_available_ais", lambda: ["claude"])
    assert client.post("/api/ai-sessions/handoff", json={"conversation_id": cid}).status_code == 409

    at = client.post("/api/ai-sessions/resume-later", json={"conversation_id": cid}).json()["resume_at"]
    assert at >= time.time()   # limite déjà levée : relance tout de suite (quelques secondes)
    assert client.get(f"/api/conversations/{cid}").json()["resume_at"] == at

    turns = []

    async def handle(text, conv_id, mode, send):
        turns.append((text, conv_id, mode))

    monkeypatch.setattr(main.agent, "handle", handle)

    async def due():
        await main._resume_due(now=at + 1)
        await asyncio.gather(*list(main._tasks))

    asyncio.run(due())
    assert turns == [(main._RESUME_TEXT, cid, main.Mode.CLAUDE)]
    assert client.get(f"/api/conversations/{cid}").json()["resume_at"] is None
    assert [s[0] for s in client.sent] == ["Claude reprend la session", "Claude a fini la session"]

    client.post("/api/ai-sessions/resume-later", json={"conversation_id": cid})
    assert client.post("/api/ai-sessions/resume-later",
                       json={"conversation_id": cid, "cancel": True}).json() == {"resume_at": None}
    assert main._resume_at(cid) is None
    main.memory.delete_conversation(cid)


def test_session_introuvable(client):
    r = client.post("/api/ai-sessions/open", json={"provider": "claude", "id": "ffffffff-0000"})
    assert r.status_code == 404
    assert client.get("/api/ai-sessions?provider=inconnue").status_code == 400


def test_relance_de_nouveau_limitee(client, monkeypatch):
    from backend import main

    cid = main.memory.create_conversation("x")
    main.memory.set_meta(cid, claude_session=SID, limit={"provider": "claude", "resets_at": None, "at": 1.0})

    async def handle(text, conv_id, mode, send):
        main.memory.set_meta(conv_id, limit={"provider": "claude", "resets_at": None, "at": time.time()})

    monkeypatch.setattr(main.agent, "handle", handle)
    client.post("/api/ai-sessions/resume-later", json={"conversation_id": cid})

    async def due():
        await main._resume_due(now=time.time() + 200)
        await asyncio.gather(*list(main._tasks))

    asyncio.run(due())
    assert client.sent[-1][0] == "Claude a de nouveau atteint sa limite sur la session"
    main.memory.delete_conversation(cid)


def test_session_reprise_listee_une_seule_fois(profiles):
    _claude_session(profiles.mac, profiles.project)
    ai_sessions.adopt_claude(SID, "mac")
    assert [(s["id"], s["profile"]) for s in ai_sessions.list_claude()] == [(SID, "nova")]


def _continue(path: Path, user: str, answer: str, later: float = 60) -> None:
    """Un tour de plus dans une session (à la main dans le terminal, ou par Nova), daté un peu plus tard."""
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "user", "message": {"role": "user", "content": user}}) + "\n")
        fh.write(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": answer}]}}) + "\n")
    t = path.stat().st_mtime + later
    os.utime(path, (t, t))


def test_liste_montre_l_original_continue_a_la_main(profiles):
    original = _claude_session(profiles.mac, profiles.project)
    ai_sessions.adopt_claude(SID, "mac")
    _continue(original, "Ajoute aussi un export CSV", "Export CSV ajouté.")
    items = ai_sessions.list_claude()
    assert [(s["id"], s["profile"]) for s in items] == [(SID, "nova")]   # toujours une seule ligne
    assert items[0]["last"] == "Export CSV ajouté." and items[0]["updated_at"] == original.stat().st_mtime
    assert items[0]["diverged"] is False


def test_copie_refaite_a_l_ouverture_et_a_la_reprise(client, profiles, monkeypatch):
    from backend import main
    from backend.router import Mode
    from mcp_servers import claude_delegate

    original = _claude_session(profiles.mac, profiles.project)
    copy = profiles.nova / "projects" / original.parent.name / original.name
    ai_sessions.adopt_claude(SID, "mac")
    # Suite tapée dans le terminal, puis ouverture dans Nova : la copie est refaite, le message le dit.
    _continue(original, "Ajoute aussi un export CSV", "Export CSV ajouté.")
    cid = client.post("/api/ai-sessions/open", json={"provider": "claude", "id": SID}).json()["conversation_id"]
    assert copy.read_bytes() == original.read_bytes()
    assert "Export CSV ajouté." in main.memory.messages(cid)[0]["content"]

    # Encore un tour dans le terminal : la reprise par Nova (--resume) part de la copie remise à jour.
    _continue(original, "Et un export PDF", "Export PDF ajouté.")
    seen: dict = {}

    async def run_claude(project, task, *, session_id=None, on_event=None, studio_mode="auto"):
        seen.update(session_id=session_id, copy=copy.read_bytes())
        return {"ok": True, "result": "fait", "session_id": session_id}

    monkeypatch.setattr(claude_delegate, "run_claude", run_claude)

    async def send(ev):
        pass

    asyncio.run(main.agent.handle("continue", cid, Mode.CLAUDE, send))
    assert seen["session_id"] == SID and seen["copy"] == original.read_bytes()
    main.memory.delete_conversation(cid)


def test_pas_de_copie_ecrasee_si_la_session_a_continue_aux_deux_endroits(profiles):
    original = _claude_session(profiles.mac, profiles.project)
    copy = profiles.nova / "projects" / original.parent.name / original.name
    ai_sessions.adopt_claude(SID, "mac")
    _continue(copy, "Dans Nova", "Réponse dans Nova.")
    assert ai_sessions.sync_claude_copy(SID) == "nova"   # seule la copie a avancé : rien à faire
    _continue(original, "Dans le terminal", "Réponse dans le terminal.", later=120)
    kept = copy.read_bytes()
    assert ai_sessions.adopt_claude(SID, "nova") == (SID, str(profiles.project))
    assert ai_sessions.sync_claude_copy(SID) == "diverged" and copy.read_bytes() == kept
    assert ai_sessions.copy_diverged(SID)
    s = ai_sessions.list_claude()[0]
    assert s["diverged"] is True and s["last"] == "Réponse dans le terminal."


def test_ancienne_copie_sans_temoin(profiles):
    """Copie faite avant le témoin : l'original qui a seulement avancé est recopié, sinon rien n'est écrasé."""
    original = _claude_session(profiles.mac, profiles.project)
    copy = profiles.nova / "projects" / original.parent.name / original.name
    copy.parent.mkdir(parents=True)
    copy.write_bytes(original.read_bytes())
    _continue(original, "Suite", "Suite faite.")
    assert ai_sessions.sync_claude_copy(SID) == "updated" and copy.read_bytes() == original.read_bytes()
    ai_sessions._copy_mark(copy).unlink()
    _continue(copy, "Dans Nova", "Nova.")
    _continue(original, "Terminal", "Terminal.")
    kept = copy.read_bytes()
    assert ai_sessions.sync_claude_copy(SID) == "diverged" and copy.read_bytes() == kept


# ---------------------------------------------------------------- Codex
CODEX_SID = "01a2647a-cd4d-7632-8f23-f4702f54e609"


def test_sessions_de_codex(profiles, monkeypatch):
    root = profiles.root / "codex-sessions"
    monkeypatch.setattr(ai_sessions, "codex_root", lambda: root)

    def msg(role, text):
        kind = "output_text" if role == "assistant" else "input_text"
        return {"type": "response_item", "payload": {"type": "message", "role": role,
                                                     "content": [{"type": kind, "text": text}]}}

    _write(root / "2026" / "12" / "11" / f"rollout-2026-12-11T10-41-41-{CODEX_SID}.jsonl", [
        {"type": "session_meta", "payload": {"id": CODEX_SID, "cwd": str(profiles.project)}},
        msg("developer", "You are Codex"),
        msg("user", "<environment_context>\n<cwd>x</cwd>"),
        msg("user", "Corrige le test qui échoue"),
        {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "apply_patch",
                                              "input": "*** Begin Patch\n*** Update File: src/a.py\n@@"}},
        msg("assistant", "Le test passe."),
        {"type": "event_msg", "payload": {"type": "token_count", "rate_limits": {
            "primary": {"used_percent": 100.0, "resets_at": 1796888933}}}},
    ])
    [s] = ai_sessions.list_codex()
    assert (s["id"], s["first"], s["last"], s["project"]) == (CODEX_SID, "Corrige le test qui échoue",
                                                             "Le test passe.", str(profiles.project))
    assert s["limit"]["resets_at"] == 1796888933
    prompt, _project = ai_sessions.handoff_prompt("codex", CODEX_SID)
    assert "commencé avec Codex" in prompt and "- src/a.py" in prompt and "[Codex] Le test passe." in prompt


def test_limite_de_codex():
    lim = ai_sessions.codex_limit("You've hit your usage limit. Try again in 2 hours 30 min.")
    assert lim["provider"] == "codex" and 2.4 * 3600 < lim["resets_at"] - time.time() < 2.6 * 3600
    assert ai_sessions.codex_limit("syntax error") is None


def test_commande_de_codex(monkeypatch):
    from mcp_servers import codex_delegate

    monkeypatch.setattr(codex_delegate, "_codex_binary", lambda: "codex")
    assert codex_delegate.build_argv("fais x", None, "ask") == [
        "codex", "exec", "--json", "--skip-git-repo-check", "-c", 'sandbox_mode="read-only"', "fais x"]
    assert codex_delegate.build_argv("-x", CODEX_SID, "auto") == [
        "codex", "exec", "resume", "--json", "--skip-git-repo-check", "-c", 'sandbox_mode="workspace-write"',
        CODEX_SID, " -x"]


@pytest.mark.skipif(os.name == "nt", reason="faux codex écrit en shell")
def test_codex_lance_suit_et_repere_la_limite(tmp_path, monkeypatch):
    from mcp_servers import codex_delegate

    fake = tmp_path / "codex"
    fake.write_text(
        "#!/bin/sh\n"
        "if [ \"$FAKE\" = limite ]; then\n"
        "  echo '{\"type\":\"thread.started\",\"thread_id\":\"" + CODEX_SID + "\"}'\n"
        "  echo '{\"type\":\"turn.failed\",\"error\":{\"message\":\"You have hit your usage limit. Try again in 3 hours.\"}}'\n"
        "  exit 1\nfi\n"
        "echo '{\"type\":\"thread.started\",\"thread_id\":\"" + CODEX_SID + "\"}'\n"
        "echo '{\"type\":\"item.completed\",\"item\":{\"type\":\"command_execution\",\"command\":\"ls\"}}'\n"
        "echo '{\"type\":\"item.completed\",\"item\":{\"type\":\"agent_message\",\"text\":\"Fini.\"}}'\n"
        "echo '{\"type\":\"turn.completed\",\"usage\":{\"output_tokens\":3}}'\n",
        encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setattr(codex_delegate, "_codex_binary", lambda: str(fake))
    events = []

    async def on_event(e):
        events.append(e)

    r = asyncio.run(codex_delegate.run_codex(str(tmp_path), "x", on_event=on_event))
    assert r["ok"] and r["result"] == "Fini." and r["session_id"] == CODEX_SID
    assert {"kind": "tool", "text": "commande · ls"} in events
    monkeypatch.setenv("FAKE", "limite")
    r = asyncio.run(codex_delegate.run_codex(str(tmp_path), "x"))
    assert not r["ok"] and r["limit"]["provider"] == "codex" and r["limit"]["resets_at"]


# ---------------------------------------------------------------- Antigravity
AGY_SID = "ff18f8a7-9955-46b8-a6d5-ca95f8b77224"


def test_sessions_d_antigravity(profiles, monkeypatch):
    import sqlite3

    root = profiles.root / "agy"
    root.mkdir()
    monkeypatch.setattr(ai_sessions, "antigravity_root", lambda: root)
    con = sqlite3.connect(root / "conversation_summaries.db")
    con.execute("CREATE TABLE conversation_summaries (conversation_id text, title text, preview text, "
                "last_modified_time datetime, workspace_uris text, status text, parent_conversation_id text, "
                "nesting_depth integer)")
    uri = profiles.project.as_uri()
    con.executemany("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?)", [
        (AGY_SID, "", "Ajoute un export CSV", "2026-12-11 09:57:43.244367+00:00", json.dumps([uri]), "IDLE", "", 0),
        ("sous-agent", "", "étape interne", "2026-12-11 09:58:00+00:00", json.dumps([uri]), "IDLE", AGY_SID, 1),
    ])
    con.commit()
    con.close()
    [s] = ai_sessions.list_antigravity()
    assert (s["id"], s["title"], s["project"]) == (AGY_SID, "Ajoute un export CSV", str(profiles.project))
    assert ai_sessions.describe("antigravity", AGY_SID)["first"] == "Ajoute un export CSV"
    prompt, project = ai_sessions.handoff_prompt("antigravity", AGY_SID, limited=True)
    assert "commencé avec Antigravity" in prompt and project == str(profiles.project)


def test_commande_d_antigravity(monkeypatch):
    from mcp_servers import antigravity_delegate as agy

    monkeypatch.setattr(agy, "_agy_binary", lambda: "agy")
    ask = agy.build_argv("fais x", None, "ask")
    assert ask[:3] == ["agy", "--output-format", "stream-json"] and ask[-1] == "-p=fais x"
    assert ask[ask.index("--mode") + 1] == "plan"
    auto = agy.build_argv("fais x", AGY_SID, "auto")
    allow = json.loads(auto[auto.index("--settings") + 1])["permissions"]["allow"]
    assert "command(git diff)" in allow and not any("cat" in a for a in allow)
    assert auto[auto.index("--conversation") + 1] == AGY_SID and auto[auto.index("--mode") + 1] == "accept-edits"
    assert "--dangerously-skip-permissions" in agy.build_argv("x", None, "unrestricted")


@pytest.mark.skipif(os.name == "nt", reason="faux agy écrit en shell")
def test_antigravity_lance_suit_et_dit_les_refus(tmp_path, monkeypatch):
    from mcp_servers import antigravity_delegate as agy

    fake = tmp_path / "agy"
    init = '{"event":"init","conversation_id":"' + AGY_SID + '"}'
    tool = ('{"event":"step_update","step_update":{"step_type":"tool","state":"ACTIVE","tool_name":"run_command",'
            '"tool_info":{"parameters":{"CommandLine":"ls"}}}}')
    text = '{"event":"step_update","step_update":{"step_type":"agent_response","text_delta":"Fini."}}'
    ok = '{"event":"result","result":{"status":"SUCCESS","response":"Fini.","conversation_id":"' + AGY_SID + '"}}'
    denied = ('{"event":"result","result":{"status":"SUCCESS","response":"",'
              '"denied_actions":[{"action":"command","display_name":"Bash"}]}}')
    fake.write_text(
        "#!/bin/sh\n"
        f"echo '{init}'\necho '{tool}'\necho '{text}'\n"
        f"if [ \"$FAKE\" = refus ]; then echo '{denied}'; else echo '{ok}'; fi\n"
        "sleep 30\n",   # la CLI peut rester ouverte après le résultat : Nova ne l'attend pas
        encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setattr(agy, "_agy_binary", lambda: str(fake))
    monkeypatch.setattr(agy, "EXIT_GRACE_S", 0.5)
    events = []

    async def on_event(e):
        events.append(e)

    started = time.time()
    r = asyncio.run(agy.run_antigravity(str(tmp_path), "x", on_event=on_event))
    assert time.time() - started < 15
    assert r["ok"] and r["result"] == "Fini." and r["session_id"] == AGY_SID
    assert {"kind": "tool", "text": "run_command · ls"} in events
    monkeypatch.setenv("FAKE", "refus")
    r = asyncio.run(agy.run_antigravity(str(tmp_path), "x"))
    assert r["ok"] and "il voulait lancer une commande" in r["result"] and "Sans limite" in r["result"]


def test_limite_d_antigravity():
    assert ai_sessions.antigravity_limit("429 RESOURCE_EXHAUSTED: quota")["provider"] == "antigravity"
    assert ai_sessions.antigravity_limit("Erreur réseau") is None


def test_commande_de_codex_sans_le_shell():
    from mcp_servers import codex_delegate

    item = {"type": "command_execution", "command": "/bin/zsh -lc 'git status --short'"}
    assert codex_delegate._summarize(item) == "commande · git status --short"


# ---------------------------------------------------------------- relecture (bugs trouvés en relecture)
def test_relance_annulee_si_le_travail_a_continue(client, monkeypatch):
    """Reprise prévue, puis la limite tombe autrement (reprise à la main, autre IA) : rien n'est relancé."""
    from backend import main

    cid = main.memory.create_conversation("x")
    main.memory.set_meta(cid, claude_session=SID, limit={"provider": "claude", "resets_at": None, "at": 1.0})
    client.post("/api/ai-sessions/resume-later", json={"conversation_id": cid})
    main.memory.set_meta(cid, limit=None)            # le tour suivant a fini sans limite
    turns = []

    async def handle(text, conv_id, mode, send):
        turns.append(text)

    monkeypatch.setattr(main.agent, "handle", handle)

    async def due():
        await main._resume_due(now=time.time() + 200)
        await asyncio.gather(*list(main._tasks))

    asyncio.run(due())
    assert turns == []
    main.memory.delete_conversation(cid)


def test_relais_annule_la_relance_et_garde_la_vraie_demande(client, monkeypatch):
    from backend import main

    cid = main.memory.create_conversation("x")
    main.memory.add_message(cid, "user", main._RESUME_TEXT)
    main.memory.add_message(cid, "user", "Ajoute un export PDF")
    main.memory.set_meta(cid, limit={"provider": "claude", "resets_at": None, "at": 1.0, "task": "", "project": "/p"})
    client.post("/api/ai-sessions/resume-later", json={"conversation_id": cid})
    h = client.post("/api/ai-sessions/handoff", json={"conversation_id": cid, "to": "gemini"})
    assert h.status_code == 200
    assert "Ajoute un export PDF" in h.json()["prompt"] and "limite d'utilisation est levée" not in h.json()["prompt"]
    assert main._resume_at(cid) is None
    main.memory.delete_conversation(cid)


def test_heure_de_retour_comptee_depuis_le_message(profiles):
    """« resets 7:40pm » écrit à 15 h, relu à 20 h après un redémarrage : la limite est levée, pas demain."""
    said = datetime(2026, 12, 15, 15, 0, tzinfo=ZoneInfo("Europe/Paris"))
    lim = ai_sessions.usage_limit("You've hit your 5-hour limit · resets 7:40pm (Europe/Paris)", None,
                                  said.timestamp())
    at = datetime.fromtimestamp(lim["resets_at"], ZoneInfo("Europe/Paris"))
    assert at.strftime("%d %H:%M") == "15 19:40"


def test_separateurs_unicode_et_grosse_image_au_debut(profiles, monkeypatch):
    folder = re.sub(r"[^A-Za-z0-9]", "-", str(profiles.project))
    image = "A" * (400 * 1024)
    recs = [
        {"type": "user", "cwd": str(profiles.project), "sessionId": SID,
         "message": {"role": "user", "content": [{"type": "image", "source": {"data": image}},
                                                  {"type": "text", "text": "Corrige ce bug vu dans le PDF"}]}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "C'est corrigé voilà."}]}},
    ]
    path = profiles.nova / "projects" / folder / f"{SID}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    # Comme JSON.stringify : U+2028 et U+2029 restent tels quels dans la ligne.
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in recs) + "\n", encoding="utf-8")
    monkeypatch.setattr(ai_sessions, "TAIL_BYTES", 64 * 1024)
    items = ai_sessions.list_claude()
    assert len(items) == 1
    assert items[0]["first"].startswith("Corrige ce bug") and "voilà" in items[0]["last"]


def test_liste_suit_la_conversation_de_nova(client, profiles):
    from backend import main

    _claude_session(profiles.mac, profiles.project, limited=True)
    cid = client.post("/api/ai-sessions/open", json={"provider": "claude", "id": SID, "profile": "mac"}).json()[
        "conversation_id"]
    main.memory.set_meta(cid, limit=None)            # passée à une autre IA, finie
    assert client.get("/api/ai-sessions?provider=claude").json()[0]["limit"] is None
    main.memory.delete_conversation(cid)


def test_dossier_cite_dans_le_projet():
    from backend.agent import _pick_project

    root = Path(__file__).resolve().parent.parent
    assert _pick_project(str(root / "tests"), str(root), "/defaut") == str(root)
    assert _pick_project(str(root.parent), str(root), "/defaut") == str(root.parent)
    assert _pick_project(None, None, "/defaut") == "/defaut"


def test_ancienne_copie_conclusion_gardee(profiles, monkeypatch):
    """Copie d'avant le témoin, poursuivie par Nova : relue une fois, pas à chaque liste."""
    src = _claude_session(profiles.mac, profiles.project)
    target = profiles.nova / "projects" / src.parent.name / src.name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(src.read_bytes() + b'{"type": "user", "message": {"content": "suite dans Nova"}}\n')
    reads = []
    real = Path.read_bytes

    def counted(self):
        reads.append(self)
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", counted)
    assert ai_sessions._copy_state(src, target) == "nova"
    n = len(reads)
    assert ai_sessions._copy_state(src, target) == "nova" and len(reads) == n


def test_reprise_refusee_si_la_copie_echoue(profiles, monkeypatch):
    _claude_session(profiles.mac, profiles.project)

    def fail(*_a, **_k):
        raise OSError("disque plein")

    monkeypatch.setattr(ai_sessions, "_copy_from", fail)
    assert ai_sessions.adopt_claude(SID, "mac") is None
