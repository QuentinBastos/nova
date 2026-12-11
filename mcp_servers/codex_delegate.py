"""Délégation à Codex CLI (OpenAI) : `codex exec --json`, reprise d'une session par `codex exec resume <id>`.

Codex garde ses sessions dans ~/.codex/sessions (voir backend.ai_sessions). Il n'a pas de pont de validation vers
le Studio : son bac à sable suit le mode de Nova (Demander : lecture seule ; Auto : écriture dans le dossier du
projet, sans réseau ; Sans limite : accès complet)."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import time
from collections.abc import Awaitable, Callable
from typing import Any

from backend import ai_sessions
from backend.config import expand, settings
from mcp_servers.claude_delegate import _RUNNING, _save_running, _stop_tree

OnEvent = Callable[[dict[str, Any]], Awaitable[None]]

SANDBOX = {"ask": "read-only", "auto": "workspace-write", "unrestricted": "danger-full-access"}


def _codex_binary() -> str:
    from backend.oskit import tool_path

    found = shutil.which(settings.codex.binary) or shutil.which("codex", path=tool_path())
    if not found:
        raise FileNotFoundError("CLI « codex » introuvable (brew install --cask codex)")
    return found


def _summarize(item: dict[str, Any]) -> str | None:
    kind = item.get("type")
    if kind == "command_execution" and item.get("command"):
        # « /bin/zsh -lc 'git status' » : seule la commande lancée intéresse.
        cmd = re.sub(r"^/bin/(?:ba|z)?sh\s+-l?c\s+", "", str(item["command"])).strip("'\"")
        return f"commande · {cmd[:100]}"
    if kind == "file_change":
        paths = [c.get("path", "") for c in item.get("changes") or [] if isinstance(c, dict)]
        return "fichiers · " + ", ".join(p.rsplit("/", 1)[-1] for p in paths[:4]) if paths else "fichiers modifiés"
    if kind == "mcp_tool_call":
        return f"outil · {item.get('tool') or item.get('server') or '?'}"
    if kind == "web_search":
        return f"recherche · {str(item.get('query') or '')[:80]}"
    return None


def build_argv(task: str, session_id: str | None, studio_mode: str, model: str = "") -> list[str]:
    # Une consigne qui commence par « - » serait lue comme une option.
    prompt = f" {task}" if task.startswith("-") else task
    sandbox = SANDBOX.get(studio_mode, "workspace-write")
    argv = [_codex_binary(), "exec"]
    if session_id:
        argv.append("resume")
    argv += ["--json", "--skip-git-repo-check", "-c", f'sandbox_mode="{sandbox}"']
    chosen = (model or settings.codex.model).strip()
    if chosen:
        argv += ["-m", chosen]
    if session_id:
        argv.append(session_id)
    argv.append(prompt)
    return argv


async def run_codex(working_dir: str, task: str, *, session_id: str | None = None, studio_mode: str = "auto",
                    on_event: OnEvent | None = None) -> dict[str, Any]:
    cwd = expand(working_dir or settings.codex.default_project)
    if not cwd.is_dir():
        return {"ok": False, "error": f"Dossier introuvable : {cwd}"}
    try:
        argv = build_argv(task, session_id, studio_mode)
    except FileNotFoundError as exc:
        return {"ok": False, "error": str(exc)}
    from backend.oskit import tool_path

    env = {**os.environ, "PATH": tool_path(os.environ.get("PATH"))}
    started = time.perf_counter()
    proc = await asyncio.create_subprocess_exec(
        *argv, cwd=cwd, env=env, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, limit=16 * 1024 * 1024, start_new_session=os.name == "posix",
    )
    if os.name == "posix":
        _RUNNING.add(proc.pid)
        _save_running()

    found_session = session_id
    messages: list[str] = []
    errors: list[str] = []
    usage: dict[str, Any] = {}

    async def consume() -> None:
        nonlocal found_session, usage
        assert proc.stdout is not None
        async for raw in proc.stdout:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line.startswith("{"):
                continue
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            etype = data.get("type")
            if etype == "thread.started" and data.get("thread_id"):
                found_session = data["thread_id"]
                if on_event:
                    await on_event({"kind": "session", "session_id": found_session})
            elif etype == "item.completed" and isinstance(data.get("item"), dict):
                item = data["item"]
                if item.get("type") == "agent_message" and item.get("text"):
                    messages.append(item["text"])
                    if on_event:
                        await on_event({"kind": "text", "text": item["text"].strip()[:300]})
                elif on_event and (summary := _summarize(item)):
                    await on_event({"kind": "tool", "text": summary})
            elif etype == "turn.completed":
                usage = data.get("usage") or {}
            elif etype in {"turn.failed", "error"}:
                err = data.get("error") if isinstance(data.get("error"), dict) else {}
                text = err.get("message") or data.get("message") or json.dumps(data)[:500]
                errors.append(str(text))

    try:
        await asyncio.wait_for(consume(), settings.codex.timeout_s)
        await proc.wait()
    except TimeoutError:
        await _stop_tree(proc)
        return {"ok": False, "error": f"Codex a dépassé {settings.codex.timeout_s} s", "session_id": found_session}
    except asyncio.CancelledError:
        await asyncio.shield(_stop_tree(proc))
        raise
    finally:
        _RUNNING.discard(proc.pid)
        _save_running()

    stderr = (await proc.stderr.read()).decode("utf-8", errors="replace") if proc.stderr else ""
    if errors or proc.returncode != 0 or not messages:
        error = "; ".join(errors) or stderr[-2000:] or f"code de sortie {proc.returncode}"
        out: dict[str, Any] = {"ok": False, "error": error, "session_id": found_session}
        if (limit := ai_sessions.codex_limit(error)):
            out["limit"] = limit
        return out
    return {
        "ok": True,
        "result": messages[-1],
        "session_id": found_session,
        "duration_ms": int((time.perf_counter() - started) * 1000),
        "usage": usage,
    }
