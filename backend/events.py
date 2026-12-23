"""Diffusion d'événements vers les clients WebSocket, et canal de progression des outils."""

from __future__ import annotations

import asyncio
import contextvars
import logging
from collections import Counter
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import WebSocket

log = logging.getLogger("nova.events")

Sender = Callable[[dict[str, Any]], Awaitable[None]]

# Un outil long (réveil du PC, Claude Code) publie sa progression ici ; l'agent
# y branche l'émetteur du tour en cours. Hors tour (serveur MCP autonome) : muet.
progress_sink: contextvars.ContextVar[Sender | None] = contextvars.ContextVar("progress_sink", default=None)
# Conversation du tour en cours : chaque demande de validation la porte, pour qu'une réponse donnée dans une
# conversation (un « oui » à la voix) ne valide jamais l'action d'une autre.
current_conversation: contextvars.ContextVar[str | None] = contextvars.ContextVar("current_conversation", default=None)
# Mode de permission du Studio (ask, auto, unrestricted) au moment où l'assistant lance un outil : une délégation
# à Claude Code ou à Gemini CLI le suit (en Demander, leurs éditions passent aussi par la validation). Hors tour
# (serveur MCP autonome) : None, l'outil garde son réglage de la configuration.
current_permission_mode: contextvars.ContextVar[str | None] = contextvars.ContextVar("current_permission_mode",
                                                                                     default=None)

# Demandes d'accord ouvertes, par conversation : une IA de code qui attend ta réponse se tait, elle n'est pas en panne.
waiting_for_user: Counter[str | None] = Counter()


async def report_progress(event: dict[str, Any]) -> None:
    sink = progress_sink.get()
    if sink is not None:
        await sink(event)


class Hub:
    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def add(self, ws: WebSocket) -> None:
        async with self._lock:
            self._clients.add(ws)

    async def remove(self, ws: WebSocket) -> None:
        async with self._lock:
            self._clients.discard(ws)

    @property
    def count(self) -> int:
        return len(self._clients)

    async def broadcast(self, event: dict[str, Any]) -> None:
        for ws in list(self._clients):
            try:
                await ws.send_json(event)
            except Exception:  # noqa: BLE001 - client parti
                await self.remove(ws)


hub = Hub()
