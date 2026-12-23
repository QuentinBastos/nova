"""Client Ollama minimal : chat en streaming (avec tool calling), embeddings, warm-up."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import httpx


@dataclass(frozen=True)
class Engine:
    key: str            # "mac" | "desktop"
    label: str
    base_url: str
    model: str
    num_ctx: int
    think: bool | str | None = None   # niveau (« low »…) ou oui / non, voir config.Think
    keep_alive: str = "10m"


def _options(engine: Engine) -> dict[str, Any]:
    """num_ctx + réglages propres au modèle (config.yaml → model_options, clé = préfixe du nom)."""
    from .config import settings

    opts: dict[str, Any] = {"num_ctx": engine.num_ctx}
    for prefix, extra in settings.model_options.items():
        if engine.model.startswith(prefix):
            opts.update(extra)
    return opts


class EngineError(Exception):
    """Le moteur ne répond pas (connexion, délai, coupure en cours de flux)."""

    stalled = False   # le moteur était joignable, puis s'est tu ou s'est coupé : relancer l'étape a un sens


class EngineStalled(EngineError):
    """Moteur joignable mais muet au-delà du délai, ou coupé en pleine réponse."""

    stalled = True


class ModelMissingError(EngineError):
    """Le modèle demandé n'est pas installé sur ce nœud."""


@dataclass
class ChatChunk:
    content: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    done: bool = False
    eval_count: int = 0
    eval_duration_ns: int = 0

    @property
    def tokens_per_s(self) -> float | None:
        if self.eval_count and self.eval_duration_ns:
            return round(self.eval_count / (self.eval_duration_ns / 1e9), 1)
        return None


_client: httpx.AsyncClient | None = None


def client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=httpx.Timeout(10.0, connect=3.0))
    return _client


async def close() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


# Dernière liste complète de /api/tags par adresse (nom, taille, détails, capacités) : relue par le choix des
# modèles du PC sans nouvelle requête. Gardée quand le nœud s'endort : c'est la dernière liste connue.
_tags: dict[str, list[dict[str, Any]]] = {}


def cached_tags(base_url: str) -> list[dict[str, Any]] | None:
    """Modèles installés vus au dernier sondage réussi de ce nœud. None : jamais joint depuis le démarrage."""
    return _tags.get(base_url.rstrip("/"))


async def ping(base_url: str, timeout_s: float) -> tuple[bool, float | None, list[str], str | None]:
    """GET /api/tags avec un délai strict. Renvoie (en ligne, latence ms, modèles, erreur)."""
    start = time.perf_counter()
    try:
        resp = await client().get(f"{base_url}/api/tags", timeout=timeout_s)
        resp.raise_for_status()
        latency = (time.perf_counter() - start) * 1000
        entries = [m for m in resp.json().get("models", []) if isinstance(m, dict)]
        _tags[base_url.rstrip("/")] = entries
        models = [m.get("name", "") for m in entries]
        return True, round(latency, 1), models, None
    except Exception as exc:  # noqa: BLE001 - tout échec = hors ligne
        return False, None, [], type(exc).__name__


def same_model(a: str, b: str) -> bool:
    """« gemma4 » et « gemma4:latest » désignent le même modèle pour Ollama."""
    def norm(name: str) -> str:
        return name if ":" in name else f"{name}:latest"
    return norm(a) == norm(b)


async def loaded_models(base_url: str, timeout_s: float) -> list[dict[str, Any]] | None:
    """GET /api/ps : modèles chargés en mémoire et leur place en mémoire vidéo (octets). None : Ollama muet."""
    try:
        resp = await client().get(f"{base_url}/api/ps", timeout=timeout_s)
        resp.raise_for_status()
        return [{"name": m.get("name") or m.get("model", ""), "vram_bytes": int(m.get("size_vram") or 0)}
                for m in resp.json().get("models", [])]
    except Exception:  # noqa: BLE001 - tout échec = inconnu
        return None


async def capabilities(base_url: str, model: str, timeout_s: float) -> list[str] | None:
    """POST /api/show (lecture seule) : capacités du modèle (« completion », « tools », « vision »,
    « embedding »…). None : Ollama muet ou trop ancien pour les dire."""
    try:
        resp = await client().post(f"{base_url}/api/show", json={"model": model}, timeout=timeout_s)
        resp.raise_for_status()
        caps = resp.json().get("capabilities")
        return [str(c) for c in caps] if isinstance(caps, list) else None
    except Exception:  # noqa: BLE001 - tout échec = inconnu
        return None


async def unload(base_url: str, model: str) -> None:
    """Décharge le modèle de la mémoire (keep_alive 0) : Ollama et le PC restent allumés."""
    resp = await client().post(f"{base_url}/api/generate", json={"model": model, "keep_alive": 0},
                               timeout=httpx.Timeout(30.0, connect=3.0))
    resp.raise_for_status()


async def stream_chat(
    engine: Engine,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    *,
    first_token_timeout_s: float = 45,
    idle_timeout_s: float = 30,
) -> AsyncIterator[ChatChunk]:
    """Flux /api/chat. Lève EngineError sur toute défaillance réseau ou délai."""
    payload: dict[str, Any] = {
        "model": engine.model,
        "messages": messages,
        "stream": True,
        "keep_alive": engine.keep_alive,
        "options": _options(engine),
    }
    if tools:
        payload["tools"] = tools
    if engine.think is not None:
        payload["think"] = engine.think

    for attempt in range(2):
        try:
            async for chunk in _stream_once(engine, payload, first_token_timeout_s, idle_timeout_s):
                yield chunk
            return
        except _ThinkUnsupported:
            if attempt == 0 and "think" in payload:
                payload.pop("think")
                continue
            raise EngineError(f"{engine.label} : option think refusée") from None


class _ThinkUnsupported(Exception):
    pass


async def _stream_once(
    engine: Engine, payload: dict[str, Any], first_timeout: float, idle_timeout: float
) -> AsyncIterator[ChatChunk]:
    timeout = httpx.Timeout(connect=3.0, read=None, write=10.0, pool=5.0)
    try:
        async with _within(client().stream("POST", f"{engine.base_url}/api/chat", json=payload, timeout=timeout),
                           first_timeout, engine.label) as resp:
            if resp.status_code >= 400:
                body = (await resp.aread()).decode("utf-8", "replace")
                message = _error_message(body)
                low = message.lower()
                # Modèle absent d'abord : son nom peut contenir « think » (qwen3:4b-thinking-2507), et Ollama
                # répond à think non géré par un 400 « does not support thinking », jamais par un 404.
                if resp.status_code == 404 or "not found" in low:
                    raise ModelMissingError(
                        f"{engine.model} n'est pas installé sur {engine.label} : lance « ollama pull {engine.model} »")
                if "think" in low:
                    raise _ThinkUnsupported
                raise EngineError(f"{engine.label} HTTP {resp.status_code} : {message}")

            lines = resp.aiter_lines()
            first = True
            while True:
                try:
                    line = await asyncio.wait_for(anext(lines), first_timeout if first else idle_timeout)
                except StopAsyncIteration:
                    return
                except TimeoutError as exc:
                    raise EngineStalled(f"{engine.label} ne répond plus (délai dépassé)") from exc
                if not line.strip():
                    continue
                try:
                    data = json.loads(line)
                except ValueError as exc:
                    # Ligne tronquée ou illisible (Ollama coupé en pleine réponse, proxy) : panne du moteur, avec
                    # bascule et message, jamais une exception qui casse le tour.
                    raise EngineError(f"{engine.label} : réponse illisible ({line.strip()[:80]})") from exc
                if not isinstance(data, dict):
                    raise EngineError(f"{engine.label} : réponse illisible ({line.strip()[:80]})")
                if "error" in data:
                    raise EngineError(f"{engine.label} : {data['error']}")
                first = False
                msg = data.get("message") or {}
                yield ChatChunk(
                    content=msg.get("content") or "",
                    tool_calls=msg.get("tool_calls") or [],
                    done=bool(data.get("done")),
                    eval_count=int(data.get("eval_count") or 0),
                    eval_duration_ns=int(data.get("eval_duration") or 0),
                )
    except (httpx.TransportError, httpx.TimeoutException) as exc:
        kind = EngineError if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)) else EngineStalled
        raise kind(f"{engine.label} injoignable ({type(exc).__name__})") from exc


@contextlib.asynccontextmanager
async def _within(stream: Any, seconds: float, label: str) -> AsyncIterator[httpx.Response]:
    """Ouvre le flux en attendant ses en-têtes `seconds` au plus. Ollama ne les envoie qu'une fois le modèle chargé :
    sans limite (read=None), un chargement bloqué sur le nœud laissait le tour « réfléchir » sans fin, sans bascule ni
    message."""
    try:
        resp = await asyncio.wait_for(stream.__aenter__(), seconds)
    except TimeoutError as exc:
        raise EngineStalled(f"{label} ne répond pas (pas de réponse en {int(seconds)} s)") from exc
    try:
        yield resp
    finally:
        await stream.__aexit__(None, None, None)


def _error_message(body: str) -> str:
    try:
        return str(json.loads(body).get("error", body))
    except (ValueError, AttributeError):
        return body[:300]


async def warmup(engine: Engine) -> float:
    """Charge le modèle en mémoire (prompt vide). Renvoie la durée en secondes."""
    start = time.perf_counter()
    resp = await client().post(
        f"{engine.base_url}/api/generate",
        json={"model": engine.model, "prompt": "", "keep_alive": engine.keep_alive,
              "options": _options(engine)},
        timeout=httpx.Timeout(180.0, connect=3.0),
    )
    resp.raise_for_status()
    return round(time.perf_counter() - start, 1)


async def prime(engine: Engine, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None) -> float:
    """Fait lire au modèle le début fixe du prompt (consignes + outils) (la courte réponse est jetée ; limiter la génération empêche le runner de garder le cache) :
    le runner MLX garde ce préfixe en cache, la vraie question suivante ne relit que ses propres mots."""
    start = time.perf_counter()
    payload: dict[str, Any] = {"model": engine.model, "messages": messages, "stream": False,
                               "keep_alive": engine.keep_alive,
                               "options": _options(engine)}
    if tools:
        payload["tools"] = tools
    if engine.think is not None:
        payload["think"] = engine.think
    resp = await client().post(f"{engine.base_url}/api/chat", json=payload,
                               timeout=httpx.Timeout(180.0, connect=3.0))
    resp.raise_for_status()
    return round(time.perf_counter() - start, 2)


async def embed(base_url: str, model: str, texts: list[str]) -> list[list[float]]:
    resp = await client().post(
        f"{base_url}/api/embed",
        # Petit modèle (1 Go) : gardé chargé une heure pour ne jamais retarder une réponse.
        json={"model": model, "input": texts, "keep_alive": "60m"},
        timeout=httpx.Timeout(120.0, connect=3.0),
    )
    resp.raise_for_status()
    return resp.json()["embeddings"]
