"""API compatible Ollama, servie sous /ollama : n'importe quel client Ollama (dont l'app Jarvis
dérivée d'Enchanted) parle à Jarvis sans le savoir.

Les quatre modes de Jarvis y apparaissent comme quatre « modèles » : choisir le modèle, c'est
choisir le mode. Le routage, la bascule Mac, les outils, la mémoire et la délégation à Claude Code
restent côté Jarvis. Les confirmations de sécurité ne passent pas par ce flux : elles partent sur
le WebSocket /ws, que l'app écoute en parallèle.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse

from .router import Mode

if TYPE_CHECKING:
    from .agent import Agent

VIRTUAL_MODELS: dict[str, tuple[Mode, str]] = {
    "jarvis-auto": (Mode.AUTO, "Auto : règles, Claude, Gemini, PC fixe ou Mac"),
    "jarvis-mac": (Mode.MAC_ONLY, "Modèle local du Mac"),
    "jarvis-pc": (Mode.PC_FIXE, "PC à GPU"),
    "jarvis-claude": (Mode.CLAUDE, "Claude Code"),
    "jarvis-gemini": (Mode.GEMINI, "Gemini CLI (compte Google)"),
}
TOOL_LABELS = {
    "memory_search": "mémoire", "memory_read": "mémoire", "memory_write": "écriture mémoire", "memory_list": "mémoire",
    "clipboard_read": "presse-papier", "web_search": "web", "run_shell": "shell", "create_timer": "minuteur",
    "wake_desktop_pc": "réveil du PC", "sleep_desktop_pc": "veille du PC", "desktop_status": "état du PC",
    "delegate_to_claude_code": "Claude Code", "claude": "Claude Code",
    "delegate_to_gemini": "Gemini", "gemini": "Gemini",
    "files_list": "fichiers", "files_search": "recherche fichiers", "files_read_document": "lecture doc/PDF",
    "files_move_batch": "tri fichiers", "files_mkdir": "dossier", "files_trash": "corbeille", "list_installed_apps": "apps Mac",
    "bitwarden_status": "Bitwarden", "bitwarden_unlock": "Bitwarden", "bitwarden_search": "Bitwarden", "bitwarden_get": "Bitwarden",
    "mail_accounts": "mails", "mail_configure_account": "mails", "mail_list": "mails", "mail_read": "mail", "mail_send": "envoi mail",
    "browser_open": "navigateur", "browser_snapshot": "capture", "browser_click": "clic web", "browser_type": "saisie web", "browser_scroll": "scroll web",
}


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _mode_for(model: str) -> Mode:
    base = model.split(":")[0]
    return VIRTUAL_MODELS.get(base, (Mode.AUTO, ""))[0]


def _conversation_id(messages: list[dict[str, Any]]) -> str:
    """Identité stable d'une conversation côté client : le premier message utilisateur."""
    first = next((m.get("content", "") for m in messages if m.get("role") == "user"), "")
    return "ext-" + hashlib.sha1(first.encode("utf-8")).hexdigest()[:10]


def build_router(agent: Agent) -> APIRouter:
    api = APIRouter(prefix="/ollama")

    @api.get("/", response_class=PlainTextResponse)
    @api.head("/", response_class=PlainTextResponse)
    async def root() -> str:
        return "Jarvis is running"

    @api.get("/api/version")
    async def version() -> dict[str, str]:
        return {"version": "0.0.0-jarvis"}

    @api.get("/api/tags")
    async def tags() -> dict[str, Any]:
        stamp = _now()
        return {"models": [
            {
                "name": f"{name}:latest", "model": f"{name}:latest", "modified_at": stamp, "size": 0,
                "digest": hashlib.sha256(name.encode()).hexdigest(),
                "details": {"parent_model": "", "format": "jarvis", "family": "jarvis", "families": ["jarvis"],
                            "parameter_size": "", "quantization_level": "", "description": desc},
            }
            for name, (_mode, desc) in VIRTUAL_MODELS.items()
        ]}

    @api.post("/api/show")
    async def show(request: Request) -> dict[str, Any]:
        body = await request.json()
        name = str(body.get("model") or body.get("name") or "jarvis-auto")
        return {"modelfile": "", "parameters": "", "template": "", "capabilities": ["completion", "tools"],
                "details": {"parent_model": "", "format": "jarvis", "family": "jarvis", "families": ["jarvis"],
                            "parameter_size": "", "quantization_level": ""},
                "model_info": {"jarvis.mode": _mode_for(name).value}}

    @api.post("/api/chat")
    async def chat(request: Request) -> Any:
        body = await request.json()
        model = str(body.get("model") or "jarvis-auto")
        messages = [m for m in body.get("messages") or [] if isinstance(m, dict)]
        last_user = next((m for m in reversed(messages) if m.get("role") == "user"), None)
        if last_user is None or not str(last_user.get("content", "")).strip():
            return JSONResponse({"error": "aucun message utilisateur"}, status_code=400)

        mode = _mode_for(model)
        text = str(last_user["content"])
        cid = _conversation_id(messages)
        stream = body.get("stream", True) is not False
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

        async def send(event: dict[str, Any]) -> None:
            await queue.put(event)

        async def run() -> None:
            try:
                await agent.handle(text, cid, mode, send, history=messages)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                await queue.put({"type": "error", "text": str(exc)})
            finally:
                await queue.put(None)

        def chunk(content: str, done: bool = False, **extra: Any) -> dict[str, Any]:
            return {"model": model, "created_at": _now(), "message": {"role": "assistant", "content": content},
                    "done": done, **extra}

        async def events() -> AsyncIterator[dict[str, Any]]:
            task = asyncio.create_task(run())
            started = time.perf_counter()
            tokens = 0
            try:
                while (event := await queue.get()) is not None:
                    kind = event.get("type")
                    if kind == "token":
                        tokens += 1
                        yield chunk(event["text"])
                    elif kind == "fallback":
                        yield chunk(f"\n\n> ↯ {event.get('from')} indisponible, bascule sur {event.get('to')}\n\n")
                    elif kind == "tool" and event.get("state") in {"running", "denied"}:
                        label = TOOL_LABELS.get(event.get("name", ""), event.get("name", ""))
                        mark = "refusé" if event["state"] == "denied" else "en cours"
                        yield chunk(f"\n\n> ⚙ {label} · {mark}\n\n")
                    elif kind == "error":
                        yield chunk(f"\n\nErreur : {event.get('text')}")
                    elif kind == "done":
                        elapsed_ns = int((time.perf_counter() - started) * 1e9)
                        tps = event.get("tokens_per_s")
                        eval_count = tokens
                        eval_duration = int(eval_count / tps * 1e9) if tps else elapsed_ns
                        yield chunk("", done=True, done_reason="stop", total_duration=elapsed_ns,
                                    eval_count=eval_count, eval_duration=eval_duration,
                                    jarvis_engine=event.get("engine"), jarvis_model=event.get("model"))
            finally:
                if not task.done():
                    task.cancel()  # le client a coupé (bouton Stop) : on arrête la génération

        if stream:
            async def ndjson() -> AsyncIterator[bytes]:
                async for item in events():
                    yield (json.dumps(item, ensure_ascii=False) + "\n").encode("utf-8")

            return StreamingResponse(ndjson(), media_type="application/x-ndjson")

        content, final = "", {}
        async for item in events():
            content += item["message"]["content"]
            if item["done"]:
                final = item
        return {**final, "message": {"role": "assistant", "content": content}}

    return api
