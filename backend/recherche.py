"""Recherche globale du Studio (⌘K) : tâches, pages de notes, conversations et tickets en une seule question, sans
accents ni majuscules. Chaque source est bornée et indépendante : une source en panne (GitHub injoignable) n'empêche
pas les autres de répondre."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from . import notes, work
from .memory import normalize

log = logging.getLogger("nova.recherche")

PER_KIND = 6


def _has(needle: str, *texts: str | None) -> bool:
    return any(needle in normalize(t or "") for t in texts)


def _todos(needle: str) -> list[dict[str, Any]]:
    rows = [t for t in work.todo_list(include_done=True) if _has(needle, t.get("title"), t.get("notes"))]
    rows.sort(key=lambda t: (bool(t.get("done")), not _has(needle, t.get("title"))))   # à faire, titre d'abord
    return [{"id": t["id"], "title": t["title"], "done": bool(t.get("done")), "remind_at": t.get("remind_at") or "",
             "due": t.get("due") or "", "recur": t.get("recur") or ""} for t in rows[:PER_KIND]]


def _notes(q: str) -> list[dict[str, Any]]:
    hits = notes.search(q, limit=PER_KIND)
    names = notes.titles() if hits else {}
    return [{"id": h["id"], "title": names.get(h["id"], {}).get("title") or "Sans titre",
             "icon": names.get(h["id"], {}).get("icon") or "", "snippet": h.get("snippet") or ""} for h in hits]


async def _tickets(needle: str) -> list[dict[str, Any]]:
    if not work.settings.work.enabled:
        return []
    try:
        board = await work.ticket_board()   # tableau en cache : pas une requête GitHub par lettre tapée
    except Exception as exc:  # noqa: BLE001 - GitHub en panne : les autres résultats restent
        log.info("recherche : tickets indisponibles (%s)", exc)
        return []
    hits = [t for t in board if needle == str(t.get("number")) or needle.lstrip("#") == str(t.get("number"))
            or _has(needle, t.get("title"))]
    return [{"number": t["number"], "title": t["title"], "status": t.get("status") or ""} for t in hits[:PER_KIND]]


async def search(q: str, memory: Any) -> dict[str, Any]:
    q = " ".join((q or "").split())[:200]
    needle = normalize(q)
    if len(needle) < 2:
        return {"q": q, "todos": [], "notes": [], "conversations": [], "conversations_more": False,
                "tickets": []}
    todos, pages, convs, tickets = await asyncio.gather(
        asyncio.to_thread(_todos, needle),
        asyncio.to_thread(_notes, q),
        asyncio.to_thread(memory.list_conversations, limit=PER_KIND + 1, query=q),
        _tickets(needle),
        return_exceptions=True,
    )

    def ok(v: Any) -> list[dict[str, Any]]:
        if isinstance(v, BaseException):
            log.warning("recherche : une source a échoué (%s)", v)
            return []
        return v

    found = ok(convs)
    # `conversations_more` : il y en a d'autres, la palette les demande à /api/conversations?q=.
    return {"q": q, "todos": ok(todos), "notes": ok(pages),
            "conversations": [{"id": c["id"], "title": c.get("title") or "Sans titre", "excerpt": c.get("excerpt") or ""}
                              for c in found[:PER_KIND]],
            "conversations_more": len(found) > PER_KIND,
            "tickets": ok(tickets)}
