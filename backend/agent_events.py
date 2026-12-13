"""Ce que fait une IA de code (Claude Code, Gemini CLI), en événements neutres pour le chat du Studio.

Une IA de code lancée par Nova (claude -p …, gemini -p …) raconte son travail dans son propre format. Un adaptateur
le traduit en événements de ce module, envoyés au client pendant le tour, puis gardés avec la réponse (colonne
`agent` des messages, backend/memory.py) : une conversation rouverte les montre de nouveau.

Sur le fil (WebSocket ou SSE du chat) :

    {"type": "agent_event", "message_id": "…", "event": {…}}

Un client qui ne connaît pas `agent_event` l'ignore. Réponse de Gemini CLI écrite mot à mot (jetons `token`) : quand
un appel d'outil suit un texte, ce texte devient une note et la réponse affichée repart de zéro :

    {"type": "reply_reset", "message_id": "…"}   # le Studio vide la réponse ; les API Ollama et OpenAI (voix
                                                 # comprise) n'effacent rien et passent un paragraphe
    {"type": "reply_set", "message_id": "…", "text": "…"}   # réponse affichée remplacée (fin du tour, quand la
                                                 # réponse est un texte déjà dit avant un appel) ; ignoré des API

 Chaque événement a un `kind` et un `id` ; un événement qui
reprend le `kind` et l'`id` d'un précédent le met à jour (champs fusionnés), sinon il s'ajoute à la suite. L'ordre
d'arrivée est celui du récit.

- `todos` (id « todos ») : liste des tâches de l'IA, entière à chaque fois.
    items: [{text, active_text?, status: "pending" | "in_progress" | "completed"}]
- `question` : l'IA pose une question (AskUserQuestion).
    questions: [{question, header, options: [{label, description?}], multi_select}]
    state: "waiting" (réponse attendue en direct) | "answered" | "expired" (plus personne n'attend : la réponse
    part comme message suivant, dans la même session) ; answers: {question: réponse}
- `tool` : un appel d'outil. name, category ("read" | "edit" | "command" | "search" | "web" | "other"),
    summary (« Lit src/x.ts », « Exécute npm test »), state: "running" | "done" | "error" | "stopped",
    parent: id de la tâche (sous-agent) qui l'a lancé, sinon absent. Les appels qui se suivent forment un groupe.
- `task` : sous-agent ou tâche de fond. label, task_type: "subagent" | "background", agent_type?, detail? (ce qu'il
    fait en ce moment), tool_uses?, state: "running" | "done" | "error" | "stopped".
- `note` : texte intermédiaire de l'IA entre deux actions. text ; truncated: true quand le texte a été coupé
    (une note qui s'écrit en direct grandit, même id). La dernière note, reprise telle quelle par la réponse (ou
    dont la réponse commence par le texte coupé), n'est pas montrée.
- `usage_limit` (id « usage_limit ») : limite d'utilisation atteinte. provider, message, resets_at (secondes
    epoch ou null), actions: ["resume_later", "handoff"] (routes /api/ai-sessions/resume-later et /handoff).
- `files` (id « files ») : fichiers modifiés jusque-là, liste entière. files: [{path, action: "edit" | "create"}]
- `context` (id « context ») : remplissage du contexte de l'IA, champs connus seulement. model, permission_mode
    (donnés au départ), used (jetons du dernier échange : entrée, cache et sortie), window (taille du contexte du
    modèle, connue à la fin du tour). Le chat ne l'affiche pas ; le panneau Session s'en sert.

Ce que chaque IA donne vraiment (rien n'est inventé : un `kind` que la sortie de l'IA ne permet pas d'établir n'est
pas envoyé) :

- Claude Code (`ClaudeStreamAdapter`) : tout le schéma ; les questions arrivent par nova-permission (agent.py).
- Gemini CLI (`GeminiStreamAdapter`, `gemini -p … --output-format stream-json`) : notes (texte écrit avant un
  appel d'outil ; le texte s'écrit d'abord mot à mot dans la réponse, voir plus bas), appels d'outils, sous-agents (invoke_agent) et commandes de fond, liste des tâches quand le
  modèle se sert de write_todos, fichiers modifiés, contexte (modèle, mode de validation, taille du contexte de
  Gemini CLI, et jetons du dernier échange relus dans le fichier de la session à la fin du tour). Pas de question :
  en mode headless, Gemini CLI retire son outil ask_user.

Brancher une autre IA de code :

1. Écrire un adaptateur `feed(ligne décodée) -> list[événement]` qui ne garde que son propre état (appels en cours,
   fichiers modifiés…) ; `summarize_tool` donne les résumés en français à partir des noms d'outils de Claude Code
   (traduire les noms et paramètres de l'IA, comme `_GEMINI_TOOLS`), `_FileTracker` tient la liste des fichiers.
2. Dans son `run_<ia>` (mcp_servers/<ia>_delegate.py), passer chaque ligne à l'adaptateur et envoyer ses
   événements par `on_event({"kind": "agent", "event": …})` ; les lignes de progression d'avant restent envoyées
   pour les clients sans récit (outil MCP de délégation).
3. Dans le tour de backend/agent.py : un `AgentTrace`, `emit` pour chaque événement, `trace.finalize(ok)` à la
   fin, un `usage_limit` quand la limite est atteinte, et `agent=trace.snapshot(réponse)` à `finish`.
4. Dans le Studio (NovaStudio.tsx), la ligne de progression de l'IA (outil « claude », « gemini »…) est masquée
   quand la réponse a un récit : ajouter son nom à `AGENT_PROGRESS`.
"""

from __future__ import annotations

import logging
import os
import re
import uuid
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any

# Au-delà, les appels d'outils ne sont plus gardés avec la réponse (ils restent envoyés en direct).
MAX_TOOLS = 400
MAX_NOTE = 2000
_SINGLETONS = {"todos", "files", "usage_limit", "context"}
log = logging.getLogger("nova.agent_events")
_FINAL = {"done", "error", "stopped"}


class AgentTrace:
    """Récit d'un tour : applique les événements dans l'ordre (fusion par kind et id) et donne la liste à garder."""

    def __init__(self, events: list[dict[str, Any]] | None = None) -> None:
        self.events: list[dict[str, Any]] = []
        self._index: dict[tuple[str, str], int] = {}
        self._tools = 0
        for ev in events or []:
            self.apply(ev)

    def apply(self, event: dict[str, Any]) -> dict[str, Any]:
        kind = str(event.get("kind") or "")
        eid = event.get("id") or (kind if kind in _SINGLETONS else uuid.uuid4().hex[:10])
        ev = {**event, "kind": kind, "id": str(eid)}
        key = (kind, ev["id"])
        if key in self._index:
            pos = self._index[key]
            self.events[pos] = {**self.events[pos], **ev}
        elif kind != "tool" or self._tools < MAX_TOOLS:
            self._tools += kind == "tool"
            self._index[key] = len(self.events)
            self.events.append(ev)
        return ev

    def get(self, kind: str, eid: str) -> dict[str, Any] | None:
        pos = self._index.get((kind, eid))
        return self.events[pos] if pos is not None else None

    def finalize(self, ok: bool) -> list[dict[str, Any]]:
        """Fin du tour : ce qui tourne encore (outil sans résultat, tâche de fond arrêtée avec l'IA) est fini ou
        arrêté. Renvoie les mises à jour, à envoyer au client."""
        out = []
        for ev in self.events:
            if ev["kind"] in {"tool", "task"} and ev.get("state") not in _FINAL:
                out.append(self.apply({"kind": ev["kind"], "id": ev["id"], "state": "done" if ok else "stopped"}))
            elif ev["kind"] == "question" and ev.get("state") == "waiting":
                out.append(self.apply({"kind": "question", "id": ev["id"], "state": "expired"}))
        return out

    def snapshot(self, final_text: str = "") -> list[dict[str, Any]]:
        """Événements à garder avec la réponse, sans la dernière note quand la réponse la reprend telle quelle."""
        events = list(self.events)
        final = final_text.strip()
        if final:
            for i in range(len(events) - 1, -1, -1):
                if events[i]["kind"] == "note":
                    if repeats(events[i], final):
                        events.pop(i)
                    break
        return events


def repeats(note: dict[str, Any], final: str) -> bool:
    """Vrai si la réponse reprend la note : même texte, ou, pour une note coupée, la réponse commence par elle."""
    text = str(note.get("text") or "").strip()
    return bool(text) and (text == final or (bool(note.get("truncated")) and final.startswith(text)))


def feed(adapter: Any, data: Any) -> list[dict[str, Any]]:
    """Événements d'une ligne décodée ; une ligne inattendue ne coupe jamais la session de l'IA (le récit perd
    seulement cette ligne)."""
    if not isinstance(data, dict):
        return []
    try:
        return adapter.feed(data)
    except Exception:  # noqa: BLE001
        log.warning("Ligne du récit illisible (%s)", data.get("type"), exc_info=True)
        return []


# ====================================================================== résumés d'outils
def _short(text: str, n: int = 80) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def relative(path: str, cwd: str | None) -> str:
    """Chemin montré dans le chat : relatif au projet quand il y est, sinon tel quel."""
    if not path or not cwd:
        return path
    for kind in (PurePosixPath, PureWindowsPath):
        try:
            rel = kind(path).relative_to(kind(cwd))
        except ValueError:
            continue
        return rel.as_posix() if str(rel) != "." else path
    return path


def _file_of(data: dict[str, Any]) -> str:
    for key in ("file_path", "notebook_path", "path"):
        if isinstance(data.get(key), str) and data[key]:
            return data[key]
    return ""


def summarize_tool(name: str, data: dict[str, Any], cwd: str | None = None) -> tuple[str, str]:
    """(catégorie, résumé en français) d'un appel d'outil de Claude Code."""
    data = data if isinstance(data, dict) else {}
    path = relative(_file_of(data), cwd)
    if name == "Read":
        return "read", f"Lit {path}" if path else "Lit un fichier"
    if name in {"Edit", "MultiEdit", "NotebookEdit"}:
        return "edit", f"Modifie {path}" if path else "Modifie un fichier"
    if name == "Write":
        return "edit", f"Écrit {path}" if path else "Écrit un fichier"
    if name in {"Bash", "PowerShell"}:
        command = str(data.get("command") or "").strip().splitlines()
        return "command", f"Exécute {_short(command[0])}" if command else "Exécute une commande"
    if name == "Grep":
        where = f" dans {path}" if path else ""
        return "search", f"Cherche « {_short(str(data.get('pattern') or ''), 50)} »{where}"
    if name == "Glob":
        return "search", f"Cherche les fichiers {_short(str(data.get('pattern') or ''), 60)}"
    if name in {"LS", "ListDirectory"}:
        return "read", f"Liste {path}" if path else "Liste un dossier"
    if name == "WebFetch":
        return "web", f"Ouvre {_short(str(data.get('url') or ''), 70)}"
    if name == "WebSearch":
        return "web", f"Cherche sur le web « {_short(str(data.get('query') or ''), 60)} »"
    if name == "Skill":
        return "other", f"Utilise la compétence {_short(str(data.get('skill') or data.get('command') or ''), 40)}"
    if name.startswith("mcp__"):
        parts = name.split("__")
        server, tool = (parts[1], parts[-1]) if len(parts) >= 3 else ("MCP", name)
        url = data.get("url")
        category = "web" if isinstance(url, str) and url else "other"
        return category, f"{server} : {tool.replace('_', ' ')}"
    return "other", name


class _FileTracker:
    """Fichiers modifiés par l'IA pendant le tour (chemin relatif au projet), pour l'événement `files`."""

    cwd: str | None
    files: dict[str, str]

    def _file_changed(self, path: str, action: str) -> list[dict[str, Any]]:
        rel = relative(path, self.cwd)
        if rel in self.files:
            return []
        self.files[rel] = action
        return [{"kind": "files", "id": "files", "files": [{"path": p, "action": a} for p, a in self.files.items()]}]


# ====================================================================== adaptateur Claude Code
# Outils qui ne s'affichent pas comme des appels : la liste des tâches, la recherche d'outils différés, la question
# (montrée par sa propre carte), le compte rendu d'un sous-agent.
_TODO_TOOLS = {"TodoWrite", "TaskCreate", "TaskUpdate"}
_HIDDEN = _TODO_TOOLS | {"TodoRead", "TaskList", "TaskGet", "ToolSearch", "AskUserQuestion", "SubagentHandback"}
_SUBAGENT = {"Task", "Agent"}
_TODO_STATUS = {"pending", "in_progress", "completed"}
_TASK_END = {"completed": "done", "failed": "error", "killed": "stopped", "stopped": "stopped", "cancelled": "stopped"}


def parse_questions(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Questions d'AskUserQuestion, au format du schéma (options limitées, textes bornés)."""
    out = []
    questions = data.get("questions") if isinstance(data, dict) else None
    for q in questions[:6] if isinstance(questions, list) else []:
        if not isinstance(q, dict) or not str(q.get("question") or "").strip():
            continue
        options = []
        raw_options = q.get("options")
        for opt in raw_options[:8] if isinstance(raw_options, list) else []:
            if isinstance(opt, dict) and str(opt.get("label") or "").strip():
                item = {"label": _short(opt["label"], 120)}
                if opt.get("description"):
                    item["description"] = _short(opt["description"], 300)
                options.append(item)
        out.append({"question": str(q["question"])[:600], "header": _short(q.get("header") or "", 40),
                    "options": options, "multi_select": bool(q.get("multiSelect"))})
    return out


class ClaudeStreamAdapter(_FileTracker):
    """Lignes stream-json de `claude -p --output-format stream-json --verbose` -> événements du schéma."""

    def __init__(self, cwd: str | None = None) -> None:
        self.cwd = cwd
        self.tools: dict[str, dict[str, Any]] = {}   # tool_use_id -> {name, input, parent}
        self.tasks: dict[str, str] = {}             # task_id de Claude -> id de l'événement task
        self.todos: list[dict[str, Any]] = []        # liste de TaskCreate / TaskUpdate
        self.files: dict[str, str] = {}
        self.model = ""
        self._usage_of = ""   # message dont le remplissage du contexte a déjà été envoyé

    def feed(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        kind = data.get("type")
        if kind == "assistant":
            return self._usage(data) + self._assistant(data)
        if kind == "user":
            return self._results(data)
        if kind == "system":
            return self._system(data)
        if kind == "result":
            return self._window(data)
        return []

    # ---------- remplissage du contexte
    def _usage(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        """Jetons du dernier échange de l'IA principale (un message découpé en plusieurs lignes ne compte qu'une
        fois ; ceux des sous-agents ont leur propre contexte)."""
        message = data.get("message") or {}
        usage = message.get("usage") if isinstance(message, dict) else None
        if data.get("parent_tool_use_id") or not isinstance(usage, dict):
            return []
        mid = str(message.get("id") or "")
        if mid and mid == self._usage_of:
            return []
        self._usage_of = mid
        used = sum(v for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens",
                               "output_tokens") if isinstance(v := usage.get(k), int))
        return [{"kind": "context", "id": "context", "used": used}] if used > 0 else []

    def _window(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        """Taille du contexte du modèle principal, donnée par le compte rendu de fin (modelUsage)."""
        models = data.get("modelUsage")
        if not isinstance(models, dict) or not models:
            return []
        entry = models.get(self.model) or next(
            (v for k, v in models.items() if self.model and k.startswith(self.model.split("[")[0])), None)
        if not isinstance(entry, dict):
            # Modèle inconnu : celui qui a lu le plus (les sous-agents en prennent souvent un plus petit).
            entry = max((v for v in models.values() if isinstance(v, dict)),
                        key=lambda v: (v.get("inputTokens") or 0) + (v.get("cacheReadInputTokens") or 0),
                        default=None)
        window = entry.get("contextWindow") if isinstance(entry, dict) else None
        return [{"kind": "context", "id": "context", "window": window}] if isinstance(window, int) and window > 0 \
            else []

    # ---------- appels
    def _assistant(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        parent = data.get("parent_tool_use_id") or None
        out: list[dict[str, Any]] = []
        for block in (data.get("message") or {}).get("content") or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text" and not parent and str(block.get("text") or "").strip():
                text = str(block["text"]).strip()
                note: dict[str, Any] = {"kind": "note", "id": uuid.uuid4().hex[:10], "text": text[:MAX_NOTE]}
                if len(text) > MAX_NOTE:
                    note["truncated"] = True   # une longue réponse finale reste reconnue (repeats)
                out.append(note)
            elif block.get("type") == "tool_use" and block.get("id"):
                out += self._tool_use(str(block["id"]), str(block.get("name") or "?"), block.get("input") or {}, parent)
        return out

    def _tool_use(self, tid: str, name: str, data: dict[str, Any], parent: str | None) -> list[dict[str, Any]]:
        data = data if isinstance(data, dict) else {}
        self.tools[tid] = {"name": name, "input": data, "parent": parent}
        if name == "TodoWrite":
            items = [{"text": str(t.get("content") or "")[:300], "active_text": str(t.get("activeForm") or "")[:300],
                      "status": t.get("status") if t.get("status") in _TODO_STATUS else "pending"}
                     for t in data.get("todos") or [] if isinstance(t, dict)]
            return [{"kind": "todos", "id": "todos", "items": items}]
        if name == "TaskCreate":
            self.todos.append({"key": tid, "text": str(data.get("subject") or "")[:300],
                               "active_text": str(data.get("activeForm") or "")[:300], "status": "pending"})
            return [self._todos()]
        if name == "TaskUpdate":
            return self._task_update(data)
        if name in _HIDDEN:
            return []
        if name in _SUBAGENT:
            return [{"kind": "task", "id": tid, "task_type": "subagent", "state": "running",
                     "label": _short(data.get("description") or data.get("subagent_type") or "Sous-agent", 100),
                     "agent_type": str(data.get("subagent_type") or ""),
                     "background": bool(data.get("run_in_background"))}]
        if name in {"Bash", "PowerShell"} and data.get("run_in_background"):
            label = data.get("description") or _short(str(data.get("command") or "").strip(), 80)
            return [{"kind": "task", "id": tid, "task_type": "background", "state": "running",
                     "label": _short(label, 100), "background": True}]
        category, summary = summarize_tool(name, data, self.cwd)
        ev = {"kind": "tool", "id": tid, "name": name, "category": category, "summary": summary, "state": "running"}
        if parent:
            ev["parent"] = parent
        return [ev]

    def _todos(self) -> dict[str, Any]:
        return {"kind": "todos", "id": "todos",
                "items": [{k: t[k] for k in ("text", "active_text", "status")} for t in self.todos]}

    def _task_update(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        key = str(data.get("taskId") or "")
        item = next((t for t in self.todos if t.get("task_id") == key), None)
        if item is None:
            return []
        if data.get("status") == "deleted":
            self.todos.remove(item)
        else:
            if data.get("status") in _TODO_STATUS:
                item["status"] = data["status"]
            for src, dst in (("subject", "text"), ("activeForm", "active_text")):
                if isinstance(data.get(src), str) and data[src]:
                    item[dst] = data[src][:300]
        return [self._todos()]

    # ---------- résultats
    def _results(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        content = (data.get("message") or {}).get("content")
        if not isinstance(content, list):
            return []
        out: list[dict[str, Any]] = []
        extra = data.get("tool_use_result")
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "tool_result":
                continue
            tid = str(block.get("tool_use_id") or "")
            call = self.tools.get(tid)
            if call is None:
                continue
            out += self._result(tid, call, bool(block.get("is_error")), block.get("content"),
                                extra if isinstance(extra, dict) else {})
        return out

    def _result(self, tid: str, call: dict[str, Any], is_error: bool, content: Any,
                extra: dict[str, Any]) -> list[dict[str, Any]]:
        name, data = call["name"], call["input"]
        if name == "AskUserQuestion":
            answers = extra.get("answers")
            if isinstance(answers, dict) and answers and not is_error:
                return [{"kind": "question", "id": tid, "state": "answered",
                         "answers": {str(k)[:600]: str(v)[:2000] for k, v in answers.items()}}]
            return []
        if name == "TaskCreate":
            item = next((t for t in self.todos if t["key"] == tid), None)
            if item is not None:
                if is_error:
                    self.todos.remove(item)
                    return [self._todos()]
                task = extra.get("task") if isinstance(extra.get("task"), dict) else {}
                found = task.get("id") or re.search(r"#(\d+)", _text_of(content))
                item["task_id"] = str(found if isinstance(found, (str, int)) else found.group(1)) if found else ""
            return []
        if name in _HIDDEN:
            return []
        if name in _SUBAGENT or (name in {"Bash", "PowerShell"} and data.get("run_in_background")):
            launched = extra.get("status") == "async_launched" or extra.get("isAsync") or extra.get("backgroundTaskId")
            if is_error:
                return [{"kind": "task", "id": tid, "state": "error"}]
            return [] if launched else [{"kind": "task", "id": tid, "state": "done"}]
        out: list[dict[str, Any]] = [{"kind": "tool", "id": tid, "state": "error" if is_error else "done"}]
        if not is_error and name in {"Edit", "MultiEdit", "Write", "NotebookEdit"} and (path := _file_of(data)):
            out += self._file_changed(path, "create" if name == "Write" and extra.get("type") == "create" else "edit")
        return out

    # ---------- tâches de fond et sous-agents (messages système)
    def _system(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        sub = data.get("subtype")
        if sub == "init":
            self.model = str(data.get("model") or "")
            ev = {"kind": "context", "id": "context"}
            if self.model:
                ev["model"] = self.model
            if isinstance(data.get("permissionMode"), str) and data["permissionMode"]:
                ev["permission_mode"] = data["permissionMode"]
            return [ev] if len(ev) > 2 else []
        task_id = str(data.get("task_id") or "")
        if sub not in {"task_started", "task_progress", "task_notification", "task_updated"} or not task_id:
            return []
        if data.get("tool_use_id"):
            self.tasks[task_id] = str(data["tool_use_id"])
        eid = self.tasks.get(task_id)
        if sub == "task_started":
            if eid is None:   # tâche lancée sans appel connu (relance, tâche d'un sous-agent)
                eid = self.tasks[task_id] = task_id
                kind = "subagent" if "agent" in str(data.get("task_type") or "") else "background"
                return [{"kind": "task", "id": eid, "task_type": kind, "state": "running", "background": True,
                         "label": _short(data.get("description") or "Tâche de fond", 100)}]
            return []
        if eid is None:
            return []
        if sub == "task_progress":
            ev: dict[str, Any] = {"kind": "task", "id": eid}
            if data.get("description"):
                ev["detail"] = _short(data["description"], 100)
            uses = (data.get("usage") or {}).get("tool_uses")
            if isinstance(uses, int):
                ev["tool_uses"] = uses
            return [ev] if len(ev) > 2 else []
        status = data.get("status") if sub == "task_notification" else (data.get("patch") or {}).get("status")
        if status in _TASK_END:
            return [{"kind": "task", "id": eid, "state": _TASK_END[status]}]
        return []


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(b.get("text") or "") for b in content if isinstance(b, dict))
    return ""


# ====================================================================== adaptateur Gemini CLI
# Taille du contexte selon tokenLimit() de Gemini CLI : 1 048 576 jetons pour ses modèles Gemini (et les alias
# « auto », « pro », « flash »), 256 000 pour Gemma 4. Autre modèle : inconnue, rien n'est envoyé.
GEMINI_WINDOW = 1_048_576
GEMMA4_WINDOW = 256_000
MAX_LIVE_NOTE = 20_000   # texte écrit avant un appel d'outil, gardé en note : coupé au-delà

# Outils de Gemini CLI repris sous le nom de leur équivalent de Claude Code, pour les résumés de summarize_tool.
_GEMINI_TOOLS = {
    "read_file": "Read", "write_file": "Write", "replace": "Edit", "run_shell_command": "Bash",
    "grep_search": "Grep", "search_file_content": "Grep", "glob": "Glob", "list_directory": "LS",
    "google_web_search": "WebSearch", "web_fetch": "WebFetch", "activate_skill": "Skill",
}
_GEMINI_EDITS = {"write_file", "replace"}
# Pas des actions à montrer : la liste des tâches (carte à part), le sujet en cours, la fin d'un sous-agent, les
# lectures de la liste des tâches.
_GEMINI_HIDDEN = {"write_todos", "update_topic", "complete_task", "tracker_list_tasks", "tracker_get_task",
                  "tracker_visualize"}
_GEMINI_TODO_STATUS = {"pending": "pending", "in_progress": "in_progress", "completed": "completed",
                       "blocked": "pending"}   # « cancelled » : la tâche n'est plus montrée
_URL = re.compile(r"https?://[^\s)>\"']+")
_APPROVAL_OVERRIDDEN = 'Approval mode overridden to "default"'


def gemini_window(model: str) -> int | None:
    m = (model or "").lower()
    if "gemma-4" in m:
        return GEMMA4_WINDOW
    if m.startswith(("gemini-", "auto")) or m in {"pro", "flash", "flash-lite"}:
        return GEMINI_WINDOW
    return None


def summarize_gemini_tool(name: str, data: dict[str, Any], cwd: str | None = None) -> tuple[str, str]:
    """(catégorie, résumé en français) d'un appel d'outil de Gemini CLI."""
    data = data if isinstance(data, dict) else {}
    if name in _GEMINI_TOOLS:
        url = data.get("url") or next(iter(_URL.findall(str(data.get("prompt") or ""))), "")
        if name == "web_fetch" and not url:
            return "web", "Lit une page web"
        params = {"file_path": data.get("file_path") or data.get("absolute_path") or "",
                  "path": data.get("dir_path") or data.get("path") or "", "command": data.get("command"),
                  "pattern": data.get("pattern"), "query": data.get("query"), "url": url, "skill": data.get("name")}
        return summarize_tool(_GEMINI_TOOLS[name], params, cwd)
    if name == "read_many_files":
        include = data.get("include") or data.get("paths") or []
        pats = [str(p) for p in include if isinstance(p, str)] if isinstance(include, list) else []
        return "read", f"Lit {_short(', '.join(pats[:3]), 70)}" if pats else "Lit plusieurs fichiers"
    if name == "save_memory":
        return "other", f"Retient « {_short(str(data.get('fact') or ''), 60)} »"
    if name == "get_internal_docs":
        return "read", "Lit la documentation de Gemini CLI"
    if name == "tracker_create_task":
        return "other", f"Ajoute la tâche « {_short(str(data.get('title') or ''), 60)} »"
    if name == "tracker_update_task":
        return "other", f"Met à jour la tâche {_short(str(data.get('id') or ''), 20)}"
    if name == "enter_plan_mode":
        return "other", "Passe en mode plan"
    if name == "exit_plan_mode":
        return "other", "Sort du mode plan"
    if name in {"read_mcp_resource", "list_mcp_resources"}:
        return "other", "Lit une ressource MCP" if name == "read_mcp_resource" else "Liste les ressources MCP"
    if name.startswith("mcp_"):
        # Nom qualifié mcp_<serveur>_<outil> : la séparation n'est pas sûre (« _ » dans les deux), il est montré entier.
        return "other", f"MCP : {_short(name[4:].replace('_', ' '), 60)}"
    return "other", name


class GeminiStreamAdapter(_FileTracker):
    """Lignes de `gemini -p … --output-format stream-json` -> événements du schéma.

    Format de Gemini CLI (0.73, packages/cli nonInteractiveCli) : init {session_id, model} ; message {role,
    content, delta} (texte de l'IA par morceaux) ; tool_use {tool_name, tool_id, parameters} ; tool_result
    {tool_id, status: success | error, output?, error?} ; error {severity, message} ; result {status, error?,
    stats} (jetons cumulés du tour, pas le remplissage du contexte).

    Le texte de Gemini part mot à mot dans la réponse (gemini_delegate l'envoie en « delta », agent.py en jetons) :
    l'adaptateur n'en fait pas de note tant qu'il s'écrit. Un appel d'outil clôt le texte en cours : il devient une
    note du récit (et la réponse affichée repart de zéro, « reply_reset »). Le dernier texte écrit est la réponse
    (final_text), jamais gardé en note : pas de texte en double entre le récit et la réponse."""

    def __init__(self, cwd: str | None = None, approval_mode: str | None = None) -> None:
        self.cwd = cwd
        self.approval_mode = approval_mode or ""
        self.tools: dict[str, dict[str, Any]] = {}   # tool_id -> {name, input, existed}
        self.files: dict[str, str] = {}
        self.model = ""
        self._text = ""        # texte écrit depuis le dernier appel d'outil
        self._last = ""        # dernier texte non vide avant un appel d'outil

    @property
    def final_text(self) -> str:
        return (self._text if self._text.strip() else self._last).strip()

    def feed(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        kind = data.get("type")
        if kind == "message" and data.get("role") == "assistant":
            return self._delta(str(data.get("content") or ""))
        if kind == "tool_use":
            return self._close_note() + self._tool_use(data)
        if kind == "tool_result":
            return self._result(data)
        if kind == "init":
            return self._init(data)
        return []

    # ---------- texte et notes
    def _delta(self, content: str) -> list[dict[str, Any]]:
        # Rien pour le récit : ce texte s'écrit dans la réponse en direct.
        self._text += content
        return []

    def _close_note(self) -> list[dict[str, Any]]:
        """Appel d'outil : le texte écrit depuis le précédent n'était pas la réponse, il devient une note."""
        text = self._text.strip()
        self._text = ""
        if not text:
            return []
        self._last = text
        ev: dict[str, Any] = {"kind": "note", "id": uuid.uuid4().hex[:10], "text": text[:MAX_LIVE_NOTE]}
        if len(text) > MAX_LIVE_NOTE:
            ev["truncated"] = True
        return [ev]

    # ---------- départ
    def _init(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        self.model = str(data.get("model") or "")
        ev: dict[str, Any] = {"kind": "context", "id": "context"}
        if self.model:
            ev["model"] = self.model
            if (window := gemini_window(self.model)):
                ev["window"] = window
        if self.approval_mode:
            ev["permission_mode"] = self.approval_mode
        return [ev] if len(ev) > 2 else []

    def notice(self, stderr: str) -> list[dict[str, Any]]:
        """Avertissements de Gemini CLI (sortie d'erreur, lue à la fin) : un dossier non approuvé ramène le mode de
        validation à « default »."""
        if _APPROVAL_OVERRIDDEN in (stderr or "") and self.approval_mode not in {"", "default"}:
            self.approval_mode = "default"
            return [{"kind": "context", "id": "context", "permission_mode": "default"}]
        return []

    def context_used(self, tokens: dict[str, Any] | None) -> list[dict[str, Any]]:
        """Jetons du dernier échange (entrée, cache compris, et sortie), relus dans le fichier de la session."""
        if not isinstance(tokens, dict):
            return []
        used = sum(v for k in ("input", "output") if isinstance(v := tokens.get(k), int))
        return [{"kind": "context", "id": "context", "used": used}] if used > 0 else []

    # ---------- appels
    def _tool_use(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        tid = str(data.get("tool_id") or "")
        if not tid:
            return []
        name = str(data.get("tool_name") or "?")
        params = data.get("parameters") if isinstance(data.get("parameters"), dict) else {}
        call: dict[str, Any] = {"name": name, "input": params}
        if name in _GEMINI_EDITS and (path := str(params.get("file_path") or "")):
            call["existed"] = self._exists(path)
        self.tools[tid] = call
        if name == "write_todos":
            items = []
            for t in params.get("todos") or []:
                status = _GEMINI_TODO_STATUS.get(str(t.get("status"))) if isinstance(t, dict) else None
                if status and str(t.get("description") or "").strip():
                    items.append({"text": str(t["description"])[:300], "status": status})
            return [{"kind": "todos", "id": "todos", "items": items}]
        if name in _GEMINI_HIDDEN:
            return []
        if name == "invoke_agent":
            agent = str(params.get("agent_name") or "")
            ev = {"kind": "task", "id": tid, "task_type": "subagent", "state": "running",
                  "label": _short(agent.replace("_", " ") or "Sous-agent", 100), "agent_type": agent}
            if params.get("prompt"):
                ev["detail"] = _short(str(params["prompt"]), 100)
            return [ev]
        if name == "run_shell_command" and params.get("is_background"):
            label = params.get("description") or _short(str(params.get("command") or "").strip(), 80)
            return [{"kind": "task", "id": tid, "task_type": "background", "state": "running",
                     "label": _short(label, 100), "background": True}]
        category, summary = summarize_gemini_tool(name, params, self.cwd)
        return [{"kind": "tool", "id": tid, "name": name, "category": category, "summary": summary,
                 "state": "running"}]

    def _exists(self, path: str) -> bool | None:
        """Le fichier existe-t-il avant l'écriture ? None si on ne peut pas le savoir (chemin relatif sans
        dossier, dossier du projet absent)."""
        if (not os.path.isabs(path) and not self.cwd) or (self.cwd and not os.path.isdir(self.cwd)):
            return None
        try:
            return os.path.exists(os.path.join(self.cwd or "", path))
        except (OSError, ValueError):
            return None

    def _result(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        tid = str(data.get("tool_id") or "")
        call = self.tools.get(tid)
        if call is None or call["name"] in _GEMINI_HIDDEN:
            return []
        name, params = call["name"], call["input"]
        is_error = data.get("status") == "error"
        if name == "invoke_agent":
            return [{"kind": "task", "id": tid, "state": "error" if is_error else "done"}]
        if name == "run_shell_command" and params.get("is_background"):
            # Lancée : elle tourne encore (finalize la clôt à la fin du tour).
            return [{"kind": "task", "id": tid, "state": "error"}] if is_error else []
        out: list[dict[str, Any]] = [{"kind": "tool", "id": tid, "state": "error" if is_error else "done"}]
        if not is_error and name in _GEMINI_EDITS and (path := str(params.get("file_path") or "")):
            out += self._file_changed(path, "create" if call.get("existed") is False else "edit")
        return out
