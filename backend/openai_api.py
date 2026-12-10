"""API compatible OpenAI, servie sous /v1, pour l'agent vocal LiveKit (et tout client OpenAI).

- POST /v1/chat/completions : le cerveau Nova (routage, outils, mémoire, Claude Code), en SSE.
  Les modes sont des modèles : nova-auto, nova-mac, nova-pc, nova-claude.
- POST /v1/audio/transcriptions : l'oreille, faster-whisper local (format Whisper).
- POST /v1/audio/speech : la voix, Kokoro local (WAV).

Confirmations de sécurité à la voix : quand une action sensible attend une réponse, le tour en cours
se termine sur la question (« … Tu confirmes ? ») et reste suspendu ; le tour suivant, s'il commence
par « oui » ou « non », tranche et fait entendre la suite. Toute autre phrase vaut refus.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response, StreamingResponse

from .ollama_api import VIRTUAL_MODELS, _mode_for, remember_conversation, resolve_conversation
from .voice import suffix_for
from .spoken import MODE_NAMES, MODE_SWITCH, NO, YES, plain

if TYPE_CHECKING:
    from .agent import Agent, ConfirmBroker
    from .router import Router
    from .voice import Voice

log = logging.getLogger("nova.openai_api")


class Turn:
    """Un tour de parole en cours : la tâche de l'agent et la file de ses événements."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self.task: asyncio.Task[None] | None = None
        self.confirm_id: str | None = None
        self.conversation_id: str | None = None


_suspended: dict[str, Turn] = {}


def build_router(agent: Agent, broker: ConfirmBroker, router: Router, voice: Voice) -> APIRouter:
    api = APIRouter(prefix="/v1")

    @api.get("/models")
    async def models() -> dict[str, Any]:
        return {"object": "list", "data": [{"id": name, "object": "model", "created": 0, "owned_by": "nova"}
                                           for name in VIRTUAL_MODELS]}

    # ------------------------------------------------------------------ oreille et voix
    @api.post("/audio/transcriptions")
    async def transcriptions(file: UploadFile = File(...), model: str = Form("whisper-1"),
                             response_format: str = Form("json"), language: str | None = Form(None)) -> Any:
        if not voice.availability()["stt"]:
            raise HTTPException(503, "faster-whisper non installé")
        data = await file.read()
        started = time.perf_counter()
        text = await voice.transcribe(data, suffix_for(file.content_type, file.filename))
        if response_format == "text":
            return Response(text, media_type="text/plain")
        body: dict[str, Any] = {"text": text}
        if response_format == "verbose_json":
            body |= {"task": "transcribe", "language": language or voice.cfg.language,
                     "duration": round(time.perf_counter() - started, 2), "segments": []}
        return body

    @api.post("/audio/speech")
    async def speech(request: Request) -> Response:
        if not voice.availability()["tts"]:
            raise HTTPException(503, "Kokoro absent")
        body = await request.json()
        text = str(body.get("input", "")).strip()
        if not text:
            raise HTTPException(400, "input vide")
        return Response(await voice.synthesize(text), media_type="audio/wav")

    @api.post("/prime")
    async def prime(request: Request) -> dict[str, Any]:
        """Appelé au début d'un appel vocal : charge Whisper et Kokoro, et met en cache le préfixe
        du prompt sur le moteur du mode courant. Le premier tour ne paie ni chargement ni relecture."""
        started = time.perf_counter()
        body = await request.json() if int(request.headers.get("content-length") or 0) else {}
        results = await asyncio.gather(voice.preload(),
                                       agent.prime(router.mode, spoken=True, greeting=body.get("greeting")),
                                       return_exceptions=True)
        for res in results:
            if isinstance(res, Exception):
                log.warning("Préchauffage partiel : %s", res)
        return {"seconds": round(time.perf_counter() - started, 2)}

    # ------------------------------------------------------------------ cerveau
    @api.post("/chat/completions")
    async def chat(request: Request) -> Any:
        body = await request.json()
        model = str(body.get("model") or "nova-auto")
        messages = [_flatten(m) for m in body.get("messages") or [] if isinstance(m, dict)]
        user_turns = [m for m in messages if m["role"] == "user" and m["content"].strip()]
        if not user_turns:
            return JSONResponse({"error": {"message": "aucun message utilisateur"}}, status_code=400)
        text = user_turns[-1]["content"].strip()
        session = request.headers.get("x-nova-session") or resolve_conversation(messages, agent.memory)
        spoken = request.headers.get("x-nova-spoken", "0") == "1"
        completion_id = f"chatcmpl-{uuid.uuid4().hex[:16]}"

        async def pieces() -> AsyncIterator[str]:
            said = plain(text)
            pending = _suspended.pop(session, None)
            if pending is not None:
                approved = bool(YES.match(said))
                if pending.confirm_id:
                    broker.resolve(pending.confirm_id, approved)
                if approved or NO.match(said):
                    async for piece in _drain(pending, session):
                        yield piece
                    return
                # Autre chose qu'un oui ou un non : refus, la suite est jetée, et on traite la phrase.
                async for _ in _drain(pending, session):
                    pass

            if m := MODE_SWITCH.search(said):
                router.mode = MODE_NAMES.get(m.group(1), router.mode)
                await router.broadcast(await router.status_payload())
                yield f"Mode {m.group(1)}."
                return

            # nova-auto suit le mode choisi (interface, voix) ; les autres modèles forcent leur mode.
            mode = router.mode if model.split(":")[0] == "nova-auto" else _mode_for(model)
            turn = Turn()
            turn.conversation_id = session

            async def on_broker(event: dict[str, Any]) -> None:
                # Seulement les demandes de CE tour : une session Claude lancée ailleurs (ticket, autre écran)
                # se valide dans le Studio, jamais par un « oui » dit à la voix.
                if event.get("type") == "confirm_request" and event.get("conversation_id") == turn.conversation_id:
                    await turn.queue.put(event)

            async def run() -> None:
                broker.listeners.append(on_broker)
                try:
                    await agent.handle(text, session, mode, turn.queue.put, history=messages, spoken=spoken)
                    remember_conversation(session, agent.memory)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    log.exception("Tour vocal en échec")
                    await turn.queue.put({"type": "token", "text": f" Erreur : {exc}"})
                finally:
                    if on_broker in broker.listeners:
                        broker.listeners.remove(on_broker)
                    await turn.queue.put(None)

            turn.task = asyncio.create_task(run())
            async for piece in _drain(turn, session):
                yield piece

        if body.get("stream", False):
            async def sse() -> AsyncIterator[bytes]:
                yield _sse(completion_id, model, {"role": "assistant", "content": ""})
                try:
                    async for piece in pieces():
                        yield _sse(completion_id, model, {"content": piece})
                finally:
                    yield _sse(completion_id, model, {}, finish="stop")
                    yield b"data: [DONE]\n\n"

            return StreamingResponse(sse(), media_type="text/event-stream")

        content = "".join([p async for p in pieces()])
        return {"id": completion_id, "object": "chat.completion", "created": int(time.time()), "model": model,
                "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}]}

    return api


async def _drain(turn: Turn, session: str) -> AsyncIterator[str]:
    """Relaie les mots de l'agent. S'arrête sur la fin du tour, ou sur une confirmation à demander :
    le tour est alors suspendu jusqu'à la réponse de l'utilisateur."""
    try:
        while (event := await turn.queue.get()) is not None:
            kind = event.get("type")
            if kind == "token":
                yield event["text"]
            elif kind == "confirm_request":
                turn.confirm_id = event["id"]
                _suspended[session] = turn
                args = event.get("args") or {}
                detail = args.get("command") or args.get("task") or args.get("path") or ""
                detail = f" : {detail}" if detail and len(str(detail)) < 120 else ""
                yield f" {event.get('reason')}{detail}. Tu confirmes ?"
                return
    except asyncio.CancelledError:
        # L'utilisateur a coupé la parole : le tour s'arrête, sauf s'il attend une confirmation.
        if _suspended.get(session) is not turn and turn.task and not turn.task.done():
            turn.task.cancel()
        raise


def _flatten(message: dict[str, Any]) -> dict[str, Any]:
    """Contenu OpenAI (texte ou liste de parties) vers le format de l'agent Nova."""
    content = message.get("content")
    if isinstance(content, list):
        content = " ".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    role = message.get("role", "user")
    return {"role": "assistant" if role == "assistant" else role, "content": str(content or "")}


def _sse(completion_id: str, model: str, delta: dict[str, Any], finish: str | None = None) -> bytes:
    chunk = {"id": completion_id, "object": "chat.completion.chunk", "created": int(time.time()), "model": model,
             "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
    return f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode("utf-8")
