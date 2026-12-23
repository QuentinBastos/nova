"""Serveur MCP « nova-gemini » : délègue une tâche à Gemini CLI (mode headless avec ton compte Google)."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import time
from collections.abc import Awaitable, Callable
from typing import Annotated, Any

from pydantic import Field

from backend import ai_sessions
from backend.agent_events import GeminiStreamAdapter, feed
from backend.config import expand, settings
from backend.events import current_permission_mode, report_progress
from mcp_servers.claude_delegate import _RUNNING, _save_running, _stop_tree, read_lines
from mcp_servers.registry import build_fastmcp, tool

GROUP = "gemini"
OnEvent = Callable[[dict[str, Any]], Awaitable[None]]


def _gemini_binary() -> str:
    configured = settings.gemini.binary
    from backend.oskit import tool_path

    found = shutil.which(configured) or shutil.which("gemini", path=tool_path())
    if not found:
        raise FileNotFoundError("CLI « gemini » introuvable (brew install gemini-cli)")
    return found


def _summarize_tool(name: str, params: dict[str, Any]) -> str:
    for key in ("file_path", "path", "command", "query", "url", "pattern"):
        val = params.get(key)
        if isinstance(val, str) and val:
            return f"{name} · {val[:90]}"
    return name


def _failed(error: str, session_id: str | None, model: str | None) -> dict[str, Any]:
    """Échec de Gemini CLI ; un quota épuisé (429, RESOURCE_EXHAUSTED) est signalé comme limite d'utilisation :
    Nova propose alors de passer la main à Claude."""
    out: dict[str, Any] = {"ok": False, "error": error, "session_id": session_id, "model": model}
    if (limit := ai_sessions.gemini_limit(error)):
        out["limit"] = limit
    return out


def approval_for(studio_mode: str) -> str:
    """Mode de validation de Gemini CLI selon le mode du Studio : Sans limite passe en yolo ; Demander et Auto
    gardent la configuration (gemini.approval_mode, auto_edit par défaut). En headless, « default » ne laisse
    Gemini rien modifier (personne pour répondre à ses demandes) : en Demander, c'est la délégation elle-même qui
    passe par « Déléguer à Gemini CLI ? » (delegation_reason)."""
    return "yolo" if studio_mode == "unrestricted" else settings.gemini.approval_mode


def delegation_reason(working_dir: str) -> str:
    """Question posée en mode Demander avant de confier une tâche à Gemini CLI."""
    where = working_dir or settings.gemini.default_project
    return f"Déléguer à Gemini CLI dans {where} (ses modifications ne sont pas validées une à une)"


def _confirm_delegation(args: dict[str, Any], ctx: dict[str, Any]) -> str | None:
    # Seulement en Demander : en Auto, Gemini travaille dans son mode configuré comme quand tu le choisis.
    return delegation_reason(str(args.get("working_dir") or "")) if ctx.get("permission_mode") == "ask" else None


async def run_gemini(
    working_dir: str,
    task: str,
    *,
    session_id: str | None = None,
    model: str | None = None,
    approval_mode: str | None = None,
    on_event: OnEvent | None = None,
) -> dict[str, Any]:
    cwd = expand(working_dir or settings.gemini.default_project)
    if not cwd.is_dir():
        cwd = expand("~")
    streaming = on_event is not None
    mode = approval_mode or settings.gemini.approval_mode
    argv = [
        _gemini_binary(),
        "-p",
        task,
        "--output-format",
        "stream-json" if streaming else "json",
        "--approval-mode",
        mode,
    ]
    chosen_model = (model or settings.gemini.model).strip()
    if chosen_model:
        argv += ["-m", chosen_model]
    if session_id:
        argv += ["--resume", session_id]
    for inc in settings.gemini.include_directories:
        p = expand(inc)
        if p.is_dir():
            argv += ["--include-directories", str(p)]

    from backend.mcp_hub import gemini_env

    env = {**os.environ, **gemini_env()}  # serveurs MCP partagés (navigateur, mémoire) de mcp.yaml
    from backend.oskit import tool_path

    env["PATH"] = tool_path(env.get("PATH"))
    from backend.setup import cloud_env

    env.update(cloud_env())  # clés ANTHROPIC_API_KEY / GEMINI_API_KEY de l'assistant, si données

    started = time.perf_counter()
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=cwd,
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        limit=16 * 1024 * 1024,
        start_new_session=os.name == "posix",  # son propre groupe : on arrête aussi ce qu'il lance
    )
    if os.name == "posix":
        _RUNNING.add(proc.pid)
        _save_running()

    found_session: str | None = session_id
    used_model: str = chosen_model or "gemini"
    chunks: list[str] = []
    # Récit détaillé (notes, outils, sous-agents, fichiers, contexte) pour le chat : backend/agent_events.py.
    adapter = GeminiStreamAdapter(str(cwd), approval_mode=mode) if streaming else None
    final_result: dict[str, Any] | None = None
    raw_lines: list[str] = []
    errors: list[str] = []

    async def consume() -> None:
        nonlocal found_session, used_model, final_result
        async for raw in read_lines(proc, settings.gemini.timeout_s):
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            raw_lines.append(line)
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue

            if not isinstance(data, dict):
                continue
            if adapter is not None and on_event:
                for event in feed(adapter, data):
                    await on_event({"kind": "agent", "event": event})
            etype = data.get("type")
            if etype == "init":
                found_session = data.get("session_id") or found_session
                used_model = data.get("model") or used_model
                if found_session and on_event:
                    # Identifiant connu dès le départ : une session coupée pourra reprendre (--resume).
                    await on_event({"kind": "session", "session_id": found_session})
            elif etype == "message" and data.get("role") == "assistant":
                content = data.get("content") or ""
                if content:
                    chunks.append(content)
                    if on_event:
                        # Texte de la réponse, mot à mot (agent.py l'envoie en jetons au chat, à la voix, aux API).
                        await on_event({"kind": "delta", "text": content})
            elif etype == "tool_use" and on_event:
                # Le texte écrit jusque-là n'était pas la réponse : il est devenu une note du récit (adaptateur).
                await on_event({"kind": "segment_end"})
                await on_event({
                    "kind": "tool",
                    "text": _summarize_tool(data.get("tool_name", "?"), data.get("parameters") or {}),
                })
            elif etype == "error":
                msg = data.get("message") or ""
                if msg:
                    errors.append(msg)
            elif etype == "result":
                final_result = data
            elif not streaming and isinstance(data, dict) and "response" in data:
                final_result = data

    try:
        await consume()
        await proc.wait()
    except TimeoutError:
        await _stop_tree(proc)
        return {"ok": False, "error": f"Gemini CLI ne donne plus signe de vie depuis {settings.gemini.timeout_s} s", "working_dir": str(cwd)}
    except asyncio.CancelledError:
        await asyncio.shield(_stop_tree(proc))
        raise
    finally:
        _RUNNING.discard(proc.pid)  # un pid fini peut resservir : jamais de signal à un groupe qui n'est plus le nôtre
        _save_running()

    stderr = (await proc.stderr.read()).decode("utf-8", errors="replace") if proc.stderr else ""
    if adapter is not None and on_event:
        events = adapter.notice(stderr)
        if found_session:
            try:
                tokens = await asyncio.to_thread(ai_sessions.gemini_last_tokens, found_session)
            except (OSError, ValueError):
                tokens = None
            events += adapter.context_used(tokens)
        for event in events:
            await on_event({"kind": "agent", "event": event})
    # Avec le récit, les textes écrits avant un appel d'outil sont des notes : la réponse est le dernier texte.
    text = (adapter.final_text if adapter is not None else "") or "".join(chunks).strip()
    if not text and final_result:
        text = str(final_result.get("response") or "")
    if final_result and final_result.get("status") == "error":
        err = (final_result.get("error") or {}).get("message") or "; ".join(errors) or stderr
        return _failed(err[-2000:], found_session, used_model)

    ok = proc.returncode == 0 and bool(text or not errors)
    if not ok:
        err = "; ".join(errors) or stderr or "\n".join(raw_lines)
        return _failed(err[-2000:] or f"code de sortie {proc.returncode}", found_session, used_model)

    return {
        "ok": True,
        "result": text or "Terminé.",
        "session_id": found_session,
        "model": used_model,
        "duration_ms": int((time.perf_counter() - started) * 1000),
        "working_dir": str(cwd),
    }


@tool(group=GROUP, risk="write_local", confirm=_confirm_delegation)
async def delegate_to_gemini(
    task: Annotated[str, Field(description="Consigne complète pour Gemini CLI (recherche web, analyse, marketing, synthèse)")],
    working_dir: Annotated[str, Field(description="Dossier de travail optionnel")] = "",
) -> dict[str, Any]:
    """Délègue une tâche à Gemini CLI (avec ton compte Google) : veille concurrentielle, stratégie marketing,
    analyse de gros contenus ou recherche approfondie."""

    async def forward(event: dict[str, Any]) -> None:
        if event.get("kind") == "tool":   # les événements « session » et « agent » n'ont pas de texte à montrer
            await report_progress({"type": "tool", "name": "delegate_to_gemini", "state": "progress",
                                   "text": event["text"]})

    # Mode du Studio au moment de l'appel (agent.py le pose) : Sans limite passe Gemini en yolo. En Demander, la
    # délégation a déjà été validée (_confirm_delegation).
    studio = current_permission_mode.get()
    return await run_gemini(working_dir, task, on_event=forward,
                            approval_mode=approval_for(studio) if studio else None)


if __name__ == "__main__":
    build_fastmcp("nova-gemini", {GROUP}).run()
