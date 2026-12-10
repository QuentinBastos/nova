"""Notifications du Mac par Nova.app : elles portent son nom et son icône (la planète).

Nova.app, une fois autorisée à notifier, garde ouvert le flux GET /api/notify/stream. Le backend y pousse
chaque notification ; sans Nova.app à l'écoute (pas lancée, notifications refusées), oskit retombe sur
osascript (icône de l'Éditeur de script). Les autres processus locaux (outils MCP) passent par
POST /api/notify/desktop, qui revient ici.
"""

from __future__ import annotations

import asyncio
from typing import Any

_listeners: set[asyncio.Queue[dict[str, Any]]] = set()


def listening() -> int:
    return len(_listeners)


def subscribe() -> asyncio.Queue[dict[str, Any]]:
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=50)
    _listeners.add(queue)
    return queue


def unsubscribe(queue: asyncio.Queue[dict[str, Any]]) -> None:
    _listeners.discard(queue)


def deliver(title: str, body: str, url: str | None = None, sound: str | None = "Glass") -> bool:
    """Vrai si au moins une Nova.app à l'écoute a reçu la notification."""
    event = {"type": "notify", "title": title[:200], "body": body[:1000], "url": url, "sound": sound}
    sent = False
    for queue in list(_listeners):
        try:
            queue.put_nowait(event)
            sent = True
        except asyncio.QueueFull:
            pass
    return sent
