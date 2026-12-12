"""Récit d'une IA de code dans le chat (backend/agent_events.py) : adaptateur Claude Code, fusion des événements,
question posée pendant la session, et récit gardé avec la réponse."""

import asyncio
import json

from backend.agent_events import AgentTrace, ClaudeStreamAdapter, summarize_tool

CWD = "/home/dev/projet"


def _assistant(*blocks, parent=None):
    return {"type": "assistant", "parent_tool_use_id": parent, "message": {"role": "assistant", "content": list(blocks)}}


def _use(tid, name, **data):
    return {"type": "tool_use", "id": tid, "name": name, "input": data}


def _result(tid, content="", is_error=False, extra=None, parent=None):
    return {"type": "user", "parent_tool_use_id": parent, "tool_use_result": extra,
            "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid, "content": content,
                                                      "is_error": is_error}]}}


# Lignes stream-json relevées sur `claude -p --output-format stream-json --verbose` (chemins et ids raccourcis).
RECORDED = [
    {"type": "system", "subtype": "init", "session_id": "sess-1", "cwd": CWD},
    _assistant({"type": "text", "text": "Je regarde le code."}),
    _assistant(_use("t-todo", "TodoWrite", todos=[
        {"content": "Lire le code", "activeForm": "Lecture du code", "status": "in_progress"},
        {"content": "Corriger le bug", "activeForm": "Correction du bug", "status": "pending"}])),
    _result("t-todo", "Todos have been modified successfully"),
    _assistant(_use("t-read", "Read", file_path=f"{CWD}/src/app.ts")),
    _result("t-read", "1\tconst a = 1", extra={"type": "text", "file": {"filePath": f"{CWD}/src/app.ts"}}),
    _assistant(_use("t-bash", "Bash", command="npm test\n# suite", description="Lance les tests")),
    _result("t-bash", "1 failed", is_error=True),
    _assistant(_use("t-edit", "Edit", file_path=f"{CWD}/src/app.ts", old_string="1", new_string="2")),
    _result("t-edit", "The file has been updated", extra={"filePath": f"{CWD}/src/app.ts"}),
    _assistant(_use("t-bg", "Bash", command="sleep 3; echo fini", description="Attend 3 s", run_in_background=True)),
    {"type": "system", "subtype": "task_started", "task_id": "blw4", "tool_use_id": "t-bg",
     "description": "Attend 3 s", "task_type": "local_bash", "is_backgrounded": True},
    _result("t-bg", "Command running in background with ID: blw4.", extra={"backgroundTaskId": "blw4"}),
    _assistant(_use("t-agent", "Agent", description="Compter les lignes", subagent_type="general-purpose",
                    prompt="…", run_in_background=True)),
    {"type": "system", "subtype": "task_started", "task_id": "a7f", "tool_use_id": "t-agent",
     "description": "Compter les lignes", "task_type": "local_agent", "is_backgrounded": True},
    _result("t-agent", [{"type": "text", "text": "Async agent launched successfully."}],
            extra={"isAsync": True, "status": "async_launched", "agentId": "a7f"}),
    _assistant(_use("t-sub", "Read", file_path=f"{CWD}/stub.py"), parent="t-agent"),
    {"type": "system", "subtype": "task_progress", "task_id": "a7f", "tool_use_id": "t-agent",
     "description": "Reading stub.py", "usage": {"tool_uses": 1}},
    _result("t-sub", "…", parent="t-agent"),
    {"type": "system", "subtype": "task_notification", "task_id": "blw4", "tool_use_id": "t-bg", "status": "completed"},
    {"type": "system", "subtype": "task_updated", "task_id": "a7f", "patch": {"status": "completed"}},
    _assistant(_use("t-ask", "AskUserQuestion", questions=[
        {"question": "Quelle couleur ?", "header": "Couleur", "multiSelect": False,
         "options": [{"label": "Rouge", "description": "Le rouge"}, {"label": "Bleu"}]}])),
    _result("t-ask", 'Your questions have been answered: "Quelle couleur ?"="Bleu".',
            extra={"questions": [], "answers": {"Quelle couleur ?": "Bleu"}}),
    {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed"}},
    _assistant({"type": "text", "text": "Fini : bleu."}),
    {"type": "result", "subtype": "success", "is_error": False, "result": "Fini : bleu.", "session_id": "sess-1"},
]


def _run(lines):
    adapter, trace, sent = ClaudeStreamAdapter(CWD), AgentTrace(), []
    for line in lines:
        for ev in adapter.feed(json.loads(json.dumps(line))):
            sent.append(trace.apply(ev))
    return trace, sent


def test_adaptateur_claude_code():
    trace, sent = _run(RECORDED)
    by = {(e["kind"], e["id"]): e for e in trace.events}
    todos = by[("todos", "todos")]["items"]
    assert todos[0] == {"text": "Lire le code", "active_text": "Lecture du code", "status": "in_progress"}
    assert by[("tool", "t-read")] == {"kind": "tool", "id": "t-read", "name": "Read", "category": "read",
                                      "summary": "Lit src/app.ts", "state": "done"}
    bash = by[("tool", "t-bash")]
    assert bash["summary"] == "Exécute npm test" and bash["state"] == "error" and bash["category"] == "command"
    assert by[("tool", "t-edit")]["summary"] == "Modifie src/app.ts"
    assert by[("files", "files")]["files"] == [{"path": "src/app.ts", "action": "edit"}]
    bg, sub = by[("task", "t-bg")], by[("task", "t-agent")]
    assert bg["task_type"] == "background" and bg["label"] == "Attend 3 s" and bg["state"] == "done"
    assert sub["task_type"] == "subagent" and sub["agent_type"] == "general-purpose" and sub["state"] == "done"
    assert sub["detail"] == "Reading stub.py" and sub["tool_uses"] == 1
    assert by[("tool", "t-sub")]["parent"] == "t-agent"
    assert by[("question", "t-ask")]["answers"] == {"Quelle couleur ?": "Bleu"}
    # Ni la liste de tâches ni la question ne s'affichent comme des appels d'outils.
    assert not {("tool", "t-todo"), ("tool", "t-ask")} & set(by)
    # Une tâche de fond reste « en cours » tant que sa notification n'est pas arrivée.
    launched = [e for e in sent if e["kind"] == "task" and e["id"] == "t-agent"]
    assert [e.get("state") for e in launched][:2] == ["running", None]
    # La dernière note est la réponse elle-même : pas gardée deux fois.
    notes = [e["text"] for e in trace.snapshot("Fini : bleu.") if e["kind"] == "note"]
    assert notes == ["Je regarde le code."]


def test_liste_de_taches_taskcreate():
    lines = [
        _assistant(_use("c1", "TaskCreate", subject="Écrire le test", activeForm="Écriture du test")),
        _result("c1", "Task #1 created successfully: Écrire le test"),
        _assistant(_use("c2", "TaskCreate", subject="Relire")),
        _result("c2", "Task #2 created successfully: Relire"),
        _assistant(_use("u1", "TaskUpdate", taskId="1", status="completed")),
        _assistant(_use("u2", "TaskUpdate", taskId="2", status="in_progress")),
    ]
    trace, _ = _run(lines)
    items = trace.get("todos", "todos")["items"]
    assert [(i["text"], i["status"]) for i in items] == [("Écrire le test", "completed"), ("Relire", "in_progress")]


def test_fin_du_tour_et_relecture():
    trace, _ = _run([_assistant(_use("r1", "Grep", pattern="TODO", path=f"{CWD}/src")),
                     _assistant(_use("q1", "WebFetch", url="https://example.org/doc"))])
    trace.apply({"kind": "question", "id": "k", "questions": [], "state": "waiting"})
    updates = trace.finalize(ok=False)
    assert {(u["id"], u["state"]) for u in updates} == {("r1", "stopped"), ("q1", "stopped"), ("k", "expired")}
    # Une liste relue (conversation rouverte) donne le même récit.
    again = AgentTrace(trace.snapshot())
    assert again.events == trace.events
    assert trace.get("tool", "r1")["summary"] == "Cherche « TODO » dans src"


def test_resumes_en_francais():
    assert summarize_tool("Write", {"file_path": "/ailleurs/x.md"}, CWD) == ("edit", "Écrit /ailleurs/x.md")
    assert summarize_tool("Glob", {"pattern": "**/*.py"}) == ("search", "Cherche les fichiers **/*.py")
    assert summarize_tool("mcp__nova-memory__memory_read", {}) == ("other", "nova-memory : memory read")
    assert summarize_tool("Bash", {"command": "x" * 200})[1].endswith("…")


def test_lignes_inconnues_ignorees():
    adapter = ClaudeStreamAdapter(CWD)
    for line in ({"type": "stream_event"}, {"type": "system", "subtype": "post_turn_summary"}, {},
                 {"type": "user", "message": {"content": "texte"}}, _result("inconnu", "x"),
                 {"type": "system", "subtype": "task_progress", "task_id": "zz"}):
        assert adapter.feed(line) == []


# ---------------------------------------------------------------- session complète, question, persistance
def test_longue_reponse_finale_reconnue_dans_la_derniere_note():
    long = "x" * 5000
    trace = AgentTrace(ClaudeStreamAdapter(CWD).feed(_assistant({"type": "text", "text": long})))
    assert trace.events[0]["truncated"] is True
    assert trace.snapshot(long) == []


def test_questions_mal_formees_ignorees():
    from backend.agent_events import parse_questions

    assert parse_questions({"questions": {"question": "?"}}) == []
    assert parse_questions({"questions": [{"question": "Laquelle ?", "options": "a"}]})[0]["options"] == []


def test_session_question_en_direct_et_recit_garde(monkeypatch):
    from backend import main
    from backend.router import Mode
    from mcp_servers import claude_delegate

    answered: dict = {}

    async def fake_run_claude(project, task, *, session_id=None, on_event=None, studio_mode="auto"):
        adapter = ClaudeStreamAdapter(project)
        await on_event({"kind": "session", "session_id": "sess-q"})
        for line in RECORDED[:8]:
            for ev in adapter.feed(line):
                await on_event({"kind": "agent", "event": ev})
        cid = next(c for c in main.agent._agent_emit)
        # Claude pose sa question par nova-permission, la carte du chat y répond.
        ask = asyncio.create_task(main.agent_permission(main.AgentPermissionBody(
            tool_name="AskUserQuestion", conversation_id=cid, tool_use_id="t-ask",
            input={"questions": [{"question": "Quelle couleur ?", "header": "Couleur", "multiSelect": False,
                                  "options": [{"label": "Rouge"}, {"label": "Bleu"}]}]})))
        while "t-ask" not in main.agent._questions:
            await asyncio.sleep(0.01)
        assert not main.agent.answer_agent_question("autre", "t-ask", {"Quelle couleur ?": "Bleu"})
        assert main.agent.answer_agent_question(cid, "t-ask", {"Quelle couleur ?": "Bleu"})
        answered.update(await ask)
        return {"ok": True, "result": "Fini : bleu.", "session_id": "sess-q", "project_path": project}

    monkeypatch.setattr(claude_delegate, "run_claude", fake_run_claude)
    sent: list[dict] = []

    async def send(ev):
        sent.append(ev)

    cid = asyncio.run(main.agent.handle("corrige le bug", None, Mode.CLAUDE, send))
    assert answered["allow"] is True
    assert answered["updated_input"]["answers"] == {"Quelle couleur ?": "Bleu"}
    assert answered["updated_input"]["questions"][0]["header"] == "Couleur"
    events = [e["event"] for e in sent if e["type"] == "agent_event"]
    question = [e for e in events if e["kind"] == "question"]
    assert question[0]["state"] == "waiting" and question[0]["questions"][0]["options"][1] == {"label": "Bleu"}
    assert question[-1]["state"] == "answered"
    assert not main.agent._agent_emit and not main.agent._questions
    # Le récit revient avec la conversation rouverte.
    last = main.memory.messages(cid)[-1]
    assert last["role"] == "assistant" and last["content"] == "Fini : bleu."
    kinds = [(e["kind"], e["id"]) for e in last["agent"]]
    assert ("todos", "todos") in kinds and ("tool", "t-read") in kinds and ("question", "t-ask") in kinds
    assert next(e for e in last["agent"] if e["id"] == "t-ask")["answers"] == {"Quelle couleur ?": "Bleu"}
    # Les messages sans récit n'ont pas de clé agent (anciens clients, autres moteurs).
    assert "agent" not in main.memory.messages(cid)[0]


def test_question_sans_chat_qui_suit():
    from backend import main

    out = asyncio.run(main.agent_permission(main.AgentPermissionBody(
        tool_name="AskUserQuestion", conversation_id="personne", tool_use_id="x",
        input={"questions": [{"question": "Oui ?", "options": [{"label": "Oui"}]}]})))
    assert out["allow"] is False and "message suivant" in out["message"]


def test_ancienne_base_sans_colonne_agent(tmp_path):
    import sqlite3

    from backend.memory import MemoryStore

    db = tmp_path / "ancienne.sqlite3"
    con = sqlite3.connect(db)
    con.executescript(
        "CREATE TABLE conversations (id TEXT PRIMARY KEY, title TEXT, created_at REAL, updated_at REAL, meta TEXT DEFAULT '{}');"
        "CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL, role TEXT NOT NULL,"
        " content TEXT NOT NULL, engine TEXT, model TEXT, tokens_per_s REAL, created_at REAL);"
        "INSERT INTO conversations VALUES ('c1', 't', 0, 0, '{}');"
        "INSERT INTO messages (conversation_id, role, content) VALUES ('c1', 'user', 'salut');")
    con.commit()
    con.close()
    store = MemoryStore(db, tmp_path / "memoire", "http://127.0.0.1:1", "bge-m3")
    store.add_message("c1", "assistant", "fait", "Claude Code", agent=[{"kind": "note", "id": "n", "text": "…"}])
    msgs = store.messages("c1")
    assert msgs[0]["content"] == "salut" and "agent" not in msgs[0]
    assert msgs[1]["agent"] == [{"kind": "note", "id": "n", "text": "…"}]
    store.close()
