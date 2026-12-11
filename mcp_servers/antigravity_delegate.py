"""Délégation à Antigravity CLI (Google, commande `agy`) : `agy -p … --output-format stream-json`, reprise d'une
conversation par `--conversation <id>`.

En mode sans terminal (-p), Antigravity refuse tout ce qui demanderait une validation (commande non autorisée,
fichier hors du projet) et s'arrête : Nova le dit. Ses permissions suivent le mode de Nova : Demander (plan, lecture
seule), Auto (modifications de fichiers du projet acceptées, commandes de lecture autorisées), Sans limite (tout)."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from backend import ai_sessions
from backend.config import expand, settings
from mcp_servers.claude_delegate import _RUNNING, _save_running, _stop_tree

OnEvent = Callable[[dict[str, Any]], Awaitable[None]]

# Commandes de lecture autorisées sans validation (préfixes : « git diff » couvre « git diff --stat »). Pas de cat
# ni de grep : Antigravity a ses propres outils de lecture, limités au projet.
EXIT_GRACE_S = 5   # après le résultat, la CLI peut rester ouverte : arrêtée passé ce délai
READ_COMMANDS = ["ls", "pwd", "git status", "git diff", "git log", "git show", "git branch", "wc"]


def _agy_binary() -> str:
    from backend.oskit import tool_path

    found = shutil.which(settings.antigravity.binary) or shutil.which("agy", path=tool_path())
    if not found:
        raise FileNotFoundError("CLI « agy » introuvable (brew install --cask antigravity-cli)")
    return found


def build_argv(task: str, session_id: str | None, studio_mode: str, model: str = "") -> list[str]:
    argv = [_agy_binary(), "--output-format", "stream-json"]
    if studio_mode == "unrestricted":
        argv.append("--dangerously-skip-permissions")
    else:
        allow = ["command(git status)", "command(ls)"] if studio_mode == "ask" else \
            [f"command({c})" for c in READ_COMMANDS]
        argv += ["--mode", "plan" if studio_mode == "ask" else "accept-edits",
                 "--settings", json.dumps({"permissions": {"allow": allow}})]
    chosen = (model or settings.antigravity.model).strip()
    if chosen:
        argv += ["--model", chosen]
    if session_id:
        argv += ["--conversation", session_id]
    # La consigne en dernier, collée à -p : sinon la CLI prend l'option suivante pour la consigne.
    argv.append(f"-p={task}")
    return argv


def _summarize(step: dict[str, Any]) -> str | None:
    info = step.get("tool_info") or {}
    params = info.get("parameters") or {}
    name = step.get("tool_name") or info.get("name") or "outil"
    for key in ("CommandLine", "AbsolutePath", "TargetFile", "Query", "Url", "SearchPath"):
        if isinstance(params.get(key), str) and params[key]:
            return f"{name} · {params[key][:100]}"
    return name


_DENIED = {"command": "lancer une commande", "write_file": "écrire hors du projet", "read_file": "lire hors du projet",
           "mcp": "utiliser un outil MCP"}


async def quota_reset() -> float | None:
    """Date de retour du quota d'Antigravity (`agy usage` : « Weekly Limit Remaining 0% 2026-12-18T09:57:41Z »)."""
    try:
        proc = await asyncio.create_subprocess_exec(_agy_binary(), "usage", stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), 20)
    except (OSError, TimeoutError, FileNotFoundError):
        return None
    dates = []
    for line in out.decode("utf-8", errors="replace").splitlines():
        m = re.search(r"(\d+)%\s+(\d{4}-\d\d-\d\dT[\d:]+Z)", line)
        if m and int(m.group(1)) == 0:
            dates.append(datetime.fromisoformat(m.group(2).replace("Z", "+00:00")).timestamp())
    return min(dates) if dates else None


async def run_antigravity(working_dir: str, task: str, *, session_id: str | None = None, studio_mode: str = "auto",
                          on_event: OnEvent | None = None) -> dict[str, Any]:
    cwd = expand(working_dir or settings.antigravity.default_project)
    if not cwd.is_dir():
        return {"ok": False, "error": f"Dossier introuvable : {cwd}"}
    try:
        argv = build_argv(task, session_id, studio_mode)
    except FileNotFoundError as exc:
        return {"ok": False, "error": str(exc)}
    from backend.oskit import tool_path

    env = {**os.environ, "PATH": tool_path(os.environ.get("PATH")), "AGY_CLI_DISABLE_AUTO_UPDATE": "true"}
    started = time.perf_counter()
    proc = await asyncio.create_subprocess_exec(
        *argv, cwd=cwd, env=env, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, limit=16 * 1024 * 1024, start_new_session=os.name == "posix",
    )
    if os.name == "posix":
        _RUNNING.add(proc.pid)
        _save_running()

    found_session = session_id
    chunks: list[str] = []
    errors: list[str] = []
    result: dict[str, Any] = {}

    async def consume() -> None:
        nonlocal found_session, result
        assert proc.stdout is not None
        async for raw in proc.stdout:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line.startswith("{"):
                continue
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            event = data.get("event")
            if event == "init" and data.get("conversation_id"):
                found_session = data["conversation_id"]
                if on_event:
                    await on_event({"kind": "session", "session_id": found_session})
            elif event == "step_update" and isinstance(data.get("step_update"), dict):
                step = data["step_update"]
                if step.get("step_type") == "agent_response" and step.get("text_delta"):
                    chunks.append(step["text_delta"])
                elif step.get("step_type") == "tool" and step.get("state") == "ACTIVE" and on_event:
                    if (summary := _summarize(step)):
                        await on_event({"kind": "tool", "text": summary})
                elif step.get("step_type") == "tool" and step.get("state") == "ERROR":
                    err = ((step.get("tool_info") or {}).get("error") or {}).get("message")
                    if err and "permission" not in err:
                        errors.append(str(err)[:500])
            elif event == "result" and isinstance(data.get("result"), dict):
                result = data["result"]
                return   # tour fini : la CLI peut encore attendre avant de se fermer
            elif event == "error" or data.get("error"):
                errors.append(str(data.get("error") or data.get("message") or line)[:500])

    try:
        await asyncio.wait_for(consume(), settings.antigravity.timeout_s)
        try:
            await asyncio.wait_for(proc.wait(), EXIT_GRACE_S)
        except TimeoutError:
            await _stop_tree(proc)
    except TimeoutError:
        await _stop_tree(proc)
        return {"ok": False, "error": f"Antigravity a dépassé {settings.antigravity.timeout_s} s",
                "session_id": found_session}
    except asyncio.CancelledError:
        await asyncio.shield(_stop_tree(proc))
        raise
    finally:
        _RUNNING.discard(proc.pid)
        _save_running()

    stderr = (await proc.stderr.read()).decode("utf-8", errors="replace") if proc.stderr else ""
    text = (result.get("response") or "".join(chunks)).strip()
    denied = [_DENIED.get(str(d.get("action")), str(d.get("display_name") or d.get("action")))
              for d in result.get("denied_actions") or [] if isinstance(d, dict)]
    if result.get("status") == "SUCCESS" and (text or denied):
        if denied:
            # En mode sans terminal, Antigravity s'arrête au premier refus : Nova dit lequel.
            text = (text + "\n\n" if text else "") + (
                f"Antigravity s'est arrêté : il voulait {', '.join(dict.fromkeys(denied))}, ce que le mode "
                f"{'Demander' if studio_mode == 'ask' else 'Auto'} ne lui permet pas sans validation. Passe en Sans "
                "limite pour le laisser faire, ou confie la tâche à Claude.")
        return {"ok": True, "result": text, "session_id": found_session,
                "duration_ms": int((time.perf_counter() - started) * 1000), "usage": result.get("usage")}
    error = "; ".join(errors) or str(result.get("error") or "") or stderr.strip()[-2000:] \
        or f"code de sortie {proc.returncode}"
    out: dict[str, Any] = {"ok": False, "error": error, "session_id": found_session}
    if (limit := ai_sessions.antigravity_limit(error)):
        limit["resets_at"] = limit.get("resets_at") or await quota_reset()
        out["limit"] = limit
    return out
