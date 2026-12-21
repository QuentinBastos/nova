"""Téléchargement des modèles de l'IA locale depuis le Studio (bouton « Télécharger »), au lieu d'un
« ollama pull » à taper dans un terminal : quelqu'un qui découvre Nova voit tout de suite qu'il manque le modèle,
et le récupère d'un clic.

Un seul téléchargement à la fois, sur l'Ollama de la machine maison, et seulement les modèles de sa configuration
(modèle du chat, modèle de la mémoire) : la route ne prend aucun nom de modèle.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from . import llm

log = logging.getLogger("nova.model_pull")

_state: dict[str, Any] = {"running": False, "models": [], "current": "", "completed": 0, "total": 0,
                          "error": "", "done": False}
_task: asyncio.Task[None] | None = None


def state() -> dict[str, Any]:
    return dict(_state)


def start(base_url: str, models: list[str], on_end: Callable[[], Awaitable[None]] | None = None) -> dict[str, Any]:
    """Lance le téléchargement des `models` (déjà absents) ; déjà en cours : rien de plus, l'état en cours."""
    global _task
    if _state["running"]:
        return state()
    if not models:
        raise ValueError("Rien à télécharger : les modèles de l'IA locale sont déjà là")
    _state.update(running=True, models=list(models), current=models[0], completed=0, total=0, error="", done=False)
    _task = asyncio.create_task(_run(base_url.rstrip("/"), list(models), on_end))
    return state()


async def _run(base_url: str, models: list[str], on_end: Callable[[], Awaitable[None]] | None) -> None:
    try:
        for name in models:
            _state.update(current=name, completed=0, total=0)
            await _pull(base_url, name)
        _state["done"] = True
    except Exception as exc:  # noqa: BLE001 - montré dans le Studio, en français
        log.warning("Téléchargement de %s impossible : %s", _state["current"], exc)
        _state["error"] = _message(exc)
    finally:
        _state["running"] = False
        if on_end:
            try:
                await on_end()
            except Exception:  # noqa: BLE001 - diffusion du statut : jamais une raison d'échouer
                log.exception("statut après le téléchargement")


async def _pull(base_url: str, name: str) -> None:
    layers: dict[str, tuple[int, int]] = {}
    timeout = httpx.Timeout(connect=5.0, read=600.0, write=10.0, pool=5.0)
    async with llm.client().stream("POST", f"{base_url}/api/pull", json={"model": name, "stream": True},
                                   timeout=timeout) as resp:
        if resp.status_code >= 400:
            body = (await resp.aread()).decode("utf-8", "replace")
            raise RuntimeError(llm._error_message(body) or f"HTTP {resp.status_code}")
        async for line in resp.aiter_lines():
            if not line.strip():
                continue
            try:
                data = json.loads(line)
            except ValueError:
                continue
            if not isinstance(data, dict):
                continue
            if data.get("error"):
                raise RuntimeError(str(data["error"]))
            digest, total = data.get("digest"), data.get("total")
            if isinstance(digest, str) and isinstance(total, int) and total > 0:
                done = data.get("completed")
                layers[digest] = (done if isinstance(done, int) else layers.get(digest, (0, 0))[0], total)
                _state.update(completed=sum(c for c, _t in layers.values()),
                              total=sum(t for _c, t in layers.values()))
            if data.get("status") == "success":
                return
    raise RuntimeError("téléchargement interrompu avant la fin")


def _message(exc: Exception) -> str:
    name = _state["current"]
    text = str(exc).lower()
    if isinstance(exc, httpx.ConnectError):
        return "IA locale (Ollama) injoignable : allume-la dans Machines, puis réessaie"
    if isinstance(exc, httpx.TransportError):
        return f"Téléchargement de {name} coupé (réseau ou Ollama arrêté) : réessaie, il reprend où il en était"
    if "file does not exist" in text or "not found" in text or "manifest" in text:
        return f"Modèle {name} introuvable sur ollama.com : vérifie son nom dans la configuration"
    if "no space" in text or "disk" in text:
        return f"Plus assez de place sur le disque pour {name}"
    return f"Téléchargement de {name} impossible : {str(exc)[:200]}"
