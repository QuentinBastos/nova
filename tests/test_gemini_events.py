"""Récit de Gemini CLI dans le chat (backend/agent_events.py, GeminiStreamAdapter) : traduction de son stream-json,
réponse écrite mot à mot (le texte d'avant un appel d'outil devient une note), fichiers, contexte relu dans le fichier de la session, tour complet et panneau Session."""

import asyncio
import json
import os
import stat
import sys

import pytest

from backend import ai_sessions, session_info
from backend.agent_events import (
    GEMINI_WINDOW,
    MAX_LIVE_NOTE,
    AgentTrace,
    GeminiStreamAdapter,
    gemini_window,
    summarize_gemini_tool,
)

CWD = "/home/dev/projet"
SID = "3f2a9c1e-7b1d-4c2a-9e55-0d6f1a2b3c4d"
TS = "2026-12-12T10:00:00.000Z"


def _msg(text):
    return {"type": "message", "timestamp": TS, "role": "assistant", "content": text, "delta": True}


def _use(tid, name, **params):
    return {"type": "tool_use", "timestamp": TS, "tool_name": name, "tool_id": tid, "parameters": params}


def _res(tid, status="success", output="", error=None):
    line = {"type": "tool_result", "timestamp": TS, "tool_id": tid, "status": status, "output": output}
    if error:
        line["error"] = {"type": "TOOL_EXECUTION_ERROR", "message": error}
    return line


# Lignes au format de `gemini -p … --output-format stream-json` (Gemini CLI 0.73 : packages/cli, nonInteractiveCli,
# et StreamJsonFormatter de packages/core) ; ids d'appels et chemins raccourcis.
RECORDED = [
    {"type": "init", "timestamp": TS, "session_id": SID, "model": "gemini-2.5-pro"},
    {"type": "message", "timestamp": TS, "role": "user", "content": "Corrige le test qui échoue"},
    _msg("Je regarde "), _msg("le projet."),
    _use("write_todos-1", "write_todos", todos=[
        {"description": "Lire le test", "status": "in_progress"},
        {"description": "Corriger", "status": "pending"},
        {"description": "Ancienne piste", "status": "cancelled"},
        {"description": "Attendre la revue", "status": "blocked"}]),
    _res("write_todos-1", output='{"todos": []}'),
    _use("read_file-2", "read_file", file_path=f"{CWD}/src/app.ts"),
    _res("read_file-2"),
    _use("grep_search-3", "grep_search", pattern="TODO", dir_path=f"{CWD}/src"),
    _res("grep_search-3", output="Found 2 matches"),
    _use("run_shell_command-4", "run_shell_command", command="npm test\n# suite", description="Lance les tests"),
    _res("run_shell_command-4", status="error", error="Command exited with code 1"),
    _use("replace-5", "replace", file_path=f"{CWD}/src/app.ts", instruction="corrige", old_string="1",
         new_string="2"),
    _res("replace-5", output="--- app.ts\tOriginal\n+++ app.ts\tModified\n"),
    _use("write_file-6", "write_file", file_path=f"{CWD}/NOTES.md", content="notes"),
    _res("write_file-6", output="--- NOTES.md\tOriginal\n+++ NOTES.md\tModified\n@@ -0,0 +1 @@\n+notes"),
    _use("invoke_agent-7", "invoke_agent", agent_name="codebase_investigator", prompt="Trouve où est lu le réglage"),
    _res("invoke_agent-7", output="Le réglage est lu dans src/config.ts"),
    _use("run_shell_command-8", "run_shell_command", command="npm run dev", is_background=True),
    _res("run_shell_command-8", output="Background PIDs: 4242"),
    _use("google_web_search-9", "google_web_search", query="vitest snapshot"),
    _res("google_web_search-9"),
    _use("web_fetch-10", "web_fetch", prompt="Résume https://example.org/doc pour moi"),
    _res("web_fetch-10"),
    _use("mcp_nova-memory_memory_search-11", "mcp_nova-memory_memory_search", query="tests"),
    _res("mcp_nova-memory_memory_search-11"),
    {"type": "error", "timestamp": TS, "severity": "warning", "message": "Loop detected, stopping execution"},
    _msg("C'est corrigé : "), _msg("le test passe."),
    {"type": "result", "timestamp": TS, "status": "success",
     "stats": {"total_tokens": 9000, "input_tokens": 8000, "output_tokens": 1000, "cached": 0, "input": 8000,
               "duration_ms": 4200, "tool_calls": 10, "models": {}}},
]


def _run(lines, cwd=CWD, approval="auto_edit"):
    adapter, trace, sent = GeminiStreamAdapter(cwd, approval_mode=approval), AgentTrace(), []
    for line in lines:
        for ev in adapter.feed(json.loads(json.dumps(line))):
            sent.append(trace.apply(ev))
    return adapter, trace, sent


def test_adaptateur_gemini_cli():
    adapter, trace, sent = _run(RECORDED)
    by = {(e["kind"], e["id"]): e for e in trace.events}
    assert by[("context", "context")] == {"kind": "context", "id": "context", "model": "gemini-2.5-pro",
                                          "window": GEMINI_WINDOW, "permission_mode": "auto_edit"}
    # write_todos : liste entière, « cancelled » retirée, « blocked » reste à faire.
    assert by[("todos", "todos")]["items"] == [
        {"text": "Lire le test", "status": "in_progress"}, {"text": "Corriger", "status": "pending"},
        {"text": "Attendre la revue", "status": "pending"}]
    assert ("tool", "write_todos-1") not in by
    assert by[("tool", "read_file-2")] == {"kind": "tool", "id": "read_file-2", "name": "read_file",
                                           "category": "read", "summary": "Lit src/app.ts", "state": "done"}
    assert by[("tool", "grep_search-3")]["summary"] == "Cherche « TODO » dans src"
    shell = by[("tool", "run_shell_command-4")]
    assert shell["summary"] == "Exécute npm test" and shell["category"] == "command" and shell["state"] == "error"
    assert by[("tool", "replace-5")]["summary"] == "Modifie src/app.ts"
    assert by[("tool", "write_file-6")]["summary"] == "Écrit NOTES.md"
    sub = by[("task", "invoke_agent-7")]
    assert sub["task_type"] == "subagent" and sub["agent_type"] == "codebase_investigator"
    assert sub["label"] == "codebase investigator" and sub["state"] == "done"
    # Commande de fond : elle tourne encore après son lancement, la fin du tour la clôt.
    bg = by[("task", "run_shell_command-8")]
    assert bg["task_type"] == "background" and bg["state"] == "running" and bg["label"] == "npm run dev"
    assert by[("tool", "google_web_search-9")]["summary"] == "Cherche sur le web « vitest snapshot »"
    assert by[("tool", "web_fetch-10")]["summary"] == "Ouvre https://example.org/doc"
    assert by[("tool", "mcp_nova-memory_memory_search-11")]["summary"] == "MCP : nova-memory memory search"
    # Le chemin est relatif au projet ; le dossier n'existe pas ici, l'état d'avant est inconnu : « edit ».
    assert by[("files", "files")]["files"] == [{"path": "src/app.ts", "action": "edit"},
                                               {"path": "NOTES.md", "action": "edit"}]
    # Notes : le texte d'avant les appels seulement ; la réponse s'écrit dans la réponse, jamais en note.
    notes = [e for e in trace.events if e["kind"] == "note"]
    assert [n["text"] for n in notes] == ["Je regarde le projet."]
    assert adapter.final_text == "C'est corrigé : le test passe."
    kept = [e["text"] for e in trace.snapshot(adapter.final_text) if e["kind"] == "note"]
    assert kept == ["Je regarde le projet."]
    # Pas de question : Gemini CLI n'en pose pas en mode headless.
    assert not any(e["kind"] == "question" for e in sent)
    assert {u["id"]: u["state"] for u in trace.finalize(ok=True)} == {"run_shell_command-8": "done"}


def test_fichier_cree_ou_modifie(tmp_path):
    (tmp_path / "existe.txt").write_text("avant", encoding="utf-8")
    lines = [_use("w1", "write_file", file_path=str(tmp_path / "existe.txt"), content="après"), _res("w1"),
             _use("w2", "write_file", file_path=str(tmp_path / "nouveau.txt"), content="x"), _res("w2"),
             _use("r3", "replace", file_path="relatif.txt", old_string="", new_string="x"), _res("r3"),
             _use("w4", "write_file", file_path=str(tmp_path / "rate.txt"), content="x"),
             _res("w4", status="error", error="Permission denied")]
    _, trace, _ = _run(lines, cwd=str(tmp_path))
    assert trace.get("files", "files")["files"] == [{"path": "existe.txt", "action": "edit"},
                                                    {"path": "nouveau.txt", "action": "create"},
                                                    {"path": "relatif.txt", "action": "create"}]
    assert trace.get("tool", "w4")["state"] == "error"


def test_texte_en_direct_dans_la_reponse_note_a_l_appel_suivant():
    adapter = GeminiStreamAdapter(CWD)
    # Le texte qui s'écrit n'est pas une note : il part mot à mot dans la réponse (gemini_delegate, agent.py).
    assert adapter.feed(_msg("a" * 50)) == [] and adapter.feed(_msg("b" * 50)) == []
    # Un appel d'outil le clôt : une note, texte entier, puis l'appel.
    note, tool = adapter.feed(_use("g1", "glob", pattern="*.py"))
    assert note["kind"] == "note" and note["text"] == "a" * 50 + "b" * 50 and "truncated" not in note
    assert tool["kind"] == "tool"
    # Le dernier texte est la réponse : jamais une note, même à la fin.
    assert adapter.feed(_msg("Fini.")) == [] and adapter.feed({"type": "result", "status": "success"}) == []
    assert adapter.final_text == "Fini."
    # Espaces seuls avant un appel : pas de note vide.
    blank = GeminiStreamAdapter(CWD)
    assert [e["kind"] for e in blank.feed(_msg("\n")) + blank.feed(_use("g2", "glob", pattern="*"))] == ["tool"]
    long = "x" * (MAX_LIVE_NOTE + 500)
    adapter, trace, _ = _run([_msg(long), _use("g3", "glob", pattern="*"), _res("g3")])
    [note] = [e for e in trace.events if e["kind"] == "note"]
    assert note["truncated"] is True and len(note["text"]) == MAX_LIVE_NOTE
    assert adapter.final_text == long
    assert not [e for e in trace.snapshot(long) if e["kind"] == "note"]


def test_reponse_apres_le_dernier_appel_seulement():
    adapter, _, _ = _run([_msg("Je cherche."), _use("g1", "glob", pattern="**/*.py"), _res("g1")])
    # Rien d'écrit après le dernier appel : la réponse est le dernier texte écrit.
    assert adapter.final_text == "Je cherche."


def test_contexte_et_mode_de_validation():
    adapter = GeminiStreamAdapter(CWD, approval_mode="yolo")
    assert adapter.feed({"type": "init", "session_id": SID, "model": "auto-gemini-3"})[0]["window"] == GEMINI_WINDOW
    assert adapter.notice("[WARN] rien") == []
    assert adapter.notice('Approval mode overridden to "default" because the current folder is not trusted.') == [
        {"kind": "context", "id": "context", "permission_mode": "default"}]
    assert adapter.context_used({"input": 12000, "output": 800, "cached": 9000, "total": 12800}) == [
        {"kind": "context", "id": "context", "used": 12800}]
    assert adapter.context_used(None) == [] and adapter.context_used({"input": 0}) == []
    assert gemini_window("gemma-4-31b-it") == 256_000 and gemini_window("llama3") is None
    unknown = GeminiStreamAdapter(CWD).feed({"type": "init", "session_id": SID, "model": "mon-modele"})
    assert unknown == [{"kind": "context", "id": "context", "model": "mon-modele"}]


def test_resumes_gemini():
    assert summarize_gemini_tool("list_directory", {"dir_path": f"{CWD}/src"}, CWD) == ("read", "Liste src")
    assert summarize_gemini_tool("glob", {"pattern": "**/*.py"}) == ("search", "Cherche les fichiers **/*.py")
    assert summarize_gemini_tool("read_many_files", {"include": ["src/**/*.ts", "README.md"]}) == (
        "read", "Lit src/**/*.ts, README.md")
    assert summarize_gemini_tool("web_fetch", {"prompt": "pas d'adresse"}) == ("web", "Lit une page web")
    assert summarize_gemini_tool("activate_skill", {"name": "pdf"}) == ("other", "Utilise la compétence pdf")
    assert summarize_gemini_tool("save_memory", {"fact": "Nova tourne sur le Mac"})[1].startswith("Retient « Nova")
    assert summarize_gemini_tool("outil_inconnu", {}) == ("other", "outil_inconnu")


def test_lignes_inconnues_ignorees():
    adapter = GeminiStreamAdapter(CWD)
    for line in ({}, {"type": "message", "role": "user", "content": "x"}, {"type": "error", "message": "x"},
                 _res("inconnu"), {"type": "tool_use", "tool_name": "read_file"}, _msg("")):
        assert adapter.feed(line) == []


# ---------------------------------------------------------------- fichier de session, run_gemini, tour complet
def _session_file(root, project, tokens):
    chats = root / "projet-a" / "chats"
    chats.mkdir(parents=True)
    (root / "projet-a" / ".project_root").write_text(str(project), encoding="utf-8")
    lines = [{"sessionId": SID, "projectHash": "abc", "startTime": TS},
             {"id": "1", "type": "user", "content": [{"text": "Corrige le test"}]},
             {"id": "2", "type": "gemini", "content": "Je regarde.", "tokens": {"input": 5000, "output": 100}},
             {"id": "3", "type": "gemini", "content": "C'est corrigé.", "tokens": tokens}]
    path = chats / f"session-2026-12-12T10-00-{SID[:8]}.jsonl"
    path.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    return path


def test_jetons_du_dernier_echange(tmp_path, monkeypatch):
    monkeypatch.setattr(ai_sessions, "gemini_root", lambda: tmp_path)
    _session_file(tmp_path, tmp_path, {"input": 7000, "output": 300, "cached": 4000})
    assert ai_sessions.gemini_last_tokens(SID) == {"input": 7000, "output": 300, "cached": 4000}
    assert ai_sessions.gemini_last_tokens("00000000-0000") is None


@pytest.fixture
def fake_gemini(tmp_path, monkeypatch):
    """Gemini CLI simulé : écrit les lignes enregistrées, puis l'avertissement d'un dossier non approuvé."""
    from backend.config import settings
    from mcp_servers import gemini_delegate

    lines = tmp_path / "lignes.jsonl"
    lines.write_text("\n".join(json.dumps(x) for x in RECORDED) + "\n", encoding="utf-8")
    fake = tmp_path / "gemini"
    fake.write_text(
        f"#!{sys.executable}\nimport sys\n"
        f"sys.stdout.write(open({str(lines)!r}, encoding='utf-8').read())\n"
        "sys.stderr.write('Approval mode overridden to \"default\" because the current folder is not trusted.\\n')\n",
        encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(gemini_delegate, "_gemini_binary", lambda: str(fake))
    monkeypatch.setattr(settings.gemini, "timeout_s", 30)
    sessions = tmp_path / "gemini-tmp"
    monkeypatch.setattr(ai_sessions, "gemini_root", lambda: sessions)
    project = tmp_path / "projet"
    project.mkdir()
    _session_file(sessions, project, {"input": 7000, "output": 300})
    return project


@pytest.mark.skipif(os.name != "posix", reason="script exécutable POSIX")
def test_run_gemini_envoie_le_recit(fake_gemini):
    from mcp_servers import gemini_delegate

    received: list[dict] = []

    async def on_event(ev):
        received.append(ev)

    result = asyncio.run(gemini_delegate.run_gemini(str(fake_gemini), "tâche", approval_mode="auto_edit",
                                                    on_event=on_event))
    assert result["ok"] and result["session_id"] == SID and result["model"] == "gemini-2.5-pro"
    # La réponse est le dernier texte, les précédents sont des notes.
    assert result["result"] == "C'est corrigé : le test passe."
    assert received[0] == {"kind": "agent", "event": {"kind": "context", "id": "context", "model": "gemini-2.5-pro",
                                                      "window": GEMINI_WINDOW, "permission_mode": "auto_edit"}}
    assert {"kind": "session", "session_id": SID} in received
    agent = [e["event"] for e in received if e["kind"] == "agent"]
    assert {"kind": "context", "id": "context", "permission_mode": "default"} in agent
    assert {"kind": "context", "id": "context", "used": 7300} in agent
    # Les lignes de progression d'avant restent envoyées (outil MCP de délégation).
    assert any(e["kind"] == "tool" and e["text"].startswith("read_file") for e in received)


@pytest.mark.skipif(os.name != "posix", reason="script exécutable POSIX")
def test_tour_gemini_complet_et_panneau_session(fake_gemini, monkeypatch, tmp_path):
    from backend import main
    from backend.router import Mode

    monkeypatch.setattr(main.agent.s.gemini, "enabled", True)
    monkeypatch.setattr(main.agent.s.gemini, "default_project", str(fake_gemini))
    (fake_gemini / "GEMINI.md").write_text("consignes\n", encoding="utf-8")
    globale = tmp_path / "GEMINI.md"
    globale.write_text("partout\n", encoding="utf-8")
    monkeypatch.setattr(session_info, "gemini_global_memory", lambda: globale)
    sent: list[dict] = []

    async def send(ev):
        sent.append(ev)

    cid = asyncio.run(main.agent.handle("corrige le test", None, Mode.GEMINI, send))
    # Réponse mot à mot ; le texte d'avant les appels est effacé de la réponse (reply_reset) et devient une note.
    live = [(e["type"], e.get("text")) for e in sent if e["type"] in {"token", "reply_reset", "reply_set"}]
    assert live == [("token", "Je regarde "), ("token", "le projet."), ("reply_reset", None),
                    ("token", "C'est corrigé : "), ("token", "le test passe.")]
    events = [e["event"] for e in sent if e["type"] == "agent_event"]
    assert any(e["kind"] == "note" and e["text"] == "Je regarde le projet." for e in events)
    assert not any(e["kind"] == "note" and "corrigé" in e["text"] for e in events)   # pas de double
    # Fin du tour : la commande de fond est close.
    assert {"kind": "task", "id": "run_shell_command-8", "state": "done"} in events
    last = main.memory.messages(cid)[-1]
    assert last["engine"] == "Gemini CLI" and last["content"] == "C'est corrigé : le test passe."
    kinds = {(e["kind"], e["id"]) for e in last["agent"]}
    assert {("todos", "todos"), ("tool", "read_file-2"), ("files", "files"), ("context", "context")} <= kinds
    assert [e["text"] for e in last["agent"] if e["kind"] == "note"] == ["Je regarde le projet."]
    context = next(e for e in last["agent"] if e["kind"] == "context")
    assert context["used"] == 7300 and context["window"] == GEMINI_WINDOW and context["permission_mode"] == "default"
    meta = main.memory.get_meta(cid)
    assert meta["gemini_session"] == SID and meta["ai_ok"] is True
    # Panneau Session : dossier, moteur, mode de validation, consignes et fichier de la session de Gemini CLI.
    info = session_info.build(meta, main.memory.db_path, "auto")
    env = info["environment"]
    assert env["provider"] == "gemini" and env["engine"] == "Gemini CLI"
    assert env["project_path"] == str(fake_gemini.resolve()) and env["agent_permission"] == "auto_edit"
    assert session_info.build(meta, main.memory.db_path, "unrestricted")["environment"]["agent_permission"] == "yolo"
    labels = {m["label"]: m["path"] for m in info["memory"]}
    assert labels["Consignes du projet (GEMINI.md)"] == str(fake_gemini.resolve() / "GEMINI.md")
    assert labels["Consignes de Gemini CLI (GEMINI.md)"] == str(globale)
    assert labels["Session de Gemini CLI"].endswith(f"-{SID[:8]}.jsonl")


# ---------------------------------------------------------------- réponse en direct : fin de tour et API


def _gemini_turn(monkeypatch, script, result):
    """Tour Gemini avec un Gemini CLI simulé : `script` = événements envoyés par run_gemini, puis `result`."""
    from backend import main
    from backend.router import Mode
    from mcp_servers import gemini_delegate

    async def run_gemini(workdir, task, *, session_id=None, approval_mode=None, on_event=None):
        for ev in script:
            await on_event(ev)
        return result
    monkeypatch.setattr(main.agent.s.gemini, "enabled", True)
    monkeypatch.setattr(gemini_delegate, "run_gemini", run_gemini)
    sent: list[dict] = []

    async def send(ev):
        sent.append(ev)
    cid = asyncio.run(main.agent.handle("cherche", None, Mode.GEMINI, send))
    live = [(e["type"], e.get("text")) for e in sent if e["type"] in {"token", "reply_reset", "reply_set"}]
    return live, main.memory.messages(cid)[-1]


def _note(text):
    return {"kind": "agent", "event": {"kind": "note", "id": "n1", "text": text}}


def test_reponse_deja_dite_avant_le_dernier_appel_remise_en_reponse(monkeypatch):
    script = [{"kind": "delta", "text": "Voici "}, {"kind": "delta", "text": "le bilan."}, _note("Voici le bilan."),
              {"kind": "segment_end"}]
    live, last = _gemini_turn(monkeypatch, script, {"ok": True, "result": "Voici le bilan.", "model": "gemini"})
    # Rien après le dernier appel : le Studio remet le texte en réponse, sans le redire aux API (reply_set).
    assert live == [("token", "Voici "), ("token", "le bilan."), ("reply_reset", None), ("reply_set", "Voici le bilan.")]
    assert last["content"] == "Voici le bilan."
    assert not [e for e in last.get("agent") or [] if e["kind"] == "note"]   # la note identique n'est pas gardée en double


def test_echec_apres_du_texte_ajoute_l_erreur(monkeypatch):
    live, last = _gemini_turn(monkeypatch, [{"kind": "delta", "text": "Je commence."}],
                              {"ok": False, "error": "coupé"})
    assert live == [("token", "Je commence."), ("token", "\n\nGemini a échoué : coupé")]
    assert last["content"] == "Gemini a échoué : coupé"


def test_sans_texte_la_reponse_part_entiere(monkeypatch):
    live, _ = _gemini_turn(monkeypatch, [], {"ok": True, "result": "", "model": "gemini"})
    assert live == [("token", "Terminé.")]


def test_api_openai_et_voix_passent_un_paragraphe_au_lieu_d_effacer():
    from backend import openai_api

    async def go():
        turn = openai_api.Turn()
        for ev in [{"type": "token", "text": "Je cherche."}, {"type": "reply_reset"},
                   {"type": "reply_set", "text": "ignoré"}, {"type": "token", "text": "Trouvé."}, None]:
            await turn.queue.put(ev)
        return [p async for p in openai_api._drain(turn, ("", "s"))]
    assert "".join(asyncio.run(go())) == "Je cherche.\n\nTrouvé."
