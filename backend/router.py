"""Routeur : santé des nœuds (délai strict + cache), choix du moteur, bascule sans perte de contexte."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from . import llm
from .config import Settings
from .llm import ChatChunk, Engine, EngineError, ModelMissingError

log = logging.getLogger("nova.router")


class Mode(StrEnum):
    AUTO = "auto"
    MAC_ONLY = "mac_only"
    PC_FIXE = "pc_fixe"
    CLAUDE = "claude"
    GEMINI = "gemini"
    CODEX = "codex"
    ANTIGRAVITY = "antigravity"
    # Modèle sans filtre du PC (desktop.private_model) : conversation seule, sans aucun outil ni délégation,
    # jamais envoyé à un autre moteur. Proposé seulement quand ce modèle est déclaré et le PC configuré.
    PRIVE = "prive"


@dataclass
class NodeStatus:
    online: bool = False
    latency_ms: float | None = None
    models: list[str] = field(default_factory=list)
    error: str | None = None
    checked_at: float = 0.0


@dataclass
class Route:
    engines: list[Engine]          # par ordre de préférence ; vide = rien de joignable
    desktop_offline: bool = False  # mode PC_FIXE ou Privé demandé mais PC injoignable
    local_offline: bool = False    # mode Auto : ni le Mac ni le PC ne répondent (IA Mac coupée)


@dataclass
class StreamEvent:
    kind: str                      # "engine" | "chunk" | "fallback"
    engine: Engine | None = None
    chunk: ChatChunk | None = None
    reason: str = ""
    previous: Engine | None = None


def short_model_name(model: str) -> str:
    """Nom court d'un modèle pour les badges : « hf.co/auteur/gemma-x-GGUF:Q4_K_M » -> « gemma-x »,
    « gemma4:26b » reste tel quel (l'étiquette dit la taille)."""
    model = model.strip()
    if "/" not in model:
        return model
    name = model.rsplit("/", 1)[-1].split(":", 1)[0]
    return re.sub(r"[-_.]gguf$", "", name, flags=re.I) or model


class Router:
    def __init__(self, settings: Settings, broadcast: Callable[[dict[str, Any]], Awaitable[None]]):
        self.s = settings
        self.broadcast = broadcast
        try:
            self.mode = Mode(settings.router.default_mode)
        except ValueError:
            self.mode = Mode.AUTO
        if not self.mode_available(self.mode):
            self.mode = Mode.AUTO
        self.auto_sleep = settings.router.auto_sleep_after_heavy_task
        self.desktop_model = settings.desktop.model
        self._status: dict[str, NodeStatus] = {"mac": NodeStatus(), "desktop": NodeStatus()}
        self._locks = {"mac": asyncio.Lock(), "desktop": asyncio.Lock()}
        self._desktop_active = 0
        # PC allumé par Nova (réveil réussi depuis la veille) : seule condition pour qu'il le rendorme tout seul.
        # Faux quand le PC tournait déjà (quelqu'un joue dessus, peut-être) ; remis à faux à chaque veille.
        self.desktop_woken_by_nova = False
        # Sondages du PC hors routage, mis en cache comme check() : (valeur, heure du sondage)
        self._power_alive: tuple[bool, float] = (False, 0.0)
        self._desktop_loaded: tuple[list[dict[str, Any]] | None, float] = (None, 0.0)
        self._sleep_task: asyncio.Task[None] | None = None
        self.sleep_callback: Callable[[], Awaitable[Any]] | None = None
        self.extra_status: Callable[[], dict[str, Any]] | None = None
        self.status_enricher: Callable[[dict[str, Any]], Awaitable[None]] | None = None

    def mac_engine(self) -> Engine:
        m = self.s.mac
        return Engine("mac", m.label, m.base_url.rstrip("/"), m.model, m.num_ctx, m.think, m.keep_alive)

    def desktop_engine(self, model: str | None = None) -> Engine:
        d = self.s.desktop
        return Engine("desktop", d.label, d.base_url, model or self.desktop_model, d.num_ctx, d.think, d.keep_alive)

    @property
    def private_model(self) -> str:
        """Modèle du mode Privé, vide quand le mode est indisponible (pas de modèle déclaré ou pas de PC)."""
        model = self.s.desktop.private_model.strip()
        return model if model and self.s.desktop.enabled else ""

    def private_engine(self) -> Engine:
        """Moteur du mode Privé : le PC (clé « desktop », pour l'occupation et la veille automatique), avec le
        modèle sans filtre et une étiquette qui marque chaque réponse (« Privé · nom court »)."""
        d = self.s.desktop
        model = self.private_model
        return Engine("desktop", f"Privé · {short_model_name(model)}", d.base_url, model, d.num_ctx, d.think,
                      d.keep_alive)

    def mode_available(self, mode: Mode) -> bool:
        return mode != Mode.PRIVE or bool(self.private_model)

    async def check(self, node: str, force: bool = False) -> NodeStatus:
        if node == "desktop" and not self.s.desktop.enabled:
            return NodeStatus(online=False, error="non configuré", checked_at=time.time())
        cached = self._status[node]
        if not force and time.time() - cached.checked_at < self.s.router.health_cache_s:
            return cached
        async with self._locks[node]:
            cached = self._status[node]
            if not force and time.time() - cached.checked_at < self.s.router.health_cache_s:
                return cached
            url = self.s.mac.base_url if node == "mac" else self.s.desktop.base_url
            online, latency, models, error = await llm.ping(url, self.s.router.healthcheck_timeout_ms / 1000)
            status = NodeStatus(online, latency, models, error, time.time())
            changed = status.online != cached.online
            self._status[node] = status
        if changed:
            log.info("Nœud %s : %s", node, "en ligne" if status.online else f"hors ligne ({error})")
        return status

    def mark_offline(self, node: str, reason: str) -> None:
        self._status[node] = NodeStatus(online=False, error=reason, checked_at=time.time())

    def mark_desktop_asleep(self) -> None:
        """Veille demandée : « En veille » tout de suite, sans attendre que les sondages en cache expirent."""
        now = time.time()
        self.mark_offline("desktop", "mise en veille demandée")
        self._power_alive = (False, now)
        self._desktop_loaded = ([], now)
        self.desktop_woken_by_nova = False

    def forget_desktop_loaded(self) -> None:
        """Modèle chargé ou déchargé : le prochain état relit /api/ps."""
        self._desktop_loaded = (None, 0.0)

    async def power_agent_alive(self, force: bool = False) -> bool:
        """L'agent d'alimentation du PC répond-il (GET /health, sans jeton) ? Il n'écoute que sur l'IP Tailscale
        du PC : vrai = Windows tourne et Tailscale aussi, même si Ollama est coupé."""
        alive, at = self._power_alive
        if not force and time.time() - at < self.s.router.health_cache_s:
            return alive
        try:
            resp = await llm.client().get(f"{self.s.desktop.power_url}/health",
                                          timeout=self.s.router.healthcheck_timeout_ms / 1000)
            alive = resp.status_code == 200
        except Exception:  # noqa: BLE001 - tout échec = muet
            alive = False
        self._power_alive = (alive, time.time())
        return alive

    async def desktop_loaded(self, force: bool = False) -> list[dict[str, Any]] | None:
        """Modèles en mémoire vidéo sur le PC (GET /api/ps), en cache. None : inconnu."""
        loaded, at = self._desktop_loaded
        if not force and time.time() - at < self.s.router.health_cache_s:
            return loaded
        loaded = await llm.loaded_models(self.s.desktop.base_url, self.s.router.healthcheck_timeout_ms / 1000)
        self._desktop_loaded = (loaded, time.time())
        return loaded

    async def desktop_state(self, desk: NodeStatus, force: bool = False) -> dict[str, Any]:
        """État du PC pour l'affichage, sans toucher au routage (qui ne regarde qu'Ollama, check()) :
        asleep (rien ne répond), no_ollama (Windows répond, pas Ollama), ready (Ollama prêt, modèle choisi pas
        en mémoire), loaded (modèle choisi en mémoire vidéo)."""
        if not self.s.desktop.enabled:
            return {"state": "unconfigured", "power_on": False, "loaded_models": [], "model_loaded": False,
                    "woken_by_nova": False}
        loaded: list[dict[str, Any]] = []
        if desk.online:
            power_on = True
            loaded = await self.desktop_loaded(force) or []
            model_loaded = any(llm.same_model(m["name"], self.desktop_model) for m in loaded)
            state = "loaded" if model_loaded else "ready"
        else:
            power_on = await self.power_agent_alive(force)
            model_loaded = False
            state = "no_ollama" if power_on else "asleep"
            if not power_on:
                # Le PC dort (ou a été éteint à la main) : le prochain allumage n'est plus celui de Nova.
                self.desktop_woken_by_nova = False
        return {"state": state, "power_on": power_on, "loaded_models": loaded, "model_loaded": model_loaded,
                "woken_by_nova": self.desktop_woken_by_nova}

    def _cli_available(self, name: str) -> bool:
        from .oskit import tool_path

        return bool(shutil.which(name, path=tool_path()))

    async def status_payload(self, force: bool = False) -> dict[str, Any]:
        mac, desk = await asyncio.gather(self.check("mac", force), self.check("desktop", force))
        payload: dict[str, Any] = {
            "type": "status",
            "mode": self.mode.value,
            "auto_sleep": self.auto_sleep,
            "nodes": {
                "mac": {
                    "label": self.s.mac.label,
                    "online": mac.online,
                    "latency_ms": mac.latency_ms,
                    "model": self.s.mac.model,
                    "model_installed": self.s.mac.model in mac.models or not mac.online,
                },
                "desktop": {
                    "label": self.s.desktop.label,
                    "configured": self.s.desktop.enabled,
                    "online": desk.online,
                    "latency_ms": desk.latency_ms,
                    "model": self.desktop_model,
                    "models": [m for m in [self.s.desktop.model, *self.s.desktop.alt_models]],
                    # Mode Privé : proposé dans le sélecteur seulement quand ce modèle est déclaré.
                    "private_model": self.private_model,
                    "private_label": short_model_name(self.private_model) if self.private_model else "",
                    "busy": self._desktop_active > 0,
                    "auto_sleep_pending": bool(self._sleep_task and not self._sleep_task.done()),
                    **await self.desktop_state(desk, force),
                },
                "claude": {
                    "label": "Claude Code",
                    "online": self._cli_available(self.s.claude.binary),
                    "model": self.s.claude.model or "défaut (Opus/Sonnet)",
                },
                "gemini": {
                    "label": "Gemini CLI",
                    "online": self.s.gemini.enabled and self._cli_available(self.s.gemini.binary),
                    "model": (self.s.gemini.model or "compte Google OAuth") if self.s.gemini.enabled
                    else "coupé (tâches envoyées à Claude)",
                },
                "codex": {
                    "label": "Codex",
                    "online": self.s.codex.enabled and self._cli_available(self.s.codex.binary),
                    "model": (self.s.codex.model or "compte OpenAI") if self.s.codex.enabled else "coupé",
                },
                "antigravity": {
                    "label": "Antigravity",
                    "online": self.s.antigravity.enabled and self._cli_available(self.s.antigravity.binary),
                    "model": (self.s.antigravity.model or "compte Google") if self.s.antigravity.enabled else "coupé",
                },
            },
        }
        if self.extra_status:
            payload["nodes"]["desktop"].update(self.extra_status())
        if self.status_enricher:
            await self.status_enricher(payload)
        return payload

    async def poll_forever(self) -> None:
        while True:
            try:
                await self.broadcast(await self.status_payload(force=True))
            except Exception:  # noqa: BLE001
                log.exception("Échec du sondage des nœuds")
            await asyncio.sleep(self.s.router.status_poll_s)

    async def route(self, mode: Mode) -> Route:
        if mode == Mode.MAC_ONLY:
            return Route([self.mac_engine()])
        if mode == Mode.PC_FIXE:
            desk = await self.check("desktop")
            return Route([self.desktop_engine()]) if desk.online else Route([], desktop_offline=True)
        if mode == Mode.PRIVE:
            # Un seul moteur, jamais de bascule : PC injoignable = rien n'est envoyé ailleurs.
            if not self.private_model:
                return Route([])
            desk = await self.check("desktop")
            return Route([self.private_engine()]) if desk.online else Route([], desktop_offline=True)
        desk, mac = await asyncio.gather(self.check("desktop"), self.check("mac"))
        engines: list[Engine] = []
        if desk.online:
            engines.append(self.desktop_engine())
        if mac.online:
            engines.append(self.mac_engine())
        if not engines:
            # Tentative de secours sur le Mac si Ollama vient d'être démarré
            return Route([self.mac_engine()], local_offline=True)
        return Route(engines)

    async def stream(
        self,
        route: Route,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
    ) -> AsyncIterator[StreamEvent]:
        last_error: Exception | None = None
        previous: Engine | None = None
        for engine in route.engines:
            if previous is not None:
                yield StreamEvent("fallback", engine=engine, previous=previous, reason=str(last_error))
            yield StreamEvent("engine", engine=engine)
            started = time.perf_counter()
            desktop = engine.key == "desktop"
            if desktop:
                self._desktop_begin()
            # Le PC est rendu « libre » quoi qu'il arrive : fin normale, bascule, tour annulé
            # (« Arrêter », client parti) ou exception inattendue. Sinon « occupé » restait vrai et
            # la veille automatique ne se déclenchait plus jusqu'au redémarrage.
            finished: float | None = None
            try:
                async for chunk in llm.stream_chat(
                    engine, messages, tools,
                    first_token_timeout_s=self.s.router.first_token_timeout_s,
                    idle_timeout_s=self.s.router.stream_idle_timeout_s,
                ):
                    yield StreamEvent("chunk", engine=engine, chunk=chunk)
                finished = time.perf_counter() - started
                return
            except ModelMissingError as exc:
                last_error = exc
            except EngineError as exc:
                last_error = exc
                self.mark_offline(engine.key, str(exc))
                log.warning("Bascule : %s", exc)
            finally:
                if desktop:
                    self._desktop_end(finished or 0)
            previous = engine
        raise EngineError(str(last_error) if last_error else "Aucun moteur disponible (allume Ollama Mac ou choisis Claude/Gemini)")

    @property
    def desktop_busy(self) -> bool:
        return self._desktop_active > 0

    def cancel_auto_sleep(self) -> None:
        """Réveil ou préchargement à la main : la veille automatique prévue n'a plus lieu d'être."""
        if self._sleep_task and not self._sleep_task.done():
            self._sleep_task.cancel()

    def _desktop_begin(self) -> None:
        self._desktop_active += 1
        if self._sleep_task and not self._sleep_task.done():
            self._sleep_task.cancel()

    def _desktop_end(self, duration_s: float) -> None:
        self._desktop_active = max(0, self._desktop_active - 1)
        # Jamais quand le PC tournait déjà avant que Nova s'en serve : quelqu'un joue peut-être dessus.
        if (self.auto_sleep and self.desktop_woken_by_nova and self._desktop_active == 0
                and duration_s >= self.s.router.heavy_task_min_s and self.sleep_callback):
            self._sleep_task = asyncio.create_task(self._sleep_after_idle())

    async def _sleep_after_idle(self) -> None:
        delay = self.s.router.auto_sleep_idle_s
        await self.broadcast({
            "type": "notice", "level": "info",
            "text": f"Veille automatique du PC dans {delay // 60 or delay} {'min' if delay >= 60 else 's'} sans nouvelle tâche.",
        })
        await asyncio.sleep(delay)
        if self._desktop_active == 0 and self.auto_sleep and self.desktop_woken_by_nova and self.sleep_callback:
            await self.sleep_callback()
