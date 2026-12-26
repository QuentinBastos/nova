"""Serveur Nova : FastAPI + WebSocket + SSE multi-appareils, switches de services, politiques de permission."""

from __future__ import annotations

import asyncio
import contextlib
import functools
import html
import ipaddress
import json
import logging
import math
import re
import shutil
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote, urlsplit

import yaml
from fastapi import FastAPI, File, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from mcp_servers import macos_tools

from . import (
    ai_sessions,
    alerts,
    apps_memory,
    desktop_notify,
    devices,
    fcm,
    flash,
    hardware,
    llm,
    maintenance,
    model_pull,
    native,
    notes,
    oskit,
    push,
    recherche,
    services,
    session_info,
    setup,
    sharing,
    skills,
    spotify,
    updater,
    work,
    worktrees,
)
from . import config as config_module
from .agent import Agent, ConfirmBroker
from .config import expand, settings
from .desktop import DesktopPower
from .events import hub
from .mcp_hub import CONFIG_FILE as _MCP_FILE
from .mcp_hub import local_file as local_mcp_file
from .mcp_hub import mcp_hub, write_client_configs
from .memory import get_store
from .ollama_api import build_router as build_ollama_router
from .openai_api import VOICE_IDLE_S, voice_live
from .openai_api import build_router as build_openai_router
from .presence import Presence
from .router import Mode, Router
from .spoken import MODE_NAMES
from .voice import STT_MISSING, TTS_MISSING, Voice, suffix_for

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s : %(message)s")
log = logging.getLogger("nova")

# Nom de modèle Ollama mémorisé (choix du Studio) : relu au démarrage seulement s'il a cette forme.
_MODEL_NAME = re.compile(r"^[A-Za-z0-9_.:/-]{1,200}$")

MODE_NAMES["gemini"] = Mode.GEMINI
MODE_NAMES["codex"] = Mode.CODEX
MODE_NAMES["antigravity"] = Mode.ANTIGRAVITY

memory = get_store()
router = Router(settings, hub.broadcast)
desktop = DesktopPower(router)
broker = ConfirmBroker(hub.broadcast, settings.security.confirm_timeout_s)
agent = Agent(settings, router, memory, broker)
voice = Voice(settings.voice)

router.presence = Presence(memory)
router.extra_status = desktop.status_extra
desktop.before_free = agent.stop_auto
router.auto_sleep = bool(memory.kv_get("auto_sleep", settings.router.auto_sleep_after_heavy_task))
# Modèle Privé choisi dans le Studio : remplace celui de la config (vide = celui de la config).
saved_private = memory.kv_get("private_model")
if isinstance(saved_private, str) and _MODEL_NAME.match(saved_private):
    router.private_override = saved_private
saved_mode = memory.kv_get("mode")
# Mode Privé mémorisé alors que son modèle a été retiré de la config : retour en Auto.
if saved_mode in {m.value for m in Mode} and router.mode_available(Mode(saved_mode)):
    router.mode = Mode(saved_mode)
saved_model = memory.kv_get("desktop_model")
# Modèle choisi parmi ceux installés sur le PC : repris tel quel (le PC dort peut-être au démarrage) ; s'il a
# disparu du PC, le routeur revient au modèle de la config dès qu'il revoit la liste du PC (keep_installed_choice).
if isinstance(saved_model, str) and _MODEL_NAME.match(saved_model):
    router.desktop_model = saved_model


def _choice_repaired(changed: dict[str, Any]) -> None:
    """Modèle choisi dans le Studio retiré du PC (router.keep_installed_choice) : le retour à la config est gardé
    d'un redémarrage à l'autre et montré tout de suite à tous les appareils."""
    for key, value in changed.items():
        memory.kv_set(key, value)
    task = asyncio.create_task(_broadcast_status())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _broadcast_status() -> None:
    await _broadcast_all(await router.status_payload())


router.on_choice_repaired = _choice_repaired
macos_tools.runtime.desktop = desktop
work.set_default_actor("nova")
alerts.setup(memory)
flash.setup(voice, memory)
spotify.setup(memory)
agent.on_turn_finished = lambda *a: alerts.schedule(alerts.turn_finished(*a))   # outils de travail appelés par le modèle local, dans ce processus
macos_tools.runtime.broadcast = hub.broadcast

_SSE_HEADERS = {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}

# Liste d'abonnés SSE (pour les clients derrière proxy HTTP/Tailscale comme le téléphone)
_sse_subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
# Connexions ouvertes par jeton (WebSocket ou file SSE), par appareil : retirer l'appareil les coupe aussitôt.
_device_conns: dict[str, set[Any]] = {}


async def _broadcast_all(event: dict[str, Any]) -> None:
    await hub.broadcast(event)
    for q in list(_sse_subscribers):
        try:
            q.put_nowait(event)
        except asyncio.QueueFull:
            pass


QUESTION_PUSH_AFTER_S = 30.0


async def _question_hook(event: dict[str, Any]) -> None:
    """Question d'une IA de code : montrée sur tous les écrans ouverts (carte du Studio) ; toujours sans réponse
    après QUESTION_PUSH_AFTER_S, elle part aussi sur le téléphone (personne ne regarde peut-être le chat)."""
    await _broadcast_all(event)
    if event.get("type") != "agent_question":
        return

    async def later() -> None:
        await asyncio.sleep(QUESTION_PUSH_AFTER_S)
        if any(q["id"] == event["id"] for q in agent.pending_questions()):
            first = (event.get("questions") or [{}])[0].get("question") or "Réponds dans le chat"
            await alerts.notify_now("Claude Code te pose une question", str(first)[:140],
                                    f"/?c={event['conversation_id']}", f"conv-{event['conversation_id']}")

    alerts.schedule(later())


agent.question_hook = _question_hook

# Rebranche hub + SSE pour les confirmations et le statut
router.broadcast = _broadcast_all
broker.broadcast = _broadcast_all
macos_tools.runtime.broadcast = _broadcast_all


async def _enrich_status(payload: dict[str, Any]) -> None:
    payload["permission_mode"] = agent.permission_mode
    payload["confirm_critical_external"] = agent.confirm_critical_external
    payload["services"] = await services.group_status()


router.status_enricher = _enrich_status


async def _auto_sleep() -> None:
    result = await desktop.sleep(force=False)
    text = (f"{settings.desktop.label} mis en veille automatiquement." if result.get("ok")
            else f"Veille automatique impossible : {result.get('error')}")
    await _broadcast_all({"type": "notice", "level": "info" if result.get("ok") else "warn", "text": text})


router.sleep_callback = _auto_sleep


CONFIRM_REMINDER_S = 60


async def _remind_confirm(event: dict[str, Any]) -> None:
    """Demande d'accord sans réponse au bout d'une minute : rappelée en notification. Elle attend, encore faut-il
    savoir qu'elle est là."""
    if event.get("type") != "confirm_request":
        return

    async def later() -> None:
        await asyncio.sleep(CONFIRM_REMINDER_S)
        if any(r["id"] == event["id"] for r in broker.pending_requests()):
            cid = event.get("conversation_id")
            await alerts.notify_now("Nova attend ton accord", str(event.get("reason") or event.get("tool") or "")[:140],
                                    f"/?c={cid}" if cid else "/", f"conv-{cid}" if cid else "nova-confirm")

    task = asyncio.create_task(later())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


@asynccontextmanager
async def lifespan(_: FastAPI):
    # IMPORTANT : aucun préchauffage automatique d'Ollama au démarrage pour économiser la RAM.
    # Ollama et la Voix démarrent uniquement quand l'utilisateur bascule leur switch.
    for key in config_module.LOCAL_UNKNOWN:
        log.warning("Réglage inconnu dans config.local.yaml, sans effet : %s (faute de frappe ?)", key)
    try:
        write_client_configs()
    except Exception as exc:  # noqa: BLE001 - mcp.yaml cassé : Nova démarre quand même, le Studio le dit
        log.warning("mcp.yaml illisible, configs MCP de Claude et Gemini non écrites : %s", exc)
    try:
        devices.ensure_app_token()
        devices.ensure_voice_token()
    except Exception:  # noqa: BLE001 - un jeton local en moins ne doit pas empêcher le démarrage
        log.exception("jeton des outils locaux")
    mcp_hub.ask_input = broker.ask_input
    broker.listeners.append(_remind_confirm)
    oskit.desktop_sink = desktop_notify.deliver   # notifications du Mac par Nova.app (icône planète)
    sharing.cleanup()   # fichiers partagés de plus de 24 h (aussi toutes les heures, reminders_forever)
    tasks = [
        asyncio.create_task(router.poll_forever(), name="poll"),
        asyncio.create_task(alerts.watch_desktop_forever(router.presence), name="desktop_watch"),
        asyncio.create_task(memory.reindex_forever(300), name="reindex"),
        # Notes (cours, réunions) : transcription puis rédaction, une à la fois ; reprises après un redémarrage.
        asyncio.create_task(notes.worker_forever(lambda: _broadcast_all({"type": "notes"}), alerts.note_ready),
                            name="notes"),
        asyncio.create_task(reminders_forever(), name="reminders"),
        asyncio.create_task(alerts.morning_forever(), name="morning"),
        asyncio.create_task(alerts.flash_forever(), name="flash"),
        asyncio.create_task(ai_resume_forever(), name="ai-resume"),
        asyncio.create_task(maintenance.backup_forever(memory), name="backup"),
        asyncio.create_task(updater.check_forever(alerts.update_available), name="update-check"),
        # Un appel vocal en cours au démarrage ne se voit qu'à sa phrase suivante : la mise à jour attendue lui
        # laisse le temps d'être vu.
        asyncio.create_task(updater.pending_forever(lambda: _busy()["text"], alerts.update_blocked,
                                                    settle_s=VOICE_IDLE_S), name="update-pending"),
        asyncio.create_task(mcp_hub.start(), name="mcp"),
        asyncio.create_task(_refresh_remote_origins(), name="origins"),   # adresse Tailscale du Studio
    ]
    log.info("Nova prêt (mode léger) sur http://%s:%s", settings.server.host, settings.server.port)
    yield
    for task in tasks:
        task.cancel()
    broker.deny_all()
    broker.listeners.remove(_remind_confirm)
    await mcp_hub.stop()
    await llm.close()
    try:
        memory.close()   # WAL reporté dans la base : une sauvegarde recopiée n'est pas écrasée au relancement
    except Exception:  # noqa: BLE001
        log.exception("fermeture de la base")


app = FastAPI(title="Nova", lifespan=lifespan)

# Garde contre les requêtes forgées par une page tierce ouverte sur le Mac ou le téléphone : un
# formulaire ou un fetch « no-cors » peut faire un POST sans corps, multipart ou texte vers le
# backend (les routes JSON sont déjà refusées sans le bon type). Ces routes-ci exigent donc un en-tête
# que seul le Studio pose (X-Nova). Les API Ollama et OpenAI (clients tiers) n'en ont pas besoin : leurs routes
# JSON refusent une requête de navigateur qui n'est pas en application/json (read_json, ollama_api.py). Sauf
# /v1/prime, qui accepte un appel sans corps : elle est gardée ici (l'agent vocal l'appelle en JSON). Seule
# /v1/audio/transcriptions (multipart) reste ouverte : un formulaire forgé y lance une transcription sans en lire
# le résultat.
_GUARDED_POST = (
    "/api/services/", "/api/desktop/", "/api/memory/reindex", "/api/voice/preload", "/v1/prime",
    "/api/tickets/", "/api/chat/", "/api/pair/", "/api/devices", "/api/notify/", "/api/backup", "/api/update",
    "/api/ai-sessions/", "/api/voice/stt", "/api/native/", "/api/share/", "/api/notes", "/api/mcp/",
    "/api/models/", "/api/flash", "/api/spotify/",
)


def _trusted_name(host: str) -> bool:
    """Nom sous lequel le backend est joint légitimement : la machine elle-même, le tailnet, le
    réseau local. Un nom de domaine public (rebinding DNS vers 127.0.0.1) ne l'est jamais."""
    host = host.strip().lower().rstrip(".")
    if host.startswith("["):  # IPv6 entre crochets
        return True
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    return host == "localhost" or "." not in host or host.endswith((".ts.net", ".local"))


def _host_name(header: str | None) -> str:
    """Nom d'hôte de l'en-tête Host, sans le port (IPv6 entre crochets gardé tel quel)."""
    value = (header or "").strip()
    if value.startswith("["):
        return value.split("]", 1)[0] + "]"
    return value.rsplit(":", 1)[0]


# Coquille de Nova Studio (Tauri) : ses pages locales, selon le système (macOS, Windows et Android).
_SHELL_ORIGINS = {("tauri", "localhost", None), ("http", "tauri.localhost", 80), ("https", "tauri.localhost", 443)}
# Adresses HTTPS du Studio sur le tailnet (`tailscale serve`, port de l'interface), lues dans `tailscale status`.
_remote_origins: set[tuple[str, str, int | None]] = set()
_remote_checked = 0.0
_REMOTE_RECHECK_S = 30


def _origin_key(url: str) -> tuple[str, str, int | None] | None:
    """(schéma, hôte, port) d'une origine, port par défaut écrit en clair ; None si elle ne se lit pas."""
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return None
    scheme, host = parts.scheme.lower(), (parts.hostname or "").lower().rstrip(".")
    if not scheme or not host:
        return None
    return scheme, host, port or {"http": 80, "https": 443}.get(scheme)


def _trusted_origin(origin: str | None) -> bool:
    """Page d'où vient une requête de navigateur : exactement le Studio (l'interface sur la machine, son adresse
    Tailscale, la coquille de Nova Studio) ou rien (client natif). Une page d'un autre port de la machine ou d'un
    autre nœud du tailnet ne pilote pas Nova avec le cookie de l'appareil."""
    if not origin:
        return True
    key = _origin_key(origin)
    if key is None:
        return False
    if key in _SHELL_ORIGINS or key in _remote_origins:
        return True
    ui = _origin_key(settings.server.ui_url)
    if ui is None:
        return False
    loopback = {"localhost", "127.0.0.1", "::1"}
    # L'interface sous ses noms locaux (127.0.0.1, localhost, [::1]), même schéma et même port.
    return key == ui or (ui[1] in loopback and key[1] in loopback and key[0] == ui[0] and key[2] == ui[2])


async def _refresh_remote_origins() -> None:
    """Relit l'adresse Tailscale du Studio (au plus toutes les 30 s) : gardée tant que le backend tourne."""
    global _remote_checked
    if time.monotonic() - _remote_checked < _REMOTE_RECHECK_S:
        return
    _remote_checked = time.monotonic()
    try:
        urls = await oskit.remote_urls(settings.server.ui_url)
    except Exception:  # noqa: BLE001 - Tailscale absent ou muet : rien de plus n'est accepté
        return
    _remote_origins.update(k for u in urls if (k := _origin_key(u)))


async def _origin_ok(origin: str | None) -> bool:
    if _trusted_origin(origin):
        return True
    if (key := _origin_key(origin or "")) and key[0] == "https" and key[1].endswith(".ts.net"):
        await _refresh_remote_origins()   # premier appel du téléphone, ou nom Tailscale changé
        return _trusted_origin(origin)
    return False


@app.middleware("http")
async def _reject_foreign_pages(request: Request, call_next: Any) -> Any:
    """Une page web quelconque ouverte sur le Mac ou le téléphone ne pilote pas Nova : ni par une
    requête forgée (Origin étranger, y compris vers les API Ollama et OpenAI), ni par rebinding DNS
    (nom d'hôte public qui pointe vers 127.0.0.1). Les clients natifs n'envoient pas d'Origin."""
    host = _host_name(request.headers.get("host"))
    if host and not _trusted_name(host):
        return JSONResponse({"detail": "Hôte non autorisé"}, status_code=403)
    if request.method not in {"GET", "HEAD", "OPTIONS"} and not await _origin_ok(request.headers.get("origin")):
        return JSONResponse({"detail": "Origine non autorisée"}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def _require_studio_header(request: Request, call_next: Any) -> Any:
    if (
        request.method == "POST"
        and request.url.path.startswith(_GUARDED_POST)
        and not request.headers.get("content-type", "").startswith("application/json")
        and request.headers.get("x-nova") != "1"
    ):
        return JSONResponse({"detail": "En-tête X-Nova requis"}, status_code=403)
    return await call_next(request)

# ---------------------------------------------------------------- appairage des appareils
# Routes ouvertes sans jeton : de quoi savoir s'il faut s'appairer, et s'appairer.
# Retour de Spotify (connexion du compte) : il arrive souvent dans un navigateur que Nova ne connaît pas (sur le
# téléphone, l'appli ouvre la page de Spotify dans Chrome). Il ne fait rien sans l'état à usage unique créé par un
# appareil appairé (« Relier mon compte »), ni sans le secret PKCE resté sur la machine maison.
_OPEN_PATHS = {"/", "/api/health", "/api/pair/status", "/api/pair/claim", "/api/pair/local", "/api/spotify/callback"}
_NATIVE_DOWNLOAD = "/api/native/download/"
_API_KEY_PATHS = ("/ollama/", "/v1/")
# Jetons limités à certaines API : clé API (clients Ollama et OpenAI) et agent vocal (~/.nova/voice_token).
_LIMITED_KINDS = {"api": _API_KEY_PATHS, "voice": ("/v1/",)}


def _kind_allows(device: dict[str, Any], path: str) -> bool:
    prefixes = _LIMITED_KINDS.get(str(device.get("kind")))
    return prefixes is None or path.startswith(prefixes)
_TAILSCALE_HEADERS = ("tailscale-user-login", "tailscale-user-name", "tailscale-headers-info")


def _is_loopback(host: str | None) -> bool:
    host = (host or "").strip().strip("[]").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _forward_chain(headers: Any) -> list[str]:
    chain = [h.strip() for h in (headers.get("x-forwarded-for") or "").split(",") if h.strip()]
    if headers.get("x-real-ip"):
        chain.append(headers["x-real-ip"].strip())
    if headers.get("forwarded"):
        chain.append("forwarded")  # relais inconnu : jamais considéré comme local
    return chain


def _native_local(conn: Any) -> bool:
    """Client natif de la machine maison : joint 127.0.0.1 directement, sans proxy ni navigateur. Une requête
    relayée par l'interface porte x-nova-ui (middleware Next) : c'est un navigateur, jamais un client natif."""
    h = conn.headers
    # Toute requête relayée par Next porte x-forwarded-host (posé par son proxy, même quand le middleware
    # n'a pas tourné) : jamais un client natif.
    return (
        not h.get("x-nova-ui")
        and "x-forwarded-host" not in h
        and "x-forwarded-proto" not in h
        and _is_loopback(conn.client.host if conn.client else None)
        and not _forward_chain(h)
        and not h.get("origin")
        and not h.get("sec-fetch-mode")
        and not any(h.get(k) for k in _TAILSCALE_HEADERS)
        and _is_loopback(_host_name(h.get("host")).strip("[]") or "localhost")
    )


def _home_browser(conn: Any) -> bool:
    """Navigateur de la machine maison : Studio relayé par l'interface, qui n'écoute que sur 127.0.0.1, sans
    autre relais. Next ne transmet pas l'adresse du navigateur : seule une interface fermée au réseau garantit
    que la requête vient de la machine elle-même. Un appareil du tailnet passe par `tailscale serve`, qui pose
    son adresse 100.x dans X-Forwarded-For et les en-têtes Tailscale-User-* (vérifié : il écrase une valeur
    forgée par le client). Next, lui, pose 127.0.0.1 dans X-Forwarded-For quand il est vide."""
    h = conn.headers
    # L'adresse d'écoute doit venir du service de l'interface (NOVA_UI_HOST) : une interface lancée sans
    # (ex. « next dev », qui écoute sur tout le réseau) n'appaire jamais sans code.
    bind = h.get("x-nova-ui-bind") or ""
    host = _host_name(h.get("x-forwarded-host") or "").strip("[]")
    return (
        settings.security.trust_local_browser
        and h.get("x-nova-ui") == "1"
        and _is_loopback(bind)
        and _is_loopback(conn.client.host if conn.client else None)
        and all(_is_loopback(x) for x in _forward_chain(h))
        and _is_loopback(host)
        and not any(h.get(k) for k in _TAILSCALE_HEADERS)
    )


def _pair_client(conn: Any) -> str:
    """Appareil qui tente un code d'appairage, pour compter ses erreurs à part. Derrière l'interface (Next)
    ou `tailscale serve`, le backend voit toujours 127.0.0.1 : on prend alors le premier relais de
    X-Forwarded-For (l'adresse 100.x posée par Tailscale, qui écrase une valeur forgée ; 127.0.0.1 posé par
    Next pour la machine maison). Cet en-tête n'est cru que d'un relais local : un client joint en direct
    est compté sous sa propre adresse."""
    peer = conn.client.host if conn.client else ""
    if _is_loopback(peer):
        chain = [h.strip() for h in (conn.headers.get("x-forwarded-for") or "").split(",") if h.strip()]
        if chain:
            return chain[0][:64]
    return peer


def _token_of(conn: Any, allow_query: bool = False) -> str | None:
    auth = conn.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    if conn.headers.get("x-nova-token"):
        return conn.headers["x-nova-token"].strip()
    if conn.cookies.get(devices.COOKIE):
        return conn.cookies[devices.COOKIE]
    if allow_query:
        return conn.query_params.get("token")
    return None


def _authorized(conn: Any, allow_query: bool = False) -> bool:
    if not settings.security.device_pairing:
        return True
    device = devices.verify(_token_of(conn, allow_query))
    if device is not None:
        # Une clé API (client Ollama ou OpenAI) n'ouvre que ces API, ni le Studio ni le WebSocket ; le jeton de
        # l'agent vocal, que /v1/.
        return _kind_allows(device, conn.url.path)
    return settings.security.trust_local_clients and _native_local(conn)


def _device_of(conn: Any, allow_query: bool = False) -> str | None:
    """Id de l'appareil appairé derrière cette connexion (None : client natif local ou appairage coupé)."""
    if not settings.security.device_pairing:
        return None
    device = devices.verify(_token_of(conn, allow_query))
    return device["id"] if device else None


def _paired(conn: Any, allow_query: bool = False) -> bool:
    """Appareil appairé (Studio, Nova.app, outils locaux avec ~/.nova/app_token), pas seulement client natif
    sans jeton : une commande lancée sur la machine (run_shell du modèle, page piégée) ne change pas la
    politique de validation et ne répond pas à une demande de validation."""
    if not settings.security.device_pairing:
        return True
    device = devices.verify(_token_of(conn, allow_query))
    return device is not None and device.get("kind") not in _LIMITED_KINDS


_PAIRED_ONLY = "Jeton d'appareil requis : seul un appareil appairé valide une action ou change la politique"


def _still_authorized(conn: Any, dev_id: str | None, allow_query: bool = False) -> bool:
    """Revérifie, sur une connexion longue, que son appareil n'a pas été retiré depuis l'ouverture. Sans
    appareil (client natif local, appairage coupé), l'accès est revérifié en entier : un jeton retiré entre la
    vérification et la lecture de l'appareil ne laisse rien passer. Un retrait fait hors de ce processus
    (devices.json édité à la main) coupe le flux SSE au prochain événement, mais le WebSocket au prochain
    message reçu seulement : il reçoit les diffusions du hub d'ici là."""
    return _authorized(conn, allow_query) if dev_id is None else _device_of(conn, allow_query) == dev_id


_MB = 1024 * 1024
_TICKET_FILE_MAX = 200 * _MB
_STT_MAX = 100 * _MB
# Toute autre requête POST (JSON, images d'une conversation en base64) : largement assez, sans laisser un client
# envoyer des gigaoctets en mémoire.
_DEFAULT_BODY_MAX = 64 * _MB


def _upload_rule(path: str) -> tuple[int, int]:
    """Taille d'envoi d'une route : (taille du fichier acceptée, marge pour l'enveloppe multipart)."""
    if path == "/api/share/files":
        return sharing.MAX_BYTES, _MB
    if path.startswith("/api/notes/") and path.endswith("/audio"):
        return notes.MAX_CHUNK, _MB
    if path.startswith("/api/notes/") and path.endswith("/import"):
        return notes.MAX_IMPORT, 16 * _MB   # import d'un enregistrement : jusqu'à 2 Go
    if path.startswith("/api/notes/") and path.endswith(("/photo", "/cover")):
        return notes.MAX_PHOTO, _MB
    if path.startswith("/api/tickets/") and path.endswith("/files"):
        return _TICKET_FILE_MAX, _MB
    if path in ("/api/voice/stt", "/v1/audio/transcriptions"):
        return _STT_MAX, _MB
    return _DEFAULT_BODY_MAX, 0


def _upload_limit(path: str) -> int:
    """Octets acceptés pour le corps d'un envoi : le fichier et son enveloppe."""
    content, margin = _upload_rule(path)
    return content + margin


def too_big_message(content_max: int) -> str:
    """« Fichier trop gros (plus de 50 Mo) » : la même phrase que le refus vienne du filtre d'entrée ou de la route,
    avec la taille du fichier (pas celle de son enveloppe)."""
    size = f"{content_max // (1024 * _MB)} Go" if content_max >= 1024 * _MB else f"{max(1, content_max // _MB)} Mo"
    return f"Fichier trop gros (plus de {size})"


def _too_big(path: str) -> JSONResponse:
    return JSONResponse({"detail": too_big_message(_upload_rule(path)[0])}, status_code=413)


@app.middleware("http")
async def _limit_uploads(request: Request, call_next: Any) -> Any:
    """Envoi de fichier trop gros refusé avant d'être lu : sinon il est écrit en entier sur le disque avant le contrôle
    de taille (fichiers partagés, pièces de ticket, images des notes). Sans taille annoncée (envoi par morceaux),
    _BodyLimit compte en lisant."""
    length = request.headers.get("content-length")
    if request.method == "POST" and length and length.isdigit() and int(length) > _upload_limit(request.url.path):
        return _too_big(request.url.path)
    return await call_next(request)


class _BodyLimit:
    """Corps d'un POST compté pendant la lecture : un envoi sans Content-Length (par morceaux) qui dépasse la
    limite de sa route est coupé et refusé (413), au lieu d'être écrit en entier sur le disque ou en mémoire."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope["method"] != "POST":
            await self.app(scope, receive, send)
            return
        limit, seen, over, started = _upload_limit(scope["path"]), 0, False, False

        async def counted() -> Any:
            nonlocal seen, over
            if over:
                return {"type": "http.disconnect"}
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > limit:
                    over = True
                    return {"type": "http.disconnect"}
            return msg

        async def guarded(msg: Any) -> None:
            nonlocal started
            if over and not started:
                return   # la réponse de la route (lecture interrompue) est remplacée par le 413 ci-dessous
            if msg["type"] == "http.response.start":
                started = True
            await send(msg)

        try:
            await self.app(scope, counted, guarded)
        except Exception:
            if not over:
                raise
        if over and not started:
            await _too_big(scope["path"])(scope, receive, send)


app.add_middleware(_BodyLimit)


@app.middleware("http")
async def _require_device(request: Request, call_next: Any) -> Any:
    """L'API et le flux exigent un appareil appairé (jeton), sauf les clients natifs de la machine maison.
    Une clé API (clients Ollama et OpenAI) n'ouvre que /ollama/ et /v1/."""
    if request.method == "OPTIONS" or request.url.path in _OPEN_PATHS:
        return await call_next(request)
    # Téléchargement de Nova Studio par l'appli elle-même (sans le cookie de l'appareil) : un ticket à usage
    # unique, demandé par un appareil appairé (POST /api/native/ticket), ouvre ce seul fichier pendant 5 min.
    if request.method == "GET" and request.url.path.startswith(_NATIVE_DOWNLOAD) and native.ticket_valid(
            request.url.path[len(_NATIVE_DOWNLOAD):], request.query_params.get("ticket")):
        return await call_next(request)
    if settings.security.device_pairing:
        device = devices.verify(_token_of(request))
        if device is not None and not _kind_allows(device, request.url.path):
            detail = ("Le jeton de l'agent vocal n'ouvre que l'API OpenAI (/v1/)" if devices.is_voice(device)
                      else "Une clé API n'ouvre que les API Ollama (/ollama/) et OpenAI (/v1/)")
            return JSONResponse({"detail": detail}, status_code=403)
    if _authorized(request):
        return await call_next(request)
    return JSONResponse({"detail": "Appareil non appairé : entre le code d'appairage", "pairing": True},
                        status_code=401, headers={"WWW-Authenticate": "Bearer"})


@app.middleware("http")
async def _studio_actor(request: Request, call_next: Any) -> Any:
    """Les écritures de tickets faites par les routes du Studio sont les tiennes (journal d'activité)."""
    path = request.url.path
    # Pièce jointe partagée depuis le téléphone vers un ticket : c'est toi aussi.
    if request.method != "GET" and (path.startswith("/api/tickets")
                                    or (path.startswith("/api/share/files/") and path.endswith("/ticket"))):
        work.acting_as("studio")
    return await call_next(request)


@app.exception_handler(RequestValidationError)
async def _validation_error(request: Request, exc: RequestValidationError) -> Any:
    """422 habituel ; si la donnée refusée ne peut pas être renvoyée (caractère Unicode isolé, « \\ud800 »),
    l'erreur part sans elle au lieu d'un 500."""
    errors = [{**e, "msg": _french_validation(e)} for e in exc.errors()]
    try:
        return JSONResponse({"detail": jsonable_encoder(errors)}, status_code=422)
    except (UnicodeError, ValueError, TypeError):
        errors = [{k: v for k, v in e.items() if k not in ("input", "ctx")} for e in errors]
        return JSONResponse({"detail": jsonable_encoder(errors)}, status_code=422)


_VALIDATION_FR = {
    "missing": "Champ obligatoire",
    "string_too_long": "Texte trop long (au plus {max_length} caractères)",
    "string_too_short": "Texte trop court (au moins {min_length} caractères)",
    "string_type": "Texte attendu",
    "int_parsing": "Nombre entier attendu",
    "int_type": "Nombre entier attendu",
    "float_parsing": "Nombre attendu",
    "float_type": "Nombre attendu",
    "bool_parsing": "Oui ou non attendu (true ou false)",
    "bool_type": "Oui ou non attendu (true ou false)",
    "greater_than_equal": "Doit valoir au moins {ge}",
    "greater_than": "Doit être plus grand que {gt}",
    "less_than_equal": "Doit valoir au plus {le}",
    "less_than": "Doit être plus petit que {lt}",
    "literal_error": "Valeur attendue : {expected}",
    "enum": "Valeur attendue : {expected}",
    "dict_type": "Objet attendu",
    "list_type": "Liste attendue",
    "json_invalid": "JSON illisible",
    "too_long": "Trop d'éléments (au plus {max_length})",
    "extra_forbidden": "Champ inconnu",
}


def _french_validation(error: dict[str, Any]) -> str:
    """Message en français pour les erreurs courantes de validation ; l'anglais de pydantic sinon."""
    template = _VALIDATION_FR.get(str(error.get("type")))
    if template is None:
        return str(error.get("msg", ""))
    try:
        return template.format(**(error.get("ctx") or {}))
    except (KeyError, IndexError, ValueError):
        return template.split(" (")[0].split(" :")[0]


@app.exception_handler(devices.DevicesUnreadable)
async def _devices_unreadable(_: Request, exc: devices.DevicesUnreadable) -> JSONResponse:
    log.error("%s", exc)
    return JSONResponse({"detail": "Liste des appareils illisible (~/.nova/devices.json) : rien n'a été modifié"},
                        status_code=503)


app.include_router(build_ollama_router(agent))
app.include_router(build_openai_router(agent, broker, router, voice))


# ====================================================================== WebSocket + SSE
@app.websocket("/ws")
async def websocket(ws: WebSocket) -> None:
    # Une page web ne doit ni lire les demandes de validation ni en approuver : le WebSocket n'est
    # ouvert qu'aux clients natifs (sans Origin) et au Studio.
    host = _host_name(ws.headers.get("host"))
    if not await _origin_ok(ws.headers.get("origin")) or (host and not _trusted_name(host)):
        await ws.close(code=1008)
        return
    if not _authorized(ws, allow_query=True):
        await ws.close(code=1008)
        return
    dev_id = _device_of(ws, allow_query=True)   # lu avant tout await, avec la vérification du jeton
    await ws.accept()
    await hub.add(ws)
    if dev_id:
        _device_conns.setdefault(dev_id, set()).add(ws)
    if not _still_authorized(ws, dev_id, allow_query=True):
        # Appareil retiré pendant l'ouverture : _drop_device_connections ne pouvait pas encore voir ce socket.
        await hub.remove(ws)
        if dev_id:
            _device_conns.get(dev_id, set()).discard(ws)
        await _close_ws(ws)
        return
    # Le WebSocket ne porte que les événements, les validations et les réglages : un tour de chat passe par
    # /api/chat (garde d'un seul tour par conversation, arrêt, reprise), jamais par ici.
    send_lock = asyncio.Lock()

    async def send(event: dict[str, Any]) -> None:
        async with send_lock:
            try:
                await ws.send_json(event)
            except Exception:  # noqa: BLE001
                pass

    try:
        await send(await router.status_payload())
        await send({"type": "voice", **voice.availability()})
        for req in broker.pending_requests():
            await send(req)
        while True:
            data = await ws.receive_json()
            if not _still_authorized(ws, dev_id, allow_query=True):
                await _close_ws(ws)   # appareil retiré : il ne valide plus rien et ne change plus rien
                break
            kind = data.get("type")
            if kind in {"confirm", "set_permission"} and settings.security.device_pairing and not dev_id:
                await send({"type": "error", "text": _PAIRED_ONLY})
            elif kind == "confirm":
                broker.resolve(
                    str(data.get("id")),
                    bool(data.get("approved")),
                    bool(data.get("always_session", False)),
                )
            elif kind == "set_mode":
                try:
                    await _set_mode(str(data.get("mode")))
                except HTTPException as exc:
                    await send({"type": "error", "text": exc.detail})
            elif kind == "set_permission":
                # Demande mal formée : une erreur en clair, jamais le socket fermé (exception non rattrapée).
                try:
                    await _set_permission(
                        data.get("permission_mode"),
                        data.get("confirm_critical_external"),
                    )
                except HTTPException as exc:
                    await send({"type": "error", "text": str(exc.detail)})
            elif kind == "ping":
                await send({"type": "pong"})
    except (WebSocketDisconnect, RuntimeError):
        pass   # client parti, ou socket déjà fermé par le retrait de son appareil (Starlette lève RuntimeError)
    finally:
        await hub.remove(ws)
        if dev_id:
            _device_conns.get(dev_id, set()).discard(ws)


async def _close_ws(ws: WebSocket) -> None:
    try:
        await ws.close(code=1008)
    except Exception:  # noqa: BLE001 - déjà fermé
        pass


async def _drop_device_connections(device_id: str) -> None:
    """Coupe les WebSocket et les flux SSE ouverts par un appareil qu'on vient de retirer."""
    for conn in _device_conns.pop(device_id, set()):
        if isinstance(conn, asyncio.Queue):
            _sse_subscribers.discard(conn)   # plus aucun événement pour lui ; gen() s'arrête au réveil
            try:
                conn.put_nowait({"type": "_revoked"})
            except asyncio.QueueFull:
                pass   # la boucle trouve la file retirée de _sse_subscribers au prochain tour
        else:
            await hub.remove(conn)
            await _close_ws(conn)


async def _set_mode(value: str) -> None:
    try:
        mode = Mode(value)
    except ValueError:
        raise HTTPException(400, f"Mode inconnu : {value}") from None
    if not router.mode_available(mode):
        raise HTTPException(400, "Mode Privé indisponible : pas de PC à GPU ou pas de desktop.private_model")
    router.mode = mode
    memory.kv_set("mode", router.mode.value)
    await _broadcast_all(await router.status_payload())


async def _set_permission(perm_mode: str | None, confirm_critical: bool | None) -> None:
    if perm_mode is not None:
        if not isinstance(perm_mode, str) or perm_mode not in {"ask", "auto", "unrestricted"}:
            raise HTTPException(400, f"Politique inconnue : {perm_mode}")
        agent.permission_mode = perm_mode
        memory.kv_set("permission_mode", perm_mode)
    if confirm_critical is not None:
        agent.confirm_critical_external = bool(confirm_critical)
        memory.kv_set("confirm_critical_external", agent.confirm_critical_external)
    await _broadcast_all(await router.status_payload())


# ====================================================================== REST & SSE (pour machine maison et téléphones via :8430)
class ModeBody(BaseModel):
    mode: str


class PermissionBody(BaseModel):
    permission_mode: str | None = None
    confirm_critical_external: bool | None = None


class ChatBody(BaseModel):
    # 200 000 caractères : un long document collé passe ; au-delà, chaque recherche relit la conversation en
    # entier et le message partirait tel quel vers le modèle.
    text: str = Field(max_length=200_000)
    conversation_id: str | None = None
    mode: str | None = None
    ticket: int | None = Field(default=None, gt=0)  # « Confier à Claude » depuis ce ticket
    again: bool = False    # question restée sans réponse (PC muet), confiée à une autre IA : elle n'est pas répétée
    skill: bool = False    # skill de Claude : ce message lui revient, quel que soit le mode (sauf Privé)
    spoken: bool = False   # conversation vocale (écouteurs) : réponse courte, sans Markdown, faite pour être lue


class ConfirmBody(BaseModel):
    approved: bool
    always_session: bool = False
    values: dict[str, Any] | None = None


class QuitAppBody(BaseModel):
    name: str


class RestoreBody(BaseModel):
    parts: list[str] = Field(max_length=10)


class AgentPermissionBody(BaseModel):
    tool_name: str
    input: dict[str, Any] = {}
    conversation_id: str | None = None   # conversation qui a lancé cette session Claude
    cwd: str | None = None               # dossier de travail de Claude (chemins relatifs, recherche sans dossier)
    tool_use_id: str | None = Field(default=None, max_length=120)   # appel de Claude (question AskUserQuestion)


class AgentAnswerBody(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=80)
    id: str = Field(min_length=1, max_length=120)   # id de la question (appel AskUserQuestion)
    answers: dict[str, str]                          # question -> réponse (choix multiples séparés par des virgules)


class AutoSleepBody(BaseModel):
    enabled: bool


class AutoCompactBody(BaseModel):
    enabled: bool


class ModelBody(BaseModel):
    model: str | None = None


class SleepBody(BaseModel):
    force: bool = False


class TtsBody(BaseModel):
    text: str


@app.get("/api/health")
async def health() -> dict[str, Any]:
    # `version` : commit de Nova en service, montré par la page « Diagnostic » de Nova Studio.
    return {"ok": True, "clients": hub.count + len(_sse_subscribers),
            "version": await asyncio.to_thread(updater.version)}


def _slug(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch.isalnum() or ch in "-_")


@app.get("/api/profile")
async def profile() -> dict[str, Any]:
    """Ce que l'interface affiche de la configuration : prénom, noms des machines, tickets."""
    w = settings.work
    return {
        "user_name": settings.user.name.strip(),
        "assistant_name": settings.user.assistant_name or "Nova",
        "machine_label": settings.mac.label,
        "desktop_label": settings.desktop.label,
        "desktop_enabled": settings.desktop.enabled,
        "tickets_enabled": w.enabled,
        "tickets_label": w.display if w.enabled else "",
        "tickets_repo": w.github_repo.strip() if w.enabled else "",
        "ticket_project": (_slug(w.display) or "perso") if w.enabled else "perso",
        "projects": w.projects or ["perso"],
    }


class PairBody(BaseModel):
    code: str = Field(default="", max_length=12)
    label: str = Field(default="", max_length=60)


def _set_device_cookie(request: Request, response: Response, token: str) -> None:
    secure = (request.headers.get("x-forwarded-proto") or request.url.scheme) == "https"
    response.set_cookie(devices.COOKIE, token, max_age=400 * 86400, httponly=True, samesite="lax",
                        secure=secure, path="/")


@app.get("/api/pair/status")
async def pair_status(request: Request) -> dict[str, Any]:
    """Faut-il s'appairer ? `local` : navigateur de la machine maison, appairé sans code."""
    device = devices.verify(_token_of(request))
    return {
        "required": settings.security.device_pairing,
        "paired": device is not None or not settings.security.device_pairing,
        "device": device,
        "local": _home_browser(request),
    }


@app.post("/api/pair/local")
async def pair_local(body: PairBody, request: Request, response: Response) -> dict[str, Any]:
    """Le navigateur de la machine maison reçoit son jeton sans code."""
    if not _home_browser(request):
        raise HTTPException(403, "Appairage automatique réservé au navigateur de la machine maison")
    # Un navigateur ne s'appaire qu'une fois (son cookie reste) : au-delà de quelques fois par heure, c'est un
    # programme de la machine qui se fabrique des jetons. Chaque appareil créé ainsi est annoncé partout.
    now = time.time()
    _local_pairs[:] = [t for t in _local_pairs if now - t < 3600]
    if len(_local_pairs) >= 3:
        raise HTTPException(429, "Trop d'appairages automatiques cette heure-ci : appaire avec un code")
    _local_pairs.append(now)
    token, device = devices.register(body.label or "Navigateur de la machine maison", "browser")
    _set_device_cookie(request, response, token)
    await _broadcast_all({"type": "notice", "level": "info",
                          "text": f"Nouvel appareil appairé sur cette machine : {device['label']}"})
    return {"ok": True, "device": device}


_local_pairs: list[float] = []


@app.post("/api/pair/claim")
async def pair_claim(body: PairBody, request: Request, response: Response) -> dict[str, Any]:
    """Un appareil entre le code affiché sur un appareil déjà appairé et reçoit son jeton."""
    got = devices.claim(body.code, body.label or "Appareil", _pair_client(request))
    if got is None:
        await asyncio.sleep(1)  # ralentit les essais au hasard (5 erreurs par appareil, le code meurt après 30)
        raise HTTPException(403, "Code faux ou expiré : affiche un nouveau code sur la machine maison")
    token, device = got
    _set_device_cookie(request, response, token)
    await _broadcast_all({"type": "notice", "level": "info", "text": f"Nouvel appareil appairé : {device['label']}"})
    return {"ok": True, "device": device}


_PAIRED_DEVICES = "Jeton d'appareil requis : seul un appareil appairé gère les appareils et les clés"


@app.post("/api/pair/code")
async def pair_code(request: Request) -> dict[str, Any]:
    """Code à 6 chiffres pour appairer un nouvel appareil (10 minutes, 5 erreurs par appareil et 30 en
    tout), avec l'adresse à ouvrir. Réservé à un appareil appairé : sinon une commande lancée sur la machine
    (run_shell du modèle) se fabriquerait un jeton complet et validerait ses propres actions."""
    if not _paired(request):
        raise HTTPException(403, _PAIRED_DEVICES)
    return {**devices.new_code(), "urls": await oskit.remote_urls(settings.server.ui_url)}


@app.get("/api/pair/code/{code_id}")
async def pair_code_state(code_id: str) -> dict[str, Any]:
    """État du code affiché (active, used, exhausted, expired, gone) : l'écran dit quand il est épuisé."""
    return {"state": devices.code_state(code_id)}


@app.get("/api/devices")
async def list_devices(request: Request) -> dict[str, Any]:
    me = devices.verify(_token_of(request))
    return {"devices": devices.listing(), "current": me["id"] if me else None}


class RenameBody(BaseModel):
    label: str = Field(min_length=1, max_length=60)


@app.patch("/api/devices/{device_id}")
async def rename_device(device_id: str, body: RenameBody, request: Request) -> dict[str, Any]:
    if not _paired(request):
        raise HTTPException(403, _PAIRED_DEVICES)
    try:
        device = devices.rename(device_id, body.label)
    except ValueError as exc:   # vide, ou fait seulement de caractères invisibles
        raise HTTPException(400, "Nom vide") from exc
    if device is None:
        raise HTTPException(404, "Appareil inconnu")
    return device


@app.delete("/api/devices/{device_id}")
async def revoke_device(device_id: str, request: Request) -> dict[str, Any]:
    if not _paired(request):
        raise HTTPException(403, _PAIRED_DEVICES)
    if any(d.get("id") == device_id and d.get("kind") in ("app", "voice") for d in devices.listing()):
        # Nova.app et la voix : sans leur appareil, plus de validation ni de réglage avant un redémarrage.
        raise HTTPException(400, "Appareil intégré à Nova : il ne se retire pas")
    if not devices.revoke(device_id):
        raise HTTPException(404, "Appareil inconnu")
    await _drop_device_connections(device_id)
    push.forget_device(device_id)   # plus de rappels ni d'alertes vers un appareil retiré
    return {"ok": True}


class ApiKeyBody(BaseModel):
    label: str = Field(default="Clé API", max_length=60)


@app.post("/api/devices/api-key")
async def create_api_key(body: ApiKeyBody, request: Request) -> dict[str, Any]:
    """Clé pour un client Ollama ou OpenAI (Authorization: Bearer <clé>), montrée une seule fois."""
    if not _paired(request):
        raise HTTPException(403, _PAIRED_DEVICES)
    token, device = devices.register(body.label.strip() or "Clé API", "api")
    return {"key": token, "device": device}


class NotifySettings(BaseModel):
    agents: bool | None = None
    morning_time: str | None = Field(default=None, max_length=5)
    flash_time: str | None = Field(default=None, max_length=5)
    morning_weekdays: bool | None = None
    flash_weekdays: bool | None = None
    desktop: bool | None = None


@app.get("/api/notify/settings")
async def get_notify_settings() -> dict[str, Any]:
    return alerts.get_settings()


@app.post("/api/notify/settings")
async def post_notify_settings(body: NotifySettings) -> dict[str, Any]:
    try:
        return alerts.save_settings(body.agents, body.morning_time, body.flash_time, body.morning_weekdays,
                                   body.flash_weekdays, body.desktop)
    except ValueError as exc:
        raise HTTPException(400, "Heure attendue sous la forme HH:MM") from exc


@app.post("/api/notify/morning")
async def notify_morning_now() -> dict[str, str]:
    """Envoie le résumé du matin tout de suite (bouton « Essayer » des Réglages)."""
    return await alerts.send_morning()


@app.post("/api/notify/flash")
async def notify_flash_now() -> dict[str, Any]:
    """Prépare le flash info en tâche de fond, puis envoie sa notification (bouton « Essayer » des Réglages)."""
    if not flash.available():
        raise HTTPException(503, "Aucune voix de Nova (Kokoro, Voxtral) n'est installée sur la machine maison")
    return {"started": flash.start(alerts.send_flash), "voice": flash.voice_name()}


# ---------------------------------------------------------------- Spotify (musique à la voix)


class SpotifyClientBody(BaseModel):
    client_id: str = Field(max_length=64)


@app.get("/api/spotify/status")
async def spotify_status() -> dict[str, Any]:
    return spotify.status()


@app.post("/api/spotify/client")
async def spotify_client(body: SpotifyClientBody) -> dict[str, Any]:
    try:
        spotify.set_client_id(body.client_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return spotify.status()


@app.get("/api/spotify/login")
async def spotify_login(origin: str) -> RedirectResponse:
    """Ouvert dans le navigateur (Réglages > Spotify) : vers la page de connexion de Spotify."""
    try:
        return RedirectResponse(spotify.login_url(origin), status_code=302)
    except spotify.SpotifyError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/spotify/callback")
async def spotify_callback(state: str = "", code: str = "", error: str = "") -> Response:
    """Retour de Spotify après « Accepter » : le compte est relié, la page le dit et ramène au Studio."""
    if error or not code:
        message, ok = f"Connexion annulée ({html.escape(error or 'pas de code')}).", False
    else:
        try:
            st = await spotify.finish_login(state, code)
            message, ok = f"Spotify est relié à Nova{' (' + html.escape(st['account']) + ')' if st['account'] else ''}.", True
        except spotify.SpotifyError as exc:
            message, ok = html.escape(str(exc)), False
    page = (f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
            f"<title>Spotify</title><body style='font:17px system-ui;background:#000;color:#fff;padding:40px'>"
            f"<h1>{'C’est fait' if ok else 'Pas relié'}</h1><p>{message}</p>"
            f"<p>Tu peux fermer cette page et revenir dans Nova.</p>")
    return Response(page, media_type="text/html", status_code=200 if ok else 400)


class SpotifyPlayBody(BaseModel):
    uri: str = Field(default="", max_length=120)
    device_id: str | None = Field(default=None, max_length=100)


class SpotifyControlBody(BaseModel):
    action: Literal["pause", "resume", "next", "previous", "volume", "shuffle", "seek", "transfer"]
    volume: int | None = Field(default=None, ge=0, le=100)
    position_ms: int | None = Field(default=None, ge=0)
    state: bool | None = None
    device_id: str | None = Field(default=None, max_length=100)


async def _spotify(call: Any) -> Any:
    try:
        return await call
    except spotify.SpotifyError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/api/spotify/player")
async def spotify_player() -> dict[str, Any]:
    return await _spotify(spotify.player())


@app.get("/api/spotify/devices")
async def spotify_devices() -> list[dict[str, Any]]:
    return await _spotify(spotify.devices())


@app.get("/api/spotify/search")
async def spotify_search(q: str = "") -> dict[str, Any]:
    return await _spotify(spotify.search_all(q))


@app.get("/api/spotify/playlists")
async def spotify_playlists() -> list[dict[str, Any]]:
    return await _spotify(spotify.playlists())


@app.post("/api/spotify/play")
async def spotify_play(body: SpotifyPlayBody) -> dict[str, Any]:
    return await _spotify(spotify.play_uri(body.uri, body.device_id))


@app.post("/api/spotify/control")
async def spotify_control(body: SpotifyControlBody) -> dict[str, Any]:
    return await _spotify(spotify.studio_control(body.action, volume=body.volume, position_ms=body.position_ms,
                                                 state=body.state, device_id=body.device_id))


@app.post("/api/spotify/forget")
async def spotify_forget() -> dict[str, Any]:
    spotify.forget()
    return spotify.status()


# ---------------------------------------------------------------- flash info parlé


@app.get("/api/flash")
async def flash_latest() -> dict[str, Any]:
    """Le dernier bulletin (vide s'il n'y en a pas), si une voix peut en lire un, et si un bulletin se prépare
    (`building`, `error` : échec du dernier)."""
    return {"voice": flash.available(), "flash": flash.latest(), **flash.state()}


@app.post("/api/flash")
async def flash_new() -> dict[str, Any]:
    """Un bulletin tout frais, en tâche de fond, sans notification (« Écouter le flash info » d'Aujourd'hui) : le
    Studio attend qu'il paraisse dans GET /api/flash."""
    if not flash.available():
        raise HTTPException(503, "Aucune voix de Nova (Kokoro, Voxtral) n'est installée sur la machine maison")
    return {"started": flash.start(), "voice": flash.voice_name()}


@app.get("/api/flash/{fid}")
async def flash_one(fid: str) -> dict[str, Any]:
    meta = flash.get(fid)
    if not meta:
        raise HTTPException(404, "Ce flash info n'est plus gardé (une semaine au plus)")
    return meta


@app.get("/api/flash/{fid}/audio")
async def flash_audio(fid: str) -> FileResponse:
    path = flash.audio_file(fid)
    if not path:
        raise HTTPException(404, "Ce flash info n'est plus gardé (une semaine au plus)")
    return FileResponse(path, media_type="audio/mpeg" if path.suffix == ".mp3" else "audio/wav")


class DesktopNotifyBody(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=1000)
    url: str | None = Field(default=None, max_length=500)
    sound: str | None = Field(default="Glass", max_length=40)


@app.post("/api/notify/desktop")
async def notify_desktop(body: DesktopNotifyBody, request: Request) -> dict[str, bool]:
    """Remise d'une notification à Nova.app pour les autres processus locaux (outils MCP)."""
    if not _native_local(request):
        raise HTTPException(403, "Réservé aux outils de la machine maison")
    return {"delivered": desktop_notify.deliver(body.title, body.body, body.url, body.sound)}


@app.get("/api/notify/stream")
async def notify_stream(request: Request) -> StreamingResponse:
    """Flux des notifications pour Nova.app (machine maison seulement) : elle les affiche avec son icône."""
    if not _native_local(request):
        raise HTTPException(403, "Réservé à Nova.app sur la machine maison")
    queue = desktop_notify.subscribe()

    async def gen() -> AsyncIterator[bytes]:
        try:
            yield b": nova\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(queue.get(), 15)
                    yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode()
                except TimeoutError:
                    yield b": keepalive\n\n"
        finally:
            desktop_notify.unsubscribe(queue)

    return StreamingResponse(gen(), media_type="text/event-stream", headers=_SSE_HEADERS)


def _private_choice() -> str:
    """Modèle Privé choisi (Studio, sinon config), même quand le PC n'est pas configuré en ce moment."""
    return (router.private_override or settings.desktop.private_model).strip()


@app.get("/api/setup")
async def get_setup() -> dict[str, Any]:
    """Assistant de premier lancement : faut-il l'afficher, valeurs actuelles et machine détectée."""
    st = setup.state()
    st["current"]["default_mode"] = router.mode.value   # le mode qui tourne (Studio), pas celui du fichier
    # Modèle Privé en service (choisi dans le Studio, sinon celui du fichier) : relancer l'assistant sans y
    # toucher ne l'efface pas.
    st["current"]["desktop"]["private_model"] = _private_choice()
    st["backup_file"] = setup.backup_path().name
    return {**st, "hardware": await hardware.detect()}


# ---------------------------------------------------------------------- connecteurs (MCP) du modèle local
class McpEnabledBody(BaseModel):
    enabled: bool


@app.get("/api/mcp")
async def mcp_list() -> dict[str, Any]:
    """Serveurs de mcp.yaml : pour qui, état pour le modèle local, outils montrés."""
    return {"servers": mcp_hub.listing(), "file": str(_MCP_FILE), "local_file": str(local_mcp_file()),
            "error": mcp_hub.config_error}


def _mcp_guard(request: Request) -> None:
    # Allumer un serveur lance un programme sur la machine : appareil appairé seulement.
    if not _paired(request):
        raise HTTPException(403, "Jeton d'appareil requis : seul un appareil appairé gère les connecteurs")


@app.post("/api/mcp/reload")
async def mcp_reload(request: Request) -> dict[str, Any]:
    _mcp_guard(request)
    try:
        servers = await mcp_hub.reload()
    except Exception as exc:  # noqa: BLE001 - mcp.yaml mal écrit : dit tel quel
        raise HTTPException(400, f"mcp.yaml illisible : {exc}") from exc
    return {"servers": servers}


@app.post("/api/mcp/{name}/restart")
async def mcp_restart(name: str, request: Request) -> dict[str, Any]:
    _mcp_guard(request)
    try:
        return await mcp_hub.restart(name)
    except KeyError as exc:
        raise HTTPException(404, "Connecteur inconnu") from exc
    except (yaml.YAMLError, OSError, ValueError) as exc:
        raise HTTPException(400, f"mcp.yaml illisible : {exc}") from exc


@app.post("/api/mcp/{name}/enabled")
async def mcp_enabled(name: str, body: McpEnabledBody, request: Request) -> dict[str, Any]:
    _mcp_guard(request)
    try:
        return await mcp_hub.set_enabled(name, body.enabled)
    except KeyError as exc:
        raise HTTPException(404, "Connecteur inconnu") from exc
    except (yaml.YAMLError, OSError, ValueError) as exc:
        raise HTTPException(400, f"mcp.yaml illisible : {exc}") from exc


# ---- Coffre (Bitwarden) : état et déverrouillage depuis les Réglages, sans passer par le modèle.
class VaultBody(BaseModel):
    action: Literal["unlock", "lock"]


# Déverrouillages en cours, par serveur : l'outil « unlock » attend la saisie du mot de passe (pop-up masquée du
# Studio), on ne bloque donc pas la requête — et on n'ouvre pas deux pop-up pour le même coffre.
_VAULT_UNLOCKS: dict[str, asyncio.Task[Any]] = {}


def _vault_server(name: str) -> None:
    try:
        st = mcp_hub.status(name)
    except KeyError as exc:
        raise HTTPException(404, "Connecteur inconnu") from exc
    if not st.get("vault"):
        raise HTTPException(404, "Ce connecteur n'est pas un coffre déverrouillable")


async def _vault_state(name: str) -> str:
    """locked | unlocked | unauthenticated | unknown, d'après l'outil « status » du serveur."""
    try:
        raw = await mcp_hub.call_tool(name, "status")
    except KeyError:
        return "unknown"
    try:
        data = json.loads(raw)
        return str(data.get("status") or "unknown") if isinstance(data, dict) else "unknown"
    except ValueError:
        return "unknown"


@app.get("/api/mcp/{name}/vault")
async def mcp_vault(name: str, request: Request) -> dict[str, str]:
    _mcp_guard(request)
    _vault_server(name)
    return {"status": await _vault_state(name)}


@app.post("/api/mcp/{name}/vault")
async def mcp_vault_set(name: str, body: VaultBody, request: Request) -> dict[str, Any]:
    _mcp_guard(request)
    _vault_server(name)
    if body.action == "lock":
        await mcp_hub.call_tool(name, "lock")
        return {"status": await _vault_state(name)}
    # unlock : déclenche la saisie du mot de passe maître (pop-up masquée). En tâche de fond : la requête n'attend
    # pas que tu tapes. Une pop-up déjà ouverte pour ce coffre suffit.
    running = _VAULT_UNLOCKS.get(name)
    if running is None or running.done():
        task = asyncio.create_task(mcp_hub.call_tool(name, "unlock"))
        _VAULT_UNLOCKS[name] = task
        task.add_done_callback(lambda t: t.cancelled() or t.exception())
    return {"started": True}


@app.get("/api/hardware")
async def get_hardware(refresh: bool = False) -> dict[str, Any]:
    """Guide « IA locale » : RAM, carte graphique, Ollama et modèle conseillé."""
    return await hardware.detect(force=refresh)


@app.post("/api/setup")
async def post_setup(body: setup.SetupBody, request: Request) -> dict[str, Any]:
    """Écrit config.local.yaml puis redémarre le backend (le service le relance avec la nouvelle config)."""
    if not _paired(request):   # config et clés cloud : pas pour une commande lancée sur la machine
        raise HTTPException(403, "Jeton d'appareil requis : seul un appareil appairé change la configuration")
    # Modèle Privé identique à celui en service (souvent choisi dans le Studio) : inchangé, il n'est ni
    # recopié dans le fichier ni retiré du Studio.
    effective_private = _private_choice()
    if body.desktop.private_model is not None and body.desktop.private_model.strip() == effective_private:
        body.desktop.private_model = None
    try:
        merged = setup.save(body, current_mode=router.mode.value, current_private=effective_private)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    # Le mode mémorisé (dernier choix du Studio) est relu au démarrage : il suit le choix de l'assistant.
    mode = (merged.get("router") or {}).get("default_mode")
    if mode in {m.value for m in Mode}:
        memory.kv_set("mode", mode)
    # Autre modèle Privé donné dans l'assistant : il remplace celui choisi dans le Studio.
    if body.desktop.private_model is not None:
        memory.kv_set("private_model", "")
    setup.schedule_restart()
    return {"ok": True, "restarting": True}


@app.get("/api/status")
async def status(fresh: bool = False) -> dict[str, Any]:
    """État des machines. Les sondes récentes (router.health_cache_s) servent : chaque page ouverte relit ce statut en
    filet toutes les 20 s, et chaque relecture interrogeait les machines. `?fresh=1` force une nouvelle sonde."""
    return await router.status_payload(force=fresh)


@app.get("/api/events")
async def sse_events(request: Request) -> StreamingResponse:
    """Flux temps réel SSE (statut des nœuds, demandes de confirmation, notices) utilisable depuis le téléphone."""
    dev_id = _device_of(request)
    if not _still_authorized(request, dev_id):
        # Appareil retiré entre le middleware et cette route : son jeton n'ouvre plus rien.
        raise HTTPException(401, "Appareil non appairé : entre le code d'appairage")
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=200)
    _sse_subscribers.add(queue)
    if dev_id:
        _device_conns.setdefault(dev_id, set()).add(queue)

    def live() -> bool:
        # Retiré de _sse_subscribers par le retrait de l'appareil, ou appareil retiré hors de ce processus.
        return queue in _sse_subscribers and _still_authorized(request, dev_id)

    async def gen() -> AsyncIterator[bytes]:
        try:
            if not live():
                return
            initial = await router.status_payload()
            if not live():
                return
            yield f"data: {json.dumps(initial, ensure_ascii=False)}\n\n".encode()
            for req in broker.pending_requests():
                yield f"data: {json.dumps(req, ensure_ascii=False)}\n\n".encode()
            # Questions d'une IA de code en attente : un écran rechargé (ou le téléphone revenu) peut y répondre.
            for req in agent.pending_questions():
                yield f"data: {json.dumps(req, ensure_ascii=False)}\n\n".encode()
            while True:
                if await request.is_disconnected() or not live():
                    break
                try:
                    ev = await asyncio.wait_for(queue.get(), 15)
                    if not live():
                        break
                    yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode()
                except TimeoutError:
                    yield b": keepalive\n\n"
        finally:
            _sse_subscribers.discard(queue)
            if dev_id:
                _device_conns.get(dev_id, set()).discard(queue)

    return StreamingResponse(gen(), media_type="text/event-stream", headers=_SSE_HEADERS)


def _refuse_while_updating() -> None:
    """Une mise à jour tourne, ou part : son redémarrage couperait un tour qui commence maintenant (le message revient
    dans le champ du Studio, à renvoyer après)."""
    if updater.blocking():
        raise HTTPException(503, updater.UPDATING)


@app.post("/api/chat")
async def chat_sse(body: ChatBody, request: Request) -> StreamingResponse:
    """Tour de chat en streaming SSE (fonctionne à travers le proxy Next.js sur machine maison et téléphone)."""
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "Message vide")
    _refuse_while_updating()
    try:
        mode = Mode(body.mode or router.mode)
    except ValueError:
        mode = router.mode

    # La conversation existe avant le tour : « Arrêter » la retrouve dès le premier instant, et un
    # second tour ne peut pas démarrer pendant qu'un premier tourne encore (session détachée).
    if _running(body.conversation_id):
        raise HTTPException(409, "Un tour est déjà en cours dans cette conversation")
    cid = memory.ensure_conversation(body.conversation_id, text)
    ticket_bound = body.ticket is not None or work.session_ticket(memory.get_meta(cid)) is not None

    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
    queue.put_nowait({"type": "conversation", "conversation_id": cid})

    async def send(ev: dict[str, Any]) -> None:
        await queue.put(ev)

    async def run() -> None:
        try:
            await agent.handle(text, cid, mode, send, spoken=body.spoken, ticket=body.ticket, skill=body.skill,
                               again=body.again)
        except asyncio.CancelledError:
            await queue.put({"type": "cancelled"})
        except Exception as exc:  # noqa: BLE001
            log.exception("Échec chat SSE")
            # Le détail (souvent technique, en anglais, ou vide pour un délai dépassé) va au journal.
            await queue.put({"type": "error", "text": f"la réponse a échoué ({type(exc).__name__}), détail dans le "
                                                      "journal de Nova"})
        finally:
            await queue.put(None)

    task = asyncio.create_task(run())
    _runs[cid] = task
    # Un tour survit à la connexion qui l'a lancé : écran du téléphone éteint, passage en 4G, onglet rechargé. Une
    # longue tâche va au bout, seul « Arrêter » (/api/chat/{cid}/stop) la coupe. Sauf à la voix : couper la parole à
    # Nova ferme le flux, et la phrase suivante doit trouver la conversation libre.
    detached = ticket_bound or not body.spoken
    _tasks.add(task)
    task.add_done_callback(_forget_run)

    dev_id = _device_of(request)

    async def gen() -> AsyncIterator[bytes]:
        try:
            while True:
                # Appareil retiré pendant la réponse (Réglages > Appareils) : le flux s'arrête là.
                if not _still_authorized(request, dev_id):
                    break
                # Un tour peut se taire longtemps (validation en attente, longue commande, modèle qui se charge) :
                # sans signe de vie, le proxy du Studio coupe le flux au bout de 30 s et le tour est annulé.
                try:
                    ev = await asyncio.wait_for(queue.get(), 15)
                except TimeoutError:
                    if await request.is_disconnected():
                        break
                    yield b": keepalive\n\n"
                    continue
                if ev is None:
                    break
                if await request.is_disconnected():
                    break
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode()
        finally:
            if not detached and not task.done():
                task.cancel()

    return StreamingResponse(gen(), media_type="text/event-stream", headers=_SSE_HEADERS)


class ReplyBody(BaseModel):
    text: str = Field(min_length=1, max_length=8000)


@app.post("/api/chat/{cid}/reply")
async def chat_reply(cid: str, body: ReplyBody) -> dict[str, Any]:
    """Réponse écrite dans une notification « attend ta réponse » (appli Android) : le tour part détaché, sans
    flux à suivre ; le Studio le montre comme les autres. Mode choisi dans le Studio (« Mac seulement » reste
    sur le Mac) ; en automatique, la réponse retourne à l'IA qui a posé la question (agent.handle). Personne ne
    regarde : une demande d'accord part en notification, et la fin du tour est notifiée quelle que soit sa
    durée (alerts.turn_finished)."""
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "Message vide")
    if not memory.has_conversation(cid):
        raise HTTPException(404, "Conversation introuvable")
    _refuse_while_updating()
    if _running(cid):
        raise HTTPException(409, "Un tour est déjà en cours dans cette conversation")

    # Conversation du mode Privé : la réponse y reste, quel que soit le mode choisi depuis.
    mode = Mode.PRIVE if memory.get_meta(cid).get("private") and router.mode_available(Mode.PRIVE) else router.mode

    async def ignore(_ev: dict[str, Any]) -> None:
        return None

    async def ask_on_phone(ev: dict[str, Any]) -> None:
        # Demande d'accord de ce tour : elle expirerait en refus sans que personne ne la voie.
        if ev.get("type") == "confirm_request" and ev.get("conversation_id") == cid:
            await alerts.notify_now("Nova attend ton accord", str(ev.get("reason") or ev.get("tool") or "")[:140],
                                    f"/?c={cid}", f"conv-{cid}")

    async def run() -> None:
        memory.set_meta(cid, notify_next=True)
        broker.listeners.append(ask_on_phone)
        try:
            await agent.handle(text, cid, mode, ignore)
        except asyncio.CancelledError:
            pass
        except Exception:  # noqa: BLE001
            log.exception("Réponse depuis une notification")
        finally:
            broker.listeners.remove(ask_on_phone)

    task = asyncio.create_task(run())
    _runs[cid] = task
    _tasks.add(task)
    task.add_done_callback(_forget_run)
    return {"ok": True, "conversation_id": cid}


# Tours de chat en cours, par conversation (bouton « Arrêter »), et références fortes vers les
# tâches détachées (sans elles, le ramasse-miettes peut couper une tâche que plus rien ne tient).
_runs: dict[str, asyncio.Task[None]] = {}
_tasks: set[asyncio.Task[None]] = set()


def _forget_run(task: asyncio.Task[None]) -> None:
    _tasks.discard(task)
    for cid, t in list(_runs.items()):
        if t is task:
            _runs.pop(cid, None)


class AddBody(BaseModel):
    id: str = Field(pattern=r"^[A-Za-z0-9-]{8,64}$")
    text: str = Field(min_length=1, max_length=100_000)


@app.post("/api/chat/{cid}/add")
async def add_to_chat(cid: str, body: AddBody) -> dict[str, bool]:
    """Message envoyé pendant que Nova répond dans cette conversation : lu en route, ou à la fin (agent.add_to_turn).
    409 si le tour vient de finir : le Studio l'envoie alors normalement."""
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "Message vide")
    if not await agent.add_to_turn(cid, body.id, text):
        raise HTTPException(409, "Aucun tour en cours dans cette conversation")
    return {"ok": True}


@app.delete("/api/chat/{cid}/add/{item_id}")
async def remove_from_chat(cid: str, item_id: str) -> dict[str, Any]:
    """Message repris avant d'être lu par Nova, ou resté non lu à la fin du tour : son texte, rendu une seule fois.
    `ok` faux s'il a été lu, ou déjà repris."""
    text = await agent.remove_added(cid, item_id)
    return {"ok": text is not None, "text": text or ""}


@app.post("/api/chat/{cid}/stop")
async def stop_chat(cid: str) -> dict[str, bool]:
    """Arrête le tour en cours de cette conversation (y compris une session Claude détachée)."""
    # Les validations en attente de ce tour (Claude Code les demande hors du tour) tombent avec lui.
    denied = broker.deny_conversation(cid)
    task = _runs.get(cid)
    if task is None or task.done():
        return {"ok": bool(denied)}
    task.cancel()
    return {"ok": True}


@app.post("/api/confirm/{cid}")
async def confirm_action(cid: str, body: ConfirmBody, request: Request) -> dict[str, Any]:
    if not _paired(request):
        raise HTTPException(403, _PAIRED_ONLY)
    ok = broker.resolve(cid, body.approved, body.always_session, body.values)
    return {"ok": ok}


@app.get("/api/clock")
async def clock() -> dict[str, Any]:
    """Heure de référence des rappels : le téléphone compte « aujourd'hui » à l'heure du Mac."""
    return {"tz": oskit.timezone_name(), "now": time.time()}


@app.get("/api/activity")
async def activity() -> list[dict[str, Any]]:
    """Ce que Nova fait en ce moment, par conversation (point animé et barre d'état du Studio)."""
    return list(agent.activity.values())


@app.get("/api/health/details")
async def health_details() -> dict[str, Any]:
    """État de santé (Réglages) : services, erreurs récentes, quota GitHub, disque, sauvegardes."""
    return await maintenance.health(memory)


@app.post("/api/backup")
async def backup_now() -> dict[str, Any]:
    """Sauvegarde immédiate (bouton des Réglages) ; sinon elle part chaque nuit à 3 h 30."""
    try:
        return await asyncio.to_thread(maintenance.backup_now, memory)
    except Exception as exc:  # noqa: BLE001 - erreur notée par backup_now, montrée telle quelle dans les Réglages
        log.exception("sauvegarde à la demande")
        raise HTTPException(500, f"Sauvegarde impossible : {exc}") from exc


class MirrorBody(BaseModel):
    path: str = Field(max_length=1000)


@app.put("/api/backups/mirror")
async def set_backup_mirror(body: MirrorBody, request: Request) -> dict[str, Any]:
    """Dossier où recopier chaque sauvegarde (disque externe, NAS, dossier synchronisé) ; vide = plus de copie.
    Appareils appairés seulement : un programme de la machine ne détourne pas les sauvegardes ailleurs. La
    dernière sauvegarde y est recopiée tout de suite, pour vérifier que ça marche."""
    if not _paired(request):
        raise HTTPException(403, _PAIRED_ONLY)
    path = body.path.strip()
    if not path:
        memory.kv_set(maintenance.MIRROR_KEY, "")
        memory.kv_set(maintenance.MIRROR_STATE_KEY, None)
        return {"path": ""}
    try:
        # Hors de la boucle : un NAS qui ne répond plus bloquerait sinon tout Nova pendant la vérification.
        path = await asyncio.to_thread(maintenance.check_mirror, path)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    memory.kv_set(maintenance.MIRROR_KEY, path)
    last = [b for b in maintenance.backups() if not b["safety"]]
    if last:
        await asyncio.to_thread(maintenance.mirror_after_backup, {"day": last[0]["day"]}, memory)
    return {"path": path, **(memory.kv_get(maintenance.MIRROR_STATE_KEY) or {})}


@app.post("/api/backups/{day}/restore")
async def restore_backup(day: str, body: RestoreBody, request: Request) -> dict[str, Any]:
    """Restaure des parties d'une sauvegarde (Réglages > Entretien) : todo, conversations, notes. L'état actuel est
    sauvegardé d'abord. Réservé aux appareils appairés : une commande lancée sur la machine (run_shell du modèle,
    page piégée) n'efface pas tes données par une vieille copie."""
    if not _paired(request):
        raise HTTPException(403, "Jeton d'appareil requis : seul un appareil appairé restaure une sauvegarde")
    # Conversations ou notes : l'index de la mémoire est dans la base restaurée, et les notes en font partie.
    # Une indexation en cours écrirait, après la restauration, des morceaux calculés avant ; on l'attend, on la
    # bloque pendant la restauration, puis on réindexe d'après les fichiers vraiment présents.
    touches_index = bool({"conversations", "notes"} & set(body.parts))
    try:
        if touches_index:
            try:
                async with memory._index_lock:
                    result = await asyncio.to_thread(maintenance.restore, day, body.parts, memory)
            finally:
                alerts.schedule(memory.reindex())   # même après un échec à mi-chemin (une partie déjà remise)
        else:
            result = await asyncio.to_thread(maintenance.restore, day, body.parts, memory)
        if "notes" in result.get("restored", []):
            # Notes restaurées en file ou en cours de traitement : remises dans la file (sinon bloquées jusqu'au
            # prochain redémarrage, sans pouvoir être relancées ni supprimées).
            notes.resume_pending()
        if "todo" in result.get("restored", []):
            await _work_changed("todo")   # Todo et Aujourd'hui relus sur tous les appareils
        return result
    except maintenance.RestoreError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - message montré tel quel dans les Réglages
        log.exception("restauration du %s", day)
        raise HTTPException(500, f"Restauration impossible : {exc}") from exc


# Moteurs des IA de code (activité d'un tour) : une session y tourne, pas une simple réponse.
_SESSION_ENGINES = {"Claude Code", "Codex", "Antigravity", "Gemini CLI"}


def _busy(voice_counts: bool = True) -> dict[str, Any]:
    """Travail que le redémarrage de fin de mise à jour couperait : tours en cours (sessions « Confier à Claude »
    comprises) et conversation vocale (ses tours portent l'identifiant livekit-<salle>-<appel>, et elle reste comptée
    quelques minutes après sa dernière phrase, openai_api.voice_live). Une reconstruction de Nova Studio compte
    aussi : la mise à jour ne part pas pendant ce temps (updater.guards), elle peut seulement l'attendre.
    `voice_counts` : faux pour « quand même », qui coupe l'appel. Relu aussi depuis le fil qui lance update.sh :
    copies d'abord (sans itérer sur des dictionnaires que la boucle modifie)."""
    runs, activity = list(_runs.items()), dict(agent.activity)
    live = {cid for cid, t in runs if not t.done()} | set(activity) | set(_moving)
    work_cids = {cid for cid in live if not cid.startswith("livekit-")}
    voice = voice_counts and (len(live) > len(work_cids) or voice_live())
    # Sessions d'IA de code seulement : un tour de ticket sur un autre moteur (routeur, modèle local) reste une
    # tâche. « Confier à Claude » démarre avant que le moteur soit connu : Claude Code par défaut.
    acts = [activity.get(cid, {}) for cid in work_cids]
    engines = [a.get("engine") or "Claude Code" for a in acts
               if a.get("engine") in _SESSION_ENGINES or (not a.get("engine") and a.get("ticket") is not None)]
    tasks, sessions = len(work_cids), len(engines)
    parts = []
    if tasks:
        text = f"{tasks} tâche{'s' if tasks > 1 else ''}"
        if sessions:
            names = set(engines)
            name = names.pop() if len(names) == 1 else "d'IA de code"
            text += f" (dont {sessions} session{'s' if sessions > 1 else ''} {name})"
        parts.append(text)
    if voice:
        parts.append("une conversation vocale")
    build = native.build_status().get("state") == "running"
    if build:
        parts.append("la reconstruction de Nova Studio")
    # « 2 tâches (dont 1 session Claude Code), une conversation vocale et la reconstruction de Nova Studio ».
    text = f"{', '.join(parts[:-1])} et {parts[-1]}" if len(parts) > 1 else "".join(parts)
    return {"count": tasks + int(voice) + int(build), "tasks": tasks, "sessions": sessions, "voice": voice,
            "build": build, "text": text}


class UpdateBody(BaseModel):
    # now : tout de suite (refusé si Nova travaille) ; idle : dès que plus rien ne tourne ; force : arrête d'abord
    # les tours et les sessions en cours.
    mode: Literal["now", "idle", "force"] = "now"


async def _stop_all_turns(timeout: float = 15) -> None:
    """« Mettre à jour quand même » : arrête chaque tour et chaque session comme le bouton « Arrêter » (annulation
    de sa tâche), ceux du Studio comme ceux du WebSocket, de /v1, de /ollama et de la voix (agent.turns), et attend
    qu'ils aient fini de s'arrêter (état des tickets, processus des IA de code). Un tour encore en route après le
    délai pourrait écrire dans le dépôt de Nova pendant la mise à jour : rien ne part. Délai court : la demande
    entière (git status compris) doit répondre avant les 30 s du proxy de Next.js, sans quoi le Studio annoncerait
    un échec pendant que la mise à jour part."""
    tasks = {t for t in _runs.values() if not t.done()} | {t for t in agent.turns if not t.done()}
    for task in tasks:
        task.cancel()
    if not tasks:
        return
    _, still = await asyncio.wait(tasks, timeout=timeout)
    if still:
        raise RuntimeError("Des tâches sont encore en train de s'arrêter : réessaie dans un instant")


async def _update(action: str, body: UpdateBody | None) -> dict[str, Any]:
    mode = body.mode if body else "now"
    try:
        # Dès ici, Nova refuse le travail nouveau (updater.blocking) : ce qui est compté ne peut plus que finir, ou
        # être arrêté. Le travail est relu juste avant de lancer update.sh.
        with updater.starting():
            busy = _busy()
            if busy["count"] and mode == "idle":
                return {"ok": True, "pending": await asyncio.to_thread(updater.wait, action)}
            still = lambda: _busy()["text"]  # noqa: E731
            if busy["count"] and mode == "force":
                # Rien n'est arrêté pour une mise à jour qui ne partirait pas (garde-fous, dépôt modifié compris).
                # Le dépôt est revu après l'arrêt : une session qui travaillait dans celui de Nova y laisse ses
                # modifications, qui ne doivent pas se perdre.
                await asyncio.to_thread(updater.guards, action)
                await _stop_all_turns()
                if await asyncio.to_thread(updater.dirty):
                    what = "retour annulé" if action == "rollback" else "mise à jour annulée"
                    raise RuntimeError("Tâches arrêtées, mais elles ont laissé des modifications non commitées dans "
                                       f"le dépôt de Nova : {what} pour ne rien perdre")
                still = lambda: _busy(voice_counts=False)["text"]  # noqa: E731 - l'appel vocal est coupé aussi
            return await asyncio.to_thread(updater.launch, action, still)
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/api/update")
async def update_check(cached: bool = False) -> dict[str, Any]:
    """Nouvelle version disponible ? (récupère le dépôt sans rien changer). `cached` : dernière vérification
    connue, sans accès réseau (badge du bouton Réglages). `previous` : version où « Revenir » ramènerait."""
    info = updater.cached() if cached else await updater.check()
    return {**info, "previous": await asyncio.to_thread(updater.previous), "status": updater.status()}


@app.post("/api/update")
async def update_start(body: UpdateBody | None = None) -> dict[str, Any]:
    """Lance la mise à jour (détachée) : Nova redémarre à la fin, ou revient en arrière si ça casse."""
    return await _update("update", body)


@app.post("/api/update/rollback")
async def update_rollback(body: UpdateBody | None = None) -> dict[str, Any]:
    """Défait la dernière mise à jour réussie (même script, détaché) : Nova redémarre à la fin."""
    return await _update("rollback", body)


class CancelBody(BaseModel):
    # « Effacer » d'un échec déjà montré : seulement ce qui est fini (updater.cancel_pending).
    finished_only: bool = False
    # Date de l'attente (ou de son échec) montrée par la page : remplacée entre-temps, elle reste.
    at: float | None = None


@app.post("/api/update/cancel")
async def update_cancel(body: CancelBody | None = None) -> dict[str, Any]:
    """Annule la mise à jour en attente (ou efface l'échec d'une mise à jour qui n'a pas pu partir). `started` : elle
    venait de partir, rien n'est annulé (le Studio la suit)."""
    body = body or CancelBody()
    return await asyncio.to_thread(updater.cancel_pending, body.finished_only, body.at)


@app.get("/api/update/status")
async def update_status() -> dict[str, Any]:
    """État du script (suivi pendant la mise à jour), avec la mise à jour en attente et ce qu'elle attend."""
    return {**updater.status(), "pending": updater.pending(), "busy": _busy()}


# ---------------------------------------------------------------- Nova Studio (appli native)
class NativeTicketBody(BaseModel):
    file: str = Field(min_length=1, max_length=80)


class NativeBuildBody(BaseModel):
    force: bool = False


@app.get("/api/native")
async def native_manifest() -> dict[str, Any]:
    """Nova Studio construite par la machine maison (par plateforme), sources actuelles, construction en cours."""
    return await asyncio.to_thread(native.manifest)


@app.post("/api/native/ticket")
async def native_ticket(body: NativeTicketBody) -> dict[str, Any]:
    """Ticket à usage unique pour que l'appli télécharge elle-même sa mise à jour (src/update.rs)."""
    try:
        return native.new_ticket(body.file)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


class NativeSeenBody(BaseModel):
    platform: Literal["android", "macos", "windows", "linux"]
    version: str = Field(max_length=20, pattern=r"^[0-9A-Za-z.+-]+$")
    version_code: int = Field(default=0, ge=0, le=2_100_000_000)


@app.post("/api/native/seen")
async def native_seen(body: NativeSeenBody, request: Request) -> dict[str, bool]:
    """Version de l'appli qui affiche cette page (Réglages > Appareils) : la machine maison sait ainsi quel appareil
    n'est pas à jour. Appairage coupé : aucun appareil à qui la rattacher."""
    device = _device_of(request)
    return {"ok": bool(device) and devices.set_app(device, body.model_dump())}


@app.get("/api/native/download/{name}")
async def native_download(name: str, ticket: str | None = None) -> FileResponse:
    try:
        path = native.use_ticket(name, ticket)
    except LookupError as exc:
        raise HTTPException(403, str(exc)) from exc
    media = ("application/vnd.android.package-archive" if name.endswith(".apk")
             else "application/vnd.microsoft.portable-executable" if name.endswith(".exe")
             else "application/octet-stream")
    return FileResponse(path, media_type=media, filename=name)


@app.post("/api/native/build")
async def native_build(body: NativeBuildBody) -> dict[str, Any]:
    """Reconstruit Nova Studio (Android, et l'appli Mac si elle est installée), détaché : plusieurs minutes."""
    # Pendant une mise à jour (ou son lancement), update.sh change les sources de native_app/ : l'appli publiée
    # mélangerait deux versions. update.sh la reconstruit lui-même à la fin si besoin.
    if updater.blocking():
        raise HTTPException(409, updater.UPDATING)
    try:
        return native.start_build(force=body.force)
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/api/system")
async def system_capabilities() -> dict[str, Any]:
    """Ce que la machine maison sait faire (système, services, bac à sable, notifications, réveil)."""
    return await oskit.capabilities(settings.desktop)


@app.get("/api/apps/memory")
async def apps_memory_usage() -> dict[str, Any]:
    """RAM de la machine et applications qui la tiennent (panneau Mémoire du Studio)."""
    try:
        data = await apps_memory.usage()
    except Exception as exc:  # noqa: BLE001 - relevé indisponible sur ce système : on le dit, sans 500
        log.warning("relevé mémoire : %s", exc)
        return {"available": False, "error": f"Relevé mémoire indisponible : {exc}", "apps": [],
                "total_gb": oskit.total_ram_gb(), "used_gb": None, "swap_gb": None}
    data.pop("_raw", None)
    return {"available": True, **data}


@app.post("/api/apps/quit")
async def quit_app(body: QuitAppBody) -> dict[str, Any]:
    """Fermeture demandée depuis le bouton du Studio (la validation est le clic lui-même)."""
    result = await apps_memory.quit_app(body.name)
    await _broadcast_all(await router.status_payload(force=True))
    return result


@app.post("/api/agent-permission")
async def agent_permission(body: AgentPermissionBody, request: Request = None) -> dict[str, Any]:  # type: ignore[assignment]
    """Appelé par nova-permission : Claude Code demande s'il peut lancer un outil. Réservé aux appareils appairés
    (le pont envoie ~/.nova/app_token) : un programme de la machine sans jeton ne pose pas de fausse question à la
    place de Claude (et ne reçoit pas la réponse), ni n'envoie de notifications au texte de son choix."""
    if request is not None and not _paired(request):
        raise HTTPException(403, _PAIRED_ONLY)
    if body.tool_name == "AskUserQuestion":
        # Pas une permission : une question pour toi. La réponse du chat revient à Claude dans l'appel lui-même.
        answers = await agent.ask_agent_question(body.conversation_id or "", body.tool_use_id or uuid.uuid4().hex,
                                                 body.input) if body.conversation_id else None
        if answers is None:
            return {"allow": False, "message": _QUESTION_UNANSWERED}
        return {"allow": True, "message": "", "updated_input": {**body.input, "answers": answers}}
    decision = asyncio.ensure_future(agent.decide_external(
        body.tool_name, body.input, conversation_id=body.conversation_id, cwd=body.cwd or settings.claude.default_project))
    # Claude arrêté ou planté pendant l'attente : la demande disparaît des appareils au lieu d'y rester
    # (« Valider » répondait ok sans que personne ne reçoive la réponse).
    while not decision.done():
        await asyncio.wait({decision}, timeout=1.0)
        if not decision.done() and request is not None and await request.is_disconnected():
            decision.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await decision
            return {"allow": False, "message": "Demande abandonnée"}
    allow, message = decision.result()
    return {"allow": allow, "message": message}


_QUESTION_UNANSWERED = ("Personne n'a répondu à cette question dans Nova. Termine ton tour en posant la question "
                        "dans ta réponse, avec les choix possibles : la réponse viendra au message suivant.")


@app.post("/api/agent-question")
async def agent_question(body: AgentAnswerBody, request: Request) -> dict[str, Any]:
    """Réponse du Studio à une question d'une IA de code. 409 si elle n'attend plus : le Studio l'envoie alors
    comme message suivant de la même session."""
    if not _paired(request):
        raise HTTPException(403, _PAIRED_ONLY)
    if not body.answers or not any(v.strip() for v in body.answers.values()):
        raise HTTPException(400, "Réponse vide")
    if len(body.answers) > 10 or any(len(k) > 2000 or len(v) > 4000 for k, v in body.answers.items()):
        raise HTTPException(400, "Réponse trop longue")
    if not agent.answer_agent_question(body.conversation_id, body.id, body.answers):
        raise HTTPException(409, "Cette question n'attend plus de réponse")
    return {"ok": True}


@app.post("/api/mode")
async def set_mode(body: ModeBody) -> dict[str, Any]:
    await _set_mode(body.mode)
    return {"mode": router.mode.value}


@app.post("/api/permission")
async def set_permission(body: PermissionBody, request: Request) -> dict[str, Any]:
    if not _paired(request):
        raise HTTPException(403, _PAIRED_ONLY)
    await _set_permission(body.permission_mode, body.confirm_critical_external)
    return {
        "permission_mode": agent.permission_mode,
        "confirm_critical_external": agent.confirm_critical_external,
    }


@app.get("/api/services")
async def get_services() -> dict[str, Any]:
    return await services.group_status()


@app.post("/api/services/{group}/{action}")
async def toggle_service(group: str, action: str) -> dict[str, Any]:
    if group not in services.GROUPS:
        raise HTTPException(404, f"Groupe inconnu : {group}")
    if action not in {"on", "off", "toggle"}:
        raise HTTPException(400, f"Action inconnue : {action}")
    state = (await services.group_status())[group]
    if not state.get("manageable", True):
        raise HTTPException(409, f"Interrupteur indisponible : {state.get('detail') or 'service non installé'}")
    # Groupe à moitié lancé (LiveKit sans l'agent vocal) : « toggle » le rallume en entier.
    enabled = (not (state.get("all_running") or False)) if action == "toggle" else (action == "on")
    if group == "studio" and not enabled:
        # Le groupe Studio comprend ce backend : il s'arrêterait avant l'interface, au milieu de cette requête.
        raise HTTPException(409, "Le Studio ne s'éteint pas depuis lui-même : il couperait Nova au milieu de la "
                                 "demande. Utilise Nova.app (Quitter) ou le gestionnaire de services de la machine.")
    res = await services.set_group(group, enabled)
    if not res.get("ok", True):
        raise HTTPException(409, res.get("error") or "Échec de l'interrupteur")
    await _broadcast_all(await router.status_payload(force=True))
    return res


@app.get("/api/models/pull")
async def model_pull_state() -> dict[str, Any]:
    """Avancement du téléchargement des modèles de l'IA locale (le Studio le relit pendant qu'il tourne)."""
    return model_pull.state()


@app.post("/api/models/pull")
async def model_pull_start() -> dict[str, Any]:
    """Télécharge ceux des modèles de l'IA locale (chat, mémoire) qui manquent à son Ollama : le bouton
    « Télécharger » du Studio, au lieu d'un « ollama pull » à taper. Seulement les modèles de la configuration."""
    mac = await router.check("mac", force=True)
    if not mac.online:
        raise HTTPException(409, "IA locale (Ollama) coupée ou injoignable : allume-la dans Machines, puis réessaie")
    wanted = [settings.mac.model, settings.mac.embed_model]
    missing = [m for m in dict.fromkeys(wanted) if m and not any(llm.same_model(m, have) for have in mac.models)]
    try:
        return model_pull.start(settings.mac.base_url, missing, on_end=_broadcast_status)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/api/settings/auto-sleep")
async def set_auto_sleep(body: AutoSleepBody) -> dict[str, Any]:
    router.auto_sleep = body.enabled
    memory.kv_set("auto_sleep", body.enabled)
    await _broadcast_all(await router.status_payload())
    return {"auto_sleep": router.auto_sleep}


@app.post("/api/settings/auto-compact")
async def set_auto_compact(body: AutoCompactBody) -> dict[str, bool]:
    """Résumé automatique des conversations avec l'IA locale (interrupteur de « /context »)."""
    agent.set_auto_compact(body.enabled)
    return {"auto_compact": agent.auto_compact}


@app.get("/api/desktop/models")
async def desktop_models() -> dict[str, Any]:
    """Modèles du PC pour les choix « PC GPU » et « Privé » : installés dans son Ollama (taille, images, outils),
    plus ceux de la config, avec le choix en cours de chacun."""
    catalog = await router.desktop_catalog()
    return {
        **catalog,
        "model": router.desktop_model,
        "config_model": settings.desktop.model,
        "private_model": router.private_model,
        "private_override": router.private_override,
        "config_private_model": settings.desktop.private_model.strip(),
    }


def _catalog_pick(catalog: dict[str, Any], name: str) -> dict[str, Any] | None:
    return next((m for m in catalog["models"] if m["name"] == name), None)


@app.post("/api/desktop/model")
async def set_desktop_model(body: ModelBody) -> dict[str, Any]:
    """Modèle du mode « PC GPU » (et d'Auto quand il passe par le PC). Nova a besoin des outils : seuls les modèles
    installés qui savent en appeler sont acceptés. PC jamais joint depuis le démarrage : ceux de la config."""
    name = (body.model or "").strip()
    if not settings.desktop.enabled:
        raise HTTPException(400, "Pas de PC à GPU configuré")
    catalog = await router.desktop_catalog()
    item = _catalog_pick(catalog, name)
    if catalog["known"]:
        if item is None or not item["installed"]:
            raise HTTPException(400, f"Modèle pas installé sur {settings.desktop.label} : {name}")
        if not item["tools"]:
            raise HTTPException(400, f"{item['title']} ne sait pas utiliser d'outils : Nova en a besoin. "
                                     "Il reste possible pour le mode Privé.")
    elif name not in {settings.desktop.model, *settings.desktop.alt_models}:
        raise HTTPException(409, f"{settings.desktop.label} n'a pas encore répondu : seuls les modèles de la "
                                 "config sont proposés")
    router.desktop_model = name
    router.forget_desktop_loaded()
    memory.kv_set("desktop_model", name)
    await _broadcast_all(await router.status_payload())
    return {"model": name}


@app.post("/api/desktop/private-model")
async def set_private_model(body: ModelBody) -> dict[str, Any]:
    """Modèle du mode Privé choisi dans le Studio : n'importe quel modèle du PC qui sait répondre (aucun outil
    n'est jamais donné en Privé). Vide : celui de la config (desktop.private_model), ou plus de mode Privé."""
    name = (body.model or "").strip()
    if name:
        if not settings.desktop.enabled:
            raise HTTPException(400, "Pas de PC à GPU configuré")
        catalog = await router.desktop_catalog()
        item = _catalog_pick(catalog, name)
        if catalog["known"] and (item is None or not item["installed"]):
            raise HTTPException(400, f"Modèle pas installé sur {settings.desktop.label} : {name}")
        if not catalog["known"] and item is None:
            raise HTTPException(409, f"{settings.desktop.label} n'a pas encore répondu : seuls les modèles de la "
                                     "config sont proposés")
    router.private_override = name
    memory.kv_set("private_model", name)
    # Plus de modèle Privé du tout : le mode disparaît du Cerveau, on revient en Auto.
    if not router.mode_available(router.mode):
        router.mode = Mode.AUTO
        memory.kv_set("mode", router.mode.value)
    await _broadcast_all(await router.status_payload())
    return {"private_model": router.private_model, "private_override": name}


@app.post("/api/desktop/wake")
async def wake_desktop() -> dict[str, Any]:
    router.cancel_auto_sleep()
    if desktop.waking:
        return {"ok": True, "already_waking": True}
    task = asyncio.create_task(_wake_and_report())
    _tasks.add(task)   # gardée : une tâche sans référence peut être ramassée en route
    task.add_done_callback(_tasks.discard)
    return {"ok": True, "started": True}


async def _wake_and_report() -> None:
    # Interrupteur du Studio, menu du Mac : allumer le PC seulement. Le modèle se charge à la première question
    # (ou avec « Charger le modèle »), pas d'office : le PC peut être allumé pour jouer.
    result = await desktop.wake(warmup=False)
    if result.get("ok"):
        label = settings.desktop.label
        text = (f"{label} déjà en ligne." if result.get("already_online")
                else f"{label} : réveil terminé en {result.get('boot_s')} s.")
        await _broadcast_all({"type": "notice", "level": "info", "text": text})
    elif "déjà en cours" in str(result.get("error", "")).lower():
        # Double appui : le premier réveil continue, la barre ne retombe pas à zéro.
        return
    else:
        await _broadcast_all({"type": "notice", "level": "warn",
                              "text": f"Réveil de {settings.desktop.label} impossible : {result.get('error')}"})
        await _broadcast_all({"type": "wake_progress", "pct": 0, "stage": ""})


@app.post("/api/desktop/sleep")
async def sleep_desktop(body: SleepBody) -> dict[str, Any]:
    return await desktop.sleep(force=body.force)


@app.post("/api/desktop/warmup")
async def warmup_desktop(body: ModelBody) -> dict[str, Any]:
    router.cancel_auto_sleep()
    return await desktop.warmup(body.model)


@app.post("/api/desktop/unload")
async def unload_desktop(body: ModelBody) -> dict[str, Any]:
    """« Libérer la mémoire vidéo » : le modèle quitte la carte graphique, le PC reste allumé. Annule une veille
    automatique prévue : quelqu'un va sans doute se servir du PC."""
    router.cancel_auto_sleep()
    return await desktop.unload(body.model)


def _conversation_cursor(before: str) -> tuple[float, str]:
    """Curseur de page « <updated_at>,<id> » (champ `next` de la page précédente)."""
    stamp, sep, cid = before.partition(",")
    try:
        at = float(stamp)
    except ValueError:
        at = math.nan
    if not sep or not cid or len(cid) > 200 or not math.isfinite(at):
        raise HTTPException(400, "Curseur de page invalide : « updated_at,id » attendu")
    return at, cid


@app.get("/api/conversations")
async def conversations(q: str = "", limit: int = 50, before: str = "", paged: bool = False) -> Any:
    """Conversations récentes ; `q` cherche dans les titres et le contenu des messages. `limit` est ramené entre
    1 et 200 (0 ou négatif : 1). Sans `before` ni `paged` : la liste seule, comme avant. Avec `paged=1` ou
    `before=<updated_at>,<id>` : {"conversations": [...], "next": curseur de la page suivante ou null}."""
    limit = max(1, min(limit, 200))
    cursor = _conversation_cursor(before) if before else None
    # Recherche dans les messages : parcourt tout l'historique (plusieurs secondes sur un gros historique) ; hors
    # de la boucle, les réponses en cours et les autres appareils ne gèlent pas pendant ce temps.
    rows = await asyncio.to_thread(memory.list_conversations, limit=limit + 1, query=q[:100], before=cursor) \
        if q.strip() else memory.list_conversations(limit=limit + 1, query=q[:100], before=cursor)
    page = rows[:limit]
    if not (paged or before):
        return page
    more = len(rows) > limit
    return {"conversations": page, "next": f"{page[-1]['updated_at']!r},{page[-1]['id']}" if more else None}


@app.get("/api/conversations/{cid}")
async def conversation(cid: str) -> dict[str, Any]:
    """Messages d'une conversation ; 404 si elle n'existe pas (ou plus : lien vers une conversation supprimée).
    Une nouvelle conversation du Studio n'est lue qu'après sa création par /api/chat."""
    if len(cid) > 200 or not memory.has_conversation(cid):
        raise HTTPException(404, "Conversation introuvable")
    return {"id": cid, **memory.conversation_head(cid), "messages": memory.messages(cid),
            "meta": memory.get_meta(cid), "resume_at": _resume_at(cid)}


def _mode_of(name: str | None) -> Mode:
    try:
        return Mode(name or router.mode)
    except ValueError:
        return router.mode


@app.get("/api/conversations/{cid}/context")
async def conversation_context(cid: str, mode: str | None = None) -> dict[str, Any]:
    """Contexte du prochain message (commande /context, panneau Session)."""
    if len(cid) > 200 or not memory.has_conversation(cid):
        raise HTTPException(404, "Conversation introuvable")
    return await agent.context_usage(cid, _mode_of(mode))


# Conversations en cours de résumé : ce n'est pas un tour, une relance prévue (_resume_due) l'attend.
_compacting: set[str] = set()


class CompactBody(BaseModel):
    mode: str | None = None
    focus: str = Field(default="", max_length=2000)


@app.post("/api/conversations/{cid}/compact")
async def compact_conversation(cid: str, body: CompactBody) -> dict[str, bool]:
    """Commande /compact : le résumé se fait à part (il peut durer), « Arrêter » le coupe comme un tour, et son
    résultat arrive par l'évènement « compacted »."""
    if len(cid) > 200 or not memory.has_conversation(cid):
        raise HTTPException(404, "Conversation introuvable")
    _refuse_while_updating()
    if _running(cid) or cid in agent.activity:
        raise HTTPException(409, "Nova travaille dans cette conversation : réessaie quand elle aura fini")
    task = asyncio.create_task(agent.compact(cid, _mode_of(body.mode), body.focus))
    _compacting.add(cid)
    task.add_done_callback(lambda _t: _compacting.discard(cid))
    _runs[cid] = task
    _tasks.add(task)
    task.add_done_callback(_forget_run)
    return {"ok": True}


# ---------------------------------------------------------------- skills du menu « / » (backend/skills.py)
_skills_task: asyncio.Task[None] | None = None
_skills_tried = 0.0   # dernier essai : une liste impossible à lire n'est pas redemandée à chaque « / »


async def _refresh_skills() -> None:
    from mcp_servers import claude_delegate

    project = expand(settings.claude.default_project)
    if not project.is_dir():
        project = Path.home()
    found = await claude_delegate.list_skills(project)
    if found is None:   # Claude Code absent ou muet : la dernière liste reste
        log.info("Claude Code n'a pas donné sa liste de skills")
        return
    profile = expand(settings.claude.config_dir) if settings.claude.config_dir.strip() else Path.home() / ".claude"
    items = await asyncio.to_thread(skills.describe, found[0], found[1], profile, project)
    skills.remember(memory, items)


async def _read_skills() -> None:
    global _skills_task
    try:
        await _refresh_skills()
    except Exception:  # noqa: BLE001 - la liste d'avant reste
        log.exception("Liste des skills de Claude")
    finally:
        _skills_task = None
    await broker.broadcast({"type": "skills"})   # réussite ou non : la feuille ne reste pas sur « en cours »


@app.get("/api/skills")
async def skills_list(fresh: bool = False) -> dict[str, Any]:
    """Recettes de l'utilisateur et skills de Claude Code. La liste de Claude est rendue telle qu'on la connaît ;
    vieille d'un jour, elle est relue à part, et l'évènement « skills » dit quand elle a changé."""
    global _skills_task, _skills_tried
    items, stale = skills.known(memory)
    if _skills_task is None and (fresh or (stale and time.time() - _skills_tried > 600)) and shutil.which(
            settings.claude.binary, path=oskit.tool_path()):
        _skills_tried = time.time()
        _skills_task = asyncio.create_task(_read_skills())
    mine = [{"name": k, "description": v.get("description", ""), "text": v["text"]}
            for k, v in sorted(skills.recipes(memory).items())]
    return {"recipes": mine, "claude": items, "loading": _skills_task is not None}


class Recipe(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=400)
    text: str = Field(min_length=1, max_length=skills.MAX_TEXT)
    was: str = Field(default="", max_length=40)


@app.put("/api/recipes")
async def recipe_save(body: Recipe, request: Request) -> dict[str, str]:
    if not _paired(request):
        raise HTTPException(403, _PAIRED_ONLY)
    try:
        name = skills.save(memory, body.name, body.description, body.text, body.was)
    except skills.SkillError as exc:
        raise HTTPException(409, str(exc)) from exc
    await broker.broadcast({"type": "skills"})
    return {"name": name}


@app.delete("/api/recipes/{name}")
async def recipe_delete(name: str, request: Request) -> dict[str, Any]:
    if not _paired(request):
        raise HTTPException(403, _PAIRED_ONLY)
    gone = skills.delete(memory, name)
    if gone is None:
        raise HTTPException(404, "Recette introuvable")
    await broker.broadcast({"type": "skills"})
    return {"name": name, **gone}


# ---------------------------------------------------------------- copies de travail (commande /worktree)
def _projects() -> list[dict[str, str]]:
    """Projets git où une IA de code a déjà travaillé depuis Nova, les plus récents d'abord."""
    found: dict[str, dict[str, str]] = {}
    for meta in memory.recent_metas(300):
        wt = meta.get("worktree")
        for raw in ([wt["repo"]] if isinstance(wt, dict) else [meta.get(k) for k in session_info.DIR_KEY.values()]):
            if not isinstance(raw, str) or not raw.strip() or raw in found:
                continue
            repo = worktrees.repo_of(expand(raw)) if expand(raw).is_dir() else None
            if repo and repo != Path.home() and str(repo) not in found:
                found[str(repo)] = {"name": repo.name, "path": str(repo), "short": session_info.short(repo)}
        if len(found) >= 20:
            break
    return list(found.values())


@app.get("/api/projects")
async def projects(request: Request) -> list[dict[str, str]]:
    if not _paired(request):
        raise HTTPException(403, _PAIRED_ONLY)
    return await asyncio.to_thread(_projects)


class WorktreeNew(BaseModel):
    project: str = Field(min_length=1, max_length=1000)


@app.post("/api/worktrees")
async def worktree_new(body: WorktreeNew, request: Request) -> dict[str, Any]:
    """Nouvelle conversation, dans une copie du projet sur sa propre branche."""
    if not _paired(request):
        raise HTTPException(403, _PAIRED_ONLY)
    _refuse_while_updating()
    project = expand(body.project.strip())
    if not project.is_dir():
        raise HTTPException(404, "Dossier introuvable sur la machine maison")
    name = project.resolve().name
    cid = memory.create_conversation(f"Copie de {name}")
    try:
        wt = await asyncio.to_thread(worktrees.create, project, worktrees.root(settings.data_path), cid)
    except worktrees.WorktreeError as exc:
        memory.delete_conversation(cid)
        raise HTTPException(409, str(exc)) from exc
    memory.set_meta(cid, worktree=wt, untitled=True)
    await broker.broadcast({"type": "worktree", "conversation_id": cid, "state": "open"})
    return {"conversation_id": cid, "branch": wt["branch"], "project": Path(wt["repo"]).name,
            "left_out": wt["left_out"]}


# Copies en train d'être fusionnées, jetées ou reprises : aucune IA n'y démarre, aucune mise à jour ne les coupe.
_moving: set[str] = set()


class WorktreeAction(BaseModel):
    action: Literal["merge", "discard", "restore"]


@app.post("/api/conversations/{cid}/worktree")
async def worktree_action(cid: str, body: WorktreeAction, request: Request) -> dict[str, Any]:
    """Fusionner la copie de travail dans le projet, la jeter (son travail reste dans git), ou reprendre une copie
    jetée. 409 avec la raison (et les fichiers en conflit) quand rien n'a été fait."""
    wt = _session_conversation(cid, request).get("worktree")
    _refuse_while_updating()
    wanted = "discarded" if body.action == "restore" else "open"
    if not isinstance(wt, dict) or wt.get("state") != wanted:
        raise HTTPException(409, "Cette conversation n'a pas de copie de travail à cet état")
    if _running(cid) or cid in agent.activity:
        raise HTTPException(409, "Nova travaille dans cette copie : réessaie quand elle aura fini")
    _moving.add(cid)
    try:
        return await _move_worktree(cid, wt, body.action)
    finally:
        _moving.discard(cid)


async def _move_worktree(cid: str, wt: dict[str, Any], action: str) -> dict[str, Any]:
    title = memory.conversation_head(cid).get("title", "")
    await asyncio.to_thread(worktrees.purge, worktrees.root(settings.data_path))
    out: dict[str, Any] = {}
    try:
        if action == "merge":
            out = await asyncio.to_thread(worktrees.merge, wt, title)
            state, said = "merged", f"Travail fusionné dans **{wt['from']}**." if out["merged"] else \
                f"Rien de nouveau à fusionner dans **{wt['from']}** : la copie est retirée."
            if out.get("ignored"):
                names = ", ".join(f"`{x}`" for x in out["ignored"][:5])
                said += (f"\n\nPas fusionnés, car git les ignore : {names}. Ils restent {worktrees.KEPT_DAYS} jours dans "
                         f"`{out['aside']}`.")
        elif action == "discard":
            kept = await asyncio.to_thread(worktrees.discard, wt, cid)
            # Une relance prévue referait seule, dans le projet lui-même, la tâche qu'on vient de jeter.
            memory.kv_set(_RESUME_KEY, [e for e in _resume_queue() if e["cid"] != cid])
            state, said = "discarded", "Copie de travail jetée. Son travail reste dans git, tu peux la reprendre."
            if not kept:
                said = "Copie de travail oubliée : elle, ou son projet, n'était plus à sa place."
                if Path(wt["path"]).is_dir():
                    said += f" Son dossier reste ici : `{wt['path']}`."
        else:
            await asyncio.to_thread(worktrees.restore, wt, cid)
            state, said = "open", f"Copie de travail reprise, sur la branche `{wt['branch']}`."
    except worktrees.WorktreeError as exc:
        raise HTTPException(409, {"message": str(exc), "files": exc.files} if exc.files else str(exc)) from exc
    # La session de l'IA vit dans le dossier où elle a travaillé : la suite repart du bon, avec une session neuve.
    here = str(worktrees.workdir(wt) if state == "open" else Path(wt["repo"]) / wt.get("sub", ""))
    limit = memory.get_meta(cid).get("limit")
    if isinstance(limit, dict):   # relance ou relais prévus : ils repartent du bon dossier, eux aussi
        task = str(limit.get("task") or "")
        task = worktrees.localize(wt, task) if state == "open" else task.replace(wt["path"], wt["repo"])
        memory.set_meta(cid, limit={**limit, "project": here, "task": task})
    moved = {k: here for k in session_info.DIR_KEY.values() if memory.get_meta(cid).get(k)}
    memory.set_meta(cid, worktree={**wt, "state": state}, **moved, **dict.fromkeys(moved and session_info.SESSION_KEY.values()))
    memory.add_message(cid, "assistant", said, "Nova")
    session_info.clear_cache()
    await broker.broadcast({"type": "worktree", "conversation_id": cid, "state": state})
    return {"ok": True, "state": state, **out}


# ---------------------------------------------------------------- panneau Session du Studio (lecture seule)
def _session_conversation(cid: str, request: Request) -> dict[str, Any]:
    if not _paired(request):
        # Lecture des fichiers et des diffs du projet : réservée aux appareils appairés.
        raise HTTPException(403, "Jeton d'appareil requis : seul un appareil appairé voit le projet d'une session")
    if len(cid) > 80 or not memory.has_conversation(cid):
        raise HTTPException(404, "Conversation introuvable")
    return memory.get_meta(cid)


@app.get("/api/conversations/{cid}/session")
async def conversation_session(cid: str, request: Request, fresh: bool = False) -> dict[str, Any]:
    """Où travaille l'IA de code de la conversation, où sont rangées les choses, modifications git du projet."""
    meta = _session_conversation(cid, request)
    return await session_info.session_info(cid, meta, memory.db_path, agent.permission_mode, fresh=fresh)


@app.get("/api/conversations/{cid}/diff")
async def conversation_diff(cid: str, request: Request, file: str = "") -> dict[str, Any]:
    """Diff d'un fichier modifié du projet de la conversation, et de lui seul (taille bornée)."""
    project = session_info.project_of(_session_conversation(cid, request))
    if project is None:
        raise HTTPException(404, "Cette conversation n'a pas de dossier de projet")
    try:
        since = session_info.base_of(memory.get_meta(cid))
        return await asyncio.to_thread(session_info.file_diff, project, file, since)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


# ---------------------------------------------------------------- sessions des IA de code
# Sessions de Claude Code et de Gemini CLI (lancées par Nova ou à la main sur la machine maison) : liste, reprise
# dans une conversation de Nova, relance à l'heure où la limite d'utilisation est levée, relais vers l'autre IA.
_RESUME_KEY = "ai_resume_queue"
_RESUME_TEXT = ("La limite d'utilisation est levée : reprends là où tu t'étais arrêté et termine la tâche en cours. "
                "Dis d'abord en une phrase où tu en es.")
_AI_NAMES = ai_sessions.NAMES
# Clés de la conversation de Nova qui portent la session de chaque IA, et son dossier (session_info.py).
_SESSION_KEY = session_info.SESSION_KEY
_DIR_KEY = session_info.DIR_KEY


def _conversation_ai(meta: dict[str, Any]) -> str:
    """IA de la conversation : celle de la limite atteinte, sinon celle qui y a une session (ou un dossier) ;
    Claude par défaut."""
    return session_info.conversation_ai(meta) or "claude"


class AiSessionRef(BaseModel):
    provider: Literal["claude", "codex", "antigravity", "gemini"]
    id: str = Field(min_length=8, max_length=80)
    profile: str | None = Field(default=None, max_length=20)


class AiConversationRef(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=80)
    cancel: bool = False
    to: Literal["claude", "codex", "antigravity", "gemini"] | None = None   # relais : IA qui reprend (défaut : la première libre)


def _resume_queue() -> list[dict[str, Any]]:
    queue = memory.kv_get(_RESUME_KEY, [])
    return [e for e in queue if isinstance(e, dict) and isinstance(e.get("cid"), str)] if isinstance(queue, list) else []


def _resume_at(cid: str) -> float | None:
    return next((e["at"] for e in _resume_queue() if e["cid"] == cid), None)


def _running(cid: str | None) -> bool:
    task = _runs.get(cid or "")
    return (task is not None and not task.done()) or cid in _moving


@app.get("/api/ai-sessions")
async def ai_sessions_list(provider: str = "claude", limit: int = 40) -> list[dict[str, Any]]:
    if provider not in ai_sessions.PROVIDERS:
        raise HTTPException(400, f"IA inconnue : {provider}")
    items = await asyncio.to_thread(ai_sessions.list_sessions, provider, max(1, min(limit, 100)))
    linked = memory.sessions_in_conversations()
    for item in items:
        cid = linked.get(item["id"])
        item["conversation_id"] = cid
        item["running"] = _running(cid)
        item["resume_at"] = _resume_at(cid) if cid else None
        if cid:
            lim = memory.get_meta(cid).get("limit")
            # La conversation de Nova fait foi : limite levée, passée ailleurs ou finie, la ligne ne propose plus
            # de reprendre (sinon « Reprendre » relançait un travail fini).
            item["limit"] = lim if lim and lim.get("provider") == provider else None
    return items


@app.post("/api/ai-sessions/open")
async def ai_session_open(body: AiSessionRef) -> dict[str, Any]:
    """Conversation de Nova qui reprend une session : celle qui la porte déjà, sinon une nouvelle (une session de
    Claude Code lancée à la main est copiée dans le profil de Nova, l'original reste tel quel)."""
    async with _open_lock:   # deux clics rapides (ou deux appareils) : une seule conversation pour la session
        return await _ai_session_open(body)


_open_lock = asyncio.Lock()


async def _ai_session_open(body: AiSessionRef) -> dict[str, Any]:
    if (cid := memory.sessions_in_conversations().get(body.id)):
        return {"conversation_id": cid, "mode": body.provider}
    info = await asyncio.to_thread(ai_sessions.describe, body.provider, body.id, body.profile)
    if info is None or not info.get("project_exists"):
        raise HTTPException(404, "Session introuvable, ou son dossier n'existe plus")
    diverged = False
    if body.provider == "claude":
        adopted = await asyncio.to_thread(ai_sessions.adopt_claude, body.id, info["profile"])
        if adopted is None:
            raise HTTPException(409, "Session impossible à reprendre (profil de Nova absent)")
        # Ce que Nova reprend, c'est sa copie (remise à jour si la session a continué dans le terminal).
        fresh = await asyncio.to_thread(ai_sessions.describe, "claude", body.id, "nova")
        if fresh:
            info = {**info, **{k: fresh[k] for k in ("title", "first", "last", "last_role", "limit")}}
        diverged = await asyncio.to_thread(ai_sessions.copy_diverged, body.id)
    cid = memory.create_conversation(info["title"] or "Session reprise")
    limit = info.get("limit")
    if limit:
        limit = {**limit, "task": "", "project": info["project"], "at": time.time()}
    memory.set_meta(cid, **{_SESSION_KEY[body.provider]: body.id, _DIR_KEY[body.provider]: info["project"]},
                    limit=limit, imported_from=info["profile"])
    lines = [f"Session reprise, projet `{info['project']}`." if info["profile"] == "nova" else
             f"Session de {info['profile_label']} reprise dans Nova, projet `{info['project']}`."]
    if body.provider == "claude" and info["profile"] != "nova":
        lines[0] += " Elle continue avec le compte Claude de Nova (l'original reste intact)."
    lines.append(f"**Demande de départ** : {info['first']}")
    if info.get("last"):
        lines.append(f"**Dernier message** ({'toi' if info['last_role'] == 'user' else _AI_NAMES[body.provider]}) : "
                     f"{info['last']}")
    if limit:
        lines.append(f"{_AI_NAMES[body.provider]} avait atteint sa limite d'utilisation.")
    if diverged:
        lines.append(ai_sessions.DIVERGED_NOTICE)
    memory.add_message(cid, "assistant", "\n\n".join(lines), "Nova")
    return {"conversation_id": cid, "mode": body.provider}


@app.post("/api/ai-sessions/handoff")
async def ai_session_handoff(body: AiConversationRef) -> dict[str, Any]:
    """Consigne pour que l'autre IA reprenne le travail de la session de cette conversation."""
    meta = memory.get_meta(body.conversation_id)
    lim = meta.get("limit") or {}
    provider = _conversation_ai(meta)
    sid = meta.get(_SESSION_KEY[provider])
    to = body.to or next((p for p in agent._available_ais() if p != provider), None)
    if to is None or to == provider:
        raise HTTPException(409, "Aucune autre IA disponible pour reprendre ce travail")
    history = agent.handoff_history(body.conversation_id)
    built = (await asyncio.to_thread(ai_sessions.handoff_prompt, provider, sid, None, history, bool(lim))
             if sid else None)
    if built is None:
        task = lim.get("task") or next((m["content"] for m in history
                                        if m.get("role") == "user" and not ai_sessions.generated(m["content"])), "")
        project = lim.get("project") or meta.get(_DIR_KEY[provider]) or ""
        if not task:
            raise HTTPException(404, "Rien à reprendre dans cette conversation")
        built = (f"Tu reprends un travail arrêté avant la fin (limite d'utilisation atteinte).\n"
                 f"Dossier du projet : {project}\n\nDemande de départ :\n{task}\n\nRegarde l'état actuel du "
                 "projet, puis termine ce qui reste à faire. Dis d'abord en deux phrases où tu en es.", project)
    prompt, project = built
    # Le travail part vers une autre IA : la relance prévue de la première est annulée.
    memory.kv_set(_RESUME_KEY, [e for e in _resume_queue() if e["cid"] != body.conversation_id])
    memory.set_meta(body.conversation_id, **{_DIR_KEY[to]: project})
    return {"prompt": prompt, "project": project, "to": to}


@app.post("/api/ai-sessions/resume-later")
async def ai_session_resume_later(body: AiConversationRef) -> dict[str, Any]:
    """Relance la session de cette conversation quand la limite d'utilisation est levée (ou annule la relance)."""
    cid = body.conversation_id
    queue = [e for e in _resume_queue() if e["cid"] != cid]
    at: float | None = None
    if not body.cancel:
        meta = memory.get_meta(cid)
        lim = meta.get("limit") or {}
        provider = _conversation_ai(meta)
        resets = lim.get("resets_at") if isinstance(lim.get("resets_at"), (int, float)) else None
        # Une minute et demie de marge : la limite tombe à l'heure dite, pas toujours à la seconde.
        at = max(time.time() + 5, (resets or time.time()) + 90)
        queue.append({"cid": cid, "at": at, "provider": provider, "queued": time.time()})
    memory.kv_set(_RESUME_KEY, queue)
    return {"resume_at": at}


async def ai_resume_forever() -> None:
    while True:
        await asyncio.sleep(20)
        try:
            await _resume_due()
        except Exception:  # noqa: BLE001 - la boucle continue
            log.exception("relance des sessions")


async def _resume_due(now: float | None = None) -> None:
    now = time.time() if now is None else now
    if updater.blocking():
        return   # le redémarrage de la fin couperait la relance : elle attend la nouvelle version
    queue = _resume_queue()
    due = [e for e in queue if e.get("at", 0) <= now and e["cid"] not in _compacting | _moving]
    if not due:
        return
    memory.kv_set(_RESUME_KEY, [e for e in queue if e not in due])
    for entry in due:
        cid, provider = entry["cid"], entry.get("provider", "claude")
        if provider not in ai_sessions.PROVIDERS or _running(cid):
            continue
        meta = memory.get_meta(cid)
        if not meta:
            continue   # conversation supprimée
        lim = meta.get("limit") or {}
        # Plus de limite (reprise à la main, passée à une autre IA, finie) ou limite plus récente que la relance
        # prévue (une autre heure de retour) : rien à relancer, sinon l'IA referait un travail déjà fait.
        if not lim or lim.get("provider", provider) != provider or float(lim.get("at") or 0) > entry.get("queued", 1e18):
            continue
        has_session = bool(meta.get(_SESSION_KEY[provider]))
        text = _RESUME_TEXT if has_session else ((meta.get("limit") or {}).get("task") or _RESUME_TEXT)
        _launch_turn(text, cid, Mode(provider), f"{_AI_NAMES[provider]} reprend la session")


def _launch_turn(text: str, cid: str, mode: Mode, label: str) -> None:
    """Tour lancé par Nova sans client branché (relance après une limite) : suivi par l'activité de la conversation
    dans le Studio, et par une notification au départ et à la fin."""
    title = memory.conversation_titles([cid]).get(cid, "Conversation")

    async def send(_ev: dict[str, Any]) -> None:
        return None

    async def run() -> None:
        await alerts.notify_now(label, title, f"/?c={cid}", f"conv-{cid}")
        state = "a fini"
        started = time.time()
        try:
            await agent.handle(text, cid, mode, send)
            meta = memory.get_meta(cid)
            if ((meta.get("limit") or {}).get("at") or 0) >= started:
                state = "a de nouveau atteint sa limite sur"
            elif meta.get("ai_ok") is False:
                state = "a échoué sur"
            elif meta.get("awaiting_ai"):
                state = "attend ta réponse sur"
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("relance de session")
            state = "a échoué sur"
        # Session d'un ticket : alerts.turn_finished a déjà prévenu de la fin du tour (finie, échouée, en attente de
        # ta réponse), sous l'étiquette du ticket ; une seconde notification ferait doublon. Alertes des agents
        # coupées : cette relance-ci prévient quand même.
        if work.session_ticket(memory.get_meta(cid)) is not None and alerts.get_settings()["agents"]:
            return
        await alerts.notify_now(f"{_AI_NAMES.get(mode.value, 'Nova')} {state} la session", title, f"/?c={cid}",
                                f"conv-{cid}")

    task = asyncio.create_task(run())
    _runs[cid] = task
    _tasks.add(task)
    task.add_done_callback(_forget_run)


@app.delete("/api/conversations/{cid}")
async def delete_conversation(cid: str) -> dict[str, Any]:
    wt = memory.get_meta(cid).get("worktree")
    if cid in _moving:
        raise HTTPException(409, "Sa copie de travail est en train d'être fusionnée ou rangée")
    if worktrees.is_open(wt):
        # Supprimer la conversation ne doit pas emporter un travail jamais fusionné.
        try:
            at = await asyncio.to_thread(worktrees.status, wt)
            if at["missing"]:
                raise HTTPException(409, f"Le projet de sa copie de travail n'est plus à sa place ({wt['repo']}) : "
                                         "remets-le, ou jette la copie dans le panneau Session")
            if at["commits"] or at["uncommitted"] or await asyncio.to_thread(worktrees.only_here, wt):
                raise HTTPException(409, "Sa copie de travail contient des modifications : fusionne-la ou jette-la "
                                         "d'abord, dans le panneau Session")
        except worktrees.WorktreeError as exc:
            raise HTTPException(409, str(exc)) from exc
    # Une session encore en cours dans cette conversation s'arrête avec elle, et ses validations en attente.
    broker.deny_conversation(cid)
    running = _runs.get(cid)
    if running is not None and not running.done():
        running.cancel()
    if not memory.delete_conversation(cid):
        raise HTTPException(404, "Conversation introuvable")
    if worktrees.is_open(wt):   # copie vide : retirée avec elle
        try:
            busy = running is not None and not running.done()
            await asyncio.to_thread(worktrees.discard, wt, cid, busy)
        except worktrees.WorktreeError as exc:
            log.warning("Copie de travail non retirée : %s", exc)
    return {"ok": True}


@app.post("/api/memory/reindex")
async def reindex() -> dict[str, Any]:
    return await memory.reindex()


class MemoryNote(BaseModel):
    title: str = Field(default="", max_length=200)
    text: str = Field(default="", max_length=20000)
    url: str = Field(default="", max_length=2000)


@app.post("/api/memory/note")
async def memory_note(body: MemoryNote) -> dict[str, Any]:
    """Note partagée depuis le téléphone (« Partager vers Nova ») : un fichier Markdown dans Partages/ de la
    mémoire, indexé à la prochaine réindexation."""
    import re as _re

    title = " ".join((body.title or body.text.split("\n", 1)[0] or body.url or "Note").split())[:120]
    if not (body.text.strip() or body.url.strip()):
        raise HTTPException(400, "Rien à garder")
    slug = _re.sub(r"[^\w-]+", "-", title.lower(), flags=_re.UNICODE).strip("-")[:60] or "note"
    folder = settings.memory_path / "Partages"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = f"{datetime.now():%Y-%m-%d-%H%M}-{slug}"
    lines = [f"# {title}", "", f"Partagé le {datetime.now():%d/%m/%Y à %H:%M}."]
    if body.url.strip():
        lines += ["", f"Lien : {body.url.strip()}"]
    if body.text.strip() and body.text.strip() != body.url.strip():
        lines += ["", body.text.strip()]
    content = "\n".join(lines) + "\n"
    # Deux partages de même titre dans la même minute : jamais d'écrasement, la seconde note prend -2, -3...
    # (création exclusive, sûre même si deux requêtes arrivent en même temps).
    for n in range(1, 1000):
        path = folder / (f"{stamp}.md" if n == 1 else f"{stamp}-{n}.md")
        try:
            with path.open("x", encoding="utf-8") as fh:
                fh.write(content)
            break
        except FileExistsError:
            continue
    else:
        raise HTTPException(409, "Trop de notes du même nom dans la minute")
    # Cherchable tout de suite (« le code du portail ? » juste après l'avoir partagé), sans attendre la passe
    # des 5 minutes : la réindexation ne relit que les fichiers changés.
    alerts.schedule(memory.reindex())
    return {"ok": True, "path": str(path.relative_to(settings.memory_path))}


# ---------------------------------------------------------------- prise de notes (cours, réunions)
class NoteCreate(BaseModel):
    title: str = Field(default="", max_length=200)
    subject: str = Field(default="", max_length=100)
    # « micro » : enregistrement à venir ; « texte » : page écrite à la main (Markdown), prête tout de suite.
    source: Literal["micro", "texte"] = "micro"
    parent: str | None = Field(default=None, max_length=80)
    markdown: str = Field(default="", max_length=notes.MAX_MARKDOWN)
    icon: str = Field(default="", max_length=64)


class NotePatch(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    subject: str | None = Field(default=None, max_length=100)
    markdown: str | None = None
    # Version du texte ouverte par l'éditeur : un texte changé ailleurs depuis n'est pas écrasé (409).
    base_rev: int | None = None
    favorite: bool | None = None
    # Actions trouvées par l'IA dans des notes de cours ou de réunion : déjà proposées (ajoutées ou ignorées).
    actions_seen: bool | None = None
    icon: str | None = Field(default=None, max_length=64)
    # Couverture : vide pour la retirer, ou l'image d'avant (« Annuler ») ; partie visible, de haut en bas.
    cover: str | None = Field(default=None, max_length=40)
    cover_y: int | None = Field(default=None, ge=0, le=100)
    # Présent (même nul) : la page change de place (nul = à la racine).
    parent: str | None = Field(default=None, max_length=80)


class NoteRetry(BaseModel):
    step: Literal["transcribing", "writing"] = "transcribing"


def _note_error(exc: Exception) -> HTTPException:
    if isinstance(exc, notes.NoteNotFound):
        return HTTPException(404, str(exc))
    if isinstance(exc, UnicodeError):
        return HTTPException(400, "Texte illisible : il contient un caractère Unicode invalide")
    return HTTPException(400, str(exc))


async def _notes_changed() -> None:
    await _broadcast_all({"type": "notes"})


_reindex_pending = False


def _reindex_notes_soon(delay: float = 4.0) -> None:
    """Page enregistrée au fil de la frappe (toutes les secondes ou presque) : une seule réindexation quelques
    secondes après, pas une par enregistrement."""
    global _reindex_pending
    if _reindex_pending:
        return
    _reindex_pending = True

    async def later() -> None:
        global _reindex_pending
        try:
            await asyncio.sleep(delay)
        finally:
            _reindex_pending = False
        await memory.reindex()

    alerts.schedule(later())


@app.get("/api/notes")
async def notes_list() -> dict[str, Any]:
    return {"notes": await asyncio.to_thread(notes.listing), "stt": voice.availability()["stt"]}


@app.post("/api/notes")
async def notes_create(body: NoteCreate) -> dict[str, Any]:
    try:
        meta = await asyncio.to_thread(notes.create, body.title, body.subject, body.source, body.parent,
                                       body.markdown, body.icon)
    except (notes.NoteNotFound, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc
    if body.source == "texte":
        alerts.schedule(memory.reindex())
    await _notes_changed()
    return meta


STALLED_DAYS = 7


@app.get("/api/review/week")
async def week_review() -> dict[str, Any]:
    """Revue de la semaine : la Todo, et les tickets fermés ces sept jours ou « en cours » sans mouvement depuis."""
    out = await asyncio.to_thread(work.week_review)
    out["tickets_done"], out["stalled"] = 0, []
    if settings.work.enabled:
        try:
            board = await work.ticket_board()
        except Exception:  # noqa: BLE001 - GitHub injoignable : la revue de la Todo reste
            board = []
        cutoff = datetime.now(UTC) - timedelta(days=STALLED_DAYS)

        def when(t: dict[str, Any]) -> datetime | None:
            try:
                return datetime.fromisoformat(str(t.get("updated_at") or "").replace("Z", "+00:00"))
            except ValueError:
                return None

        out["tickets_done"] = sum(1 for t in board if t.get("status") == "fait" and (when(t) or cutoff) > cutoff)
        out["stalled"] = [{"number": t["number"], "title": t["title"]} for t in board
                          if t.get("status") == "en cours" and (w := when(t)) is not None and w < cutoff][:5]
    return out


@app.get("/api/search")
async def global_search(q: str = "") -> dict[str, Any]:
    """Recherche globale du Studio (⌘K) : tâches, pages, conversations et tickets."""
    return await recherche.search(q, memory)


@app.get("/api/notes/search")
async def notes_search(q: str = "") -> dict[str, Any]:
    """Recherche dans tout le texte des notes (titre, contenu, transcription), sans accents ni majuscules."""
    return {"hits": await asyncio.to_thread(notes.search, q[:200])}


@app.get("/api/notes/trash")
async def notes_trash() -> dict[str, Any]:
    return {"pages": await asyncio.to_thread(notes.trash_listing), "days": notes.TRASH_DAYS}


@app.post("/api/notes/trash/{note_id}/restore")
async def notes_restore(note_id: str) -> dict[str, Any]:
    try:
        meta = await asyncio.to_thread(notes.restore, note_id)
    except (notes.NoteNotFound, ValueError) as exc:
        raise _note_error(exc) from exc
    alerts.schedule(memory.reindex())
    await _notes_changed()
    return meta


@app.delete("/api/notes/trash/{note_id}")
async def notes_purge(note_id: str) -> dict[str, int]:
    try:
        count = await asyncio.to_thread(notes.purge, note_id)
    except notes.NoteNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"purged": count}


@app.get("/api/notes/{note_id}")
async def notes_detail(note_id: str) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(notes.detail, note_id)
    except notes.NoteNotFound as exc:
        raise HTTPException(404, str(exc)) from exc


@app.patch("/api/notes/{note_id}")
async def notes_patch(note_id: str, body: NotePatch) -> dict[str, Any]:
    try:
        # Tout ou rien : un déplacement refusé ou un texte modifié ailleurs n'applique pas le renommage.
        meta = await asyncio.to_thread(
            notes.patch, note_id, title=body.title, subject=body.subject, favorite=body.favorite, icon=body.icon,
            parent=body.parent, move="parent" in body.model_fields_set, actions_seen=body.actions_seen,
            markdown=body.markdown, base_rev=body.base_rev, cover=body.cover, cover_y=body.cover_y)
        if body.markdown is not None:
            _reindex_notes_soon()
    except notes.NoteConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except (notes.NoteNotFound, ValueError) as exc:
        raise _note_error(exc) from exc
    await _notes_changed()
    return meta


@app.post("/api/notes/{note_id}/audio")
async def notes_audio(note_id: str, request: Request, seq: int = 0) -> dict[str, Any]:
    """Morceau d'audio du micro (corps brut, toutes les ~30 s), numéroté à partir de 0."""
    data = await request.body()
    try:
        meta = await asyncio.to_thread(notes.add_chunk, note_id, seq, data)
    except (notes.NoteNotFound, ValueError) as exc:
        raise _note_error(exc) from exc
    return {"chunks": meta["chunks"]}


@app.post("/api/notes/{note_id}/import")
async def notes_import(note_id: str, file: UploadFile = File(...)) -> dict[str, Any]:
    """Enregistrement déjà fait (dictaphone, visio) : transcrit et mis en notes comme un enregistrement du Studio."""
    # Recopié par blocs depuis le fichier temporaire du serveur web (jusqu'à 2 Go), jamais lu en entier en mémoire.
    try:
        meta = await asyncio.to_thread(notes.import_audio, note_id, file.file, file.filename or "")
    except (notes.NoteNotFound, ValueError) as exc:
        raise _note_error(exc) from exc
    await _notes_changed()
    return meta


@app.post("/api/notes/{note_id}/photo")
async def notes_photo(note_id: str, file: UploadFile = File(...), at: float | None = None) -> dict[str, Any]:
    data = await file.read(notes.MAX_PHOTO + 1)
    try:
        meta = await asyncio.to_thread(notes.add_photo, note_id, data, at)
    except (notes.NoteNotFound, ValueError) as exc:
        raise _note_error(exc) from exc
    await _notes_changed()
    return {"photos": meta["photos"]}


@app.post("/api/notes/{note_id}/cover")
async def notes_cover(note_id: str, file: UploadFile = File(...)) -> dict[str, Any]:
    """Image de couverture, tout en haut de la page (hors de son texte)."""
    data = await file.read(notes.MAX_PHOTO + 1)
    try:
        meta = await asyncio.to_thread(notes.set_cover, note_id, data)
    except (notes.NoteNotFound, ValueError) as exc:
        raise _note_error(exc) from exc
    await _notes_changed()
    return {"cover": meta["cover"], "cover_y": meta["cover_y"]}


@app.post("/api/notes/{note_id}/finish")
async def notes_finish(note_id: str) -> dict[str, Any]:
    try:
        meta = await asyncio.to_thread(notes.finish, note_id)
    except (notes.NoteNotFound, ValueError) as exc:
        raise _note_error(exc) from exc
    await _notes_changed()
    return meta


@app.post("/api/notes/{note_id}/retry")
async def notes_retry(note_id: str, body: NoteRetry) -> dict[str, Any]:
    try:
        meta = await asyncio.to_thread(notes.retry, note_id, body.step)
    except (notes.NoteNotFound, ValueError) as exc:
        raise _note_error(exc) from exc
    await _notes_changed()
    return meta


@app.get("/api/notes/{note_id}/files/{name}")
async def notes_file(note_id: str, name: str) -> FileResponse:
    try:
        return FileResponse(notes.file_path(note_id, name), headers={"Cache-Control": "private, max-age=86400"})
    except notes.NoteNotFound as exc:
        raise HTTPException(404, str(exc)) from exc


class NoteAppend(BaseModel):
    markdown: str = Field(min_length=1, max_length=200_000)


@app.post("/api/notes/{note_id}/append")
async def notes_append(note_id: str, body: NoteAppend) -> dict[str, Any]:
    """Passage ajouté à la fin d'une page (outil note_append de l'IA, depuis une session Claude Code)."""
    try:
        meta = await asyncio.to_thread(notes.append_markdown, note_id, body.markdown)
    except (notes.NoteNotFound, ValueError) as exc:
        raise _note_error(exc) from exc
    _reindex_notes_soon()
    await _notes_changed()
    return meta


@app.post("/api/notes/{note_id}/duplicate")
async def notes_duplicate(note_id: str) -> dict[str, Any]:
    try:
        meta = await asyncio.to_thread(notes.duplicate, note_id)
    except (notes.NoteNotFound, ValueError) as exc:
        raise _note_error(exc) from exc
    alerts.schedule(memory.reindex())
    await _notes_changed()
    return meta


@app.delete("/api/notes/{note_id}")
async def notes_delete(note_id: str) -> dict[str, int]:
    """À la corbeille, avec ses sous-pages (restaurables 30 jours)."""
    try:
        count = await asyncio.to_thread(notes.delete, note_id)
    except (notes.NoteNotFound, ValueError) as exc:
        raise _note_error(exc) from exc
    alerts.schedule(memory.reindex())
    await _notes_changed()
    return {"trashed": count}


@app.get("/api/memory/stats")
async def memory_stats() -> dict[str, Any]:
    return {"dir": str(settings.memory_path), **memory.last_index}


@app.get("/api/screenshots/{filename}")
async def screenshot(filename: str) -> FileResponse:
    safe_name = Path(filename).name
    target = (settings.data_path / "screenshots" / safe_name).resolve()
    if not target.is_file():
        raise HTTPException(404, "Capture introuvable")
    return FileResponse(target, media_type="image/png")


@app.post("/api/voice/stt")
async def stt(audio: UploadFile = File(...), live: bool = False, start: float = 0) -> dict[str, Any]:
    """Transcription d'un enregistrement. `live` : dictée en cours, enregistrement pas fini (voice.transcribe_live)."""
    if not voice.availability()["stt"]:
        raise HTTPException(503, STT_MISSING)
    data = await audio.read()
    if not data:
        raise HTTPException(400, "Audio vide")
    if live:
        return await voice.transcribe_live(data, start)
    return {"text": await voice.transcribe(data, suffix_for(audio.content_type, audio.filename))}


@app.post("/api/voice/tts")
async def tts(body: TtsBody) -> Response:
    if not voice.availability()["tts"]:
        raise HTTPException(503, TTS_MISSING)
    return Response(await voice.synthesize(body.text), media_type="audio/wav")


async def warm_for_talk() -> None:
    """Début d'une conversation vocale (le bip) : pendant qu'on parle, les modèles qui vont servir se chargent —
    Whisper et Kokoro, le modèle de recherche dans la mémoire, et le modèle de chat du mode en cours (le PC en
    premier). Sans cela, le premier tour attendait ~30 s : Qwen4 remontait sur la carte graphique (~24 s) et la
    recherche dans la mémoire rechargeait son modèle (~8 s), alors que la réponse elle-même prend moins d'une
    seconde."""
    async def chat_model() -> None:
        if router.mode not in (Mode.AUTO, Mode.MAC_ONLY, Mode.PC_FIXE):
            return                          # Claude, Gemini… : rien à charger ici ; Privé : jamais touché d'office
        route = await router.route(router.mode)
        if route.engines:
            await llm.warmup(route.engines[0])

    async def memory_model() -> None:
        if settings.agent.rag_auto_inject:
            await llm.embed(memory.embed_base_url, memory.embed_model, ["bonjour"])

    parts = ("voix (Whisper, Kokoro)", "modèle de chat", "modèle de la mémoire")
    results = await asyncio.gather(voice.preload(), chat_model(), memory_model(), return_exceptions=True)
    for part, res in zip(parts, results, strict=True):
        if isinstance(res, BaseException):
            log.info("Préchauffage de la conversation vocale, %s : %s", part, res or type(res).__name__)


@app.post("/api/voice/preload")
async def voice_preload(stt: bool = False) -> dict[str, Any]:
    """Prépare une conversation vocale (appelé au bip, par l'appli et par la page) : tout se charge en tâche de
    fond, la réponse part aussitôt. `stt` : Whisper seul, pour une dictée que macOS écrit et qui sera relue."""
    task = asyncio.create_task(voice.preload_stt() if stt else warm_for_talk())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return {"ok": True}


# ---------------------------------------------------------------- travail : todo + tickets


class TodoBody(BaseModel):
    # Le contenu (titre vide ou trop long, priorité inconnue, date illisible) est vérifié par work.py, pour les
    # outils MCP aussi, avec une erreur 400 lisible (une limite ici donnerait un 422 que le Studio n'affiche pas).
    title: str | None = None
    notes: str | None = None
    project: str | None = None
    priority: str | None = None
    due: str | None = None
    done: bool | None = None
    remind_at: str | None = None
    # Instant exact du rappel (secondes depuis 1970) : rappel relatif du Studio (« dans 30 min »), qui ne doit pas
    # dépendre de la lecture de l'heure murale au changement d'heure. Il l'emporte sur remind_at (work._remind_pair).
    remind_ts: float | None = None
    ticket: int | None = None
    # Page de notes et conversation du chat liées (vide = délier).
    note: str | None = Field(default=None, max_length=80)
    conversation: str | None = Field(default=None, max_length=80)
    # « Reporter 1 h » d'une notification : l'heure est calculée ici, à l'heure du Mac, et non sur
    # le téléphone (qui peut être réglé sur un autre fuseau).
    snooze_minutes: int | None = Field(default=None, gt=0, le=7 * 24 * 60)
    # Rappel répété : jour, ouvres, semaine, mois, an (vide = une fois). Cochée, la tâche repart au suivant.
    recur: str | None = Field(default=None, max_length=10)
    # Début de la série répétée, s'il diffère du premier rappel (« le 31 de chaque mois » tapé en avril).
    recur_anchor: str | None = Field(default=None, max_length=25)
    # Bouton d'une notification (service worker, appli Android) : sans effet si elle parle d'une fois déjà passée.
    from_notification: bool | None = None
    # Ajout fait hors connexion dans Nova Studio : son identifiant, pour ne le créer qu'une fois (work.todo_add).
    client_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{16}$")


class TicketBody(BaseModel):
    title: str
    body: str = ""
    steps: list[str] = []
    labels: list[str] = []
    parent: int | None = None


class TicketPatch(BaseModel):
    status: str | None = None
    step: int | None = None
    # Texte de l'étape `step` vu par le client : refusé s'il ne correspond plus (plan modifié entre-temps).
    step_text: str | None = None
    step_done: bool = True
    add_steps: list[str] = []
    comment: str | None = None
    title: str | None = None
    # Corps complet (remplace l'ancien) et `version` de la fiche lue : refusé (409) si le corps a changé depuis.
    body: str | None = None
    expected_version: str | None = Field(default=None, max_length=64)
    # Ticket à lier : numéro du dépôt, ou « propriétaire/dépôt#N » pour un ticket d'un autre dépôt.
    link: int | str | None = None
    link_kind: str | None = None
    unlink: bool = False


_reminder_tries: dict[tuple[int, Any], int] = {}
# Canaux déjà réussis pour un rappel retenté (machine, Studio, push) : ils ne repartent pas.
_reminder_channels: dict[tuple[int, Any], set[str]] = {}


async def reminders_forever() -> None:
    """Toutes les 30 s : les rappels de la todo arrivés à échéance partent en notification sur la machine maison
    (un clic ouvre le ticket ou la todo), dans le Studio et sur les téléphones. Toutes les heures : les fichiers
    partagés laissés sans suite depuis plus de 24 h sont effacés (sharing.py)."""
    cleaned = time.monotonic()
    while True:
        if time.monotonic() - cleaned >= 3600:
            cleaned = time.monotonic()
            await asyncio.to_thread(sharing.cleanup)
        try:
            pending = await asyncio.to_thread(work.todo_pending_reminders)
            # Un rappel retenté qui a quitté la file (reporté, tâche répétée cochée, supprimé) repart à zéro quand il
            # revient : ni ses canaux « déjà réussis » ni ses essais ne valent pour sa nouvelle heure.
            # Clé : la tâche et l'instant de sa fois (une tâche répétée qui passe à la fois suivante pendant un
            # envoi retenté repart sur tous les canaux, sans hériter de ceux déjà réussis pour l'autre fois).
            due_ids = {(t["id"], t.get("remind_ts")) for t in pending}
            for stale in (set(_reminder_channels) | set(_reminder_tries)) - due_ids:
                _reminder_channels.pop(stale, None)
                _reminder_tries.pop(stale, None)
            for t in pending:
                # Chaque rappel et chaque canal à part : une notification de la machine qui échoue ne doit
                # priver ni le téléphone de ce rappel, ni les rappels suivants de la même minute. Au nouvel essai,
                # seuls les canaux pas encore réussis repartent (pas une bannière de plus sur la machine).
                key = (t["id"], t.get("remind_ts"))
                done = _reminder_channels.setdefault(key, set())
                where = f"Ticket #{t['ticket']} · " if t.get("ticket") else ""
                url = f"/?ticket={t['ticket']}" if t.get("ticket") else "/?view=work"
                for label, make in (
                    ("machine", functools.partial(oskit.notify, "Rappel Nova", f"{where}{t['title']}", url=url)),
                    ("Studio", functools.partial(_broadcast_all, {"type": "work", "kind": "reminder", "todo": t})),
                    ("push", functools.partial(push.send_all, "Rappel", f"{where}{t['title']}", url=url,
                                               tag=f"todo-{t['id']}", todo_id=t["id"],
                                               badge=work.attention_count())),
                ):
                    if label in done:
                        continue
                    try:
                        res = await asyncio.wait_for(make(), 20)
                        # Réussi : la machine l'a affiché (vrai), au moins un appareil l'a reçu (nombre > 0) ; le
                        # Studio ne dit rien (aucun onglet ouvert la nuit), il compte comme fait.
                        if label == "Studio" or res:
                            done.add(label)
                    except Exception:  # noqa: BLE001
                        log.exception("rappel %s (%s)", t.get("id"), label)
                # Livré : sur un téléphone, ou sur la machine s'il n'y a aucun téléphone. Une bannière du Mac au réveil,
                # Wi-Fi pas encore revenu, ne suffit pas : envoi refusé sur tous les appareils (0), nouvel essai.
                # Marqué une fois livré : un redémarrage pendant l'envoi le renvoie au lieu de le perdre. Rien de
                # livré : nouvel essai au prochain tour, abandonné après quelques échecs.
                delivered = "push" in done or ("machine" in done and push.active_count() == 0)
                tries = _reminder_tries.get(key, 0) + 1
                if delivered or tries >= 5:
                    _reminder_tries.pop(key, None)
                    _reminder_channels.pop(key, None)
                    await asyncio.to_thread(work.todo_mark_reminded, t["id"], t["remind_at"], t.get("remind_ts"))
                else:
                    _reminder_tries[key] = tries
        except Exception:  # noqa: BLE001 - un rappel raté ne doit pas tuer la boucle
            log.exception("rappels")
        await asyncio.sleep(30)


async def _work_changed(kind: str) -> None:
    if kind == "ticket":
        work.invalidate_board()
    await _broadcast_all({"type": "work", "kind": kind})


class WorkChanged(BaseModel):
    kind: Literal["todo", "ticket", "notes"] = "ticket"
    # Changement de statut fait par un agent (outils nova-work de Claude Code et Gemini) : alerte si « bloqué ».
    ticket: int | None = None
    status: str | None = None
    # Statut d'avant le changement : un ticket déjà « bloqué » qu'on repasse à « bloqué » ne réalerte pas.
    previous: str | None = None
    actor: str | None = None


@app.post("/api/work/changed")
async def work_changed(body: WorkChanged) -> dict[str, bool]:
    """Signal des outils MCP nova-work (sessions Claude, Nova) : le Studio recharge tout de suite."""
    if body.kind == "notes":
        await _notes_changed()
        _reindex_notes_soon()
        return {"ok": True}
    await _work_changed(body.kind)
    if body.ticket and body.status:
        alerts.schedule(alerts.ticket_status(body.ticket, body.status, body.actor or "outil", body.previous))
    return {"ok": True}


def _work_error(exc: Exception) -> HTTPException:
    # Corps du ticket changé depuis la lecture du client : 409, le Studio relit la fiche.
    if isinstance(exc, work.TicketConflict):
        return HTTPException(409, str(exc))
    if isinstance(exc, work.TicketNotFound) or (isinstance(exc, RuntimeError) and work._NOT_FOUND.search(str(exc))):
        return HTTPException(404, str(exc))
    if isinstance(exc, RuntimeError):   # GitHub injoignable ou en erreur : pas la faute de la demande
        return HTTPException(502, str(exc))
    return HTTPException(400, str(exc))


async def _check_todo_ticket(number: int | None) -> None:
    """Ticket lié à une tâche : un numéro qui n'existe pas (mal tapé) est refusé, sinon la pastille « #N » de la
    tâche mènerait nulle part. GitHub injoignable ou tickets désactivés : accepté (ajout hors connexion)."""
    if not number or number < 0 or not settings.work.enabled:
        if number is not None and number < 0:
            raise HTTPException(400, "Numéro de ticket invalide")
        return
    try:
        await work.ticket_get(number)
    except work.TicketNotFound as exc:
        raise HTTPException(400, f"Ticket #{number} introuvable : vérifie son numéro.") from exc
    except (RuntimeError, ValueError, work.TicketsDisabled):
        return


def _linked(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Titres des pages et conversations liées aux tâches (pastilles cliquables dans la Todo). Une page supprimée
    ou une conversation effacée n'a plus de titre : la pastille disparaît, le lien reste (page restaurable)."""
    pages = notes.titles() if any(t.get("note") for t in items) else {}
    convs = memory.conversation_titles([t["conversation"] for t in items if t.get("conversation")])
    for t in items:
        page = pages.get(t.get("note") or "")
        t["note_title"] = page["title"] if page else None
        t["note_icon"] = page["icon"] if page else ""
        t["conversation_title"] = convs.get(t.get("conversation") or "")
    return items


@app.get("/api/todos")
async def list_todos(include_done: bool = False, project: str = "", note: str = "",
                     conversation: str = "") -> list[dict[str, Any]]:
    return await asyncio.to_thread(lambda: _linked(work.todo_list(include_done, project, note, conversation)))


@app.post("/api/todos")
async def add_todo(body: TodoBody) -> dict[str, Any]:
    await _check_todo_ticket(body.ticket)
    remind_at, remind_ts = body.remind_at or "", body.remind_ts
    if body.snooze_minutes:
        # « Dans N minutes » à l'ajout, compté ici comme pour le report (il était ignoré).
        later = datetime.now(UTC) + timedelta(minutes=body.snooze_minutes)
        remind_at, remind_ts = later.astimezone().strftime("%Y-%m-%dT%H:%M"), later.timestamp()
    try:
        item = work.todo_add(body.title or "", body.notes or "", body.project or "perso", body.priority or "normale",
                             body.due or "", remind_at, body.ticket, body.client_id or "", body.note,
                             body.conversation, remind_ts, body.recur or "", body.recur_anchor or "")
    except ValueError as exc:
        raise _work_error(exc) from exc
    await _work_changed("todo")
    return (await asyncio.to_thread(_linked, [item]))[0]


@app.patch("/api/todos/{todo_id}")
async def patch_todo(todo_id: int, body: TodoBody) -> dict[str, Any]:
    fields = body.model_dump(exclude={"snooze_minutes", "client_id", "from_notification"})
    if body.from_notification and (body.done or body.snooze_minutes) and \
            await asyncio.to_thread(work.todo_stale_notice, todo_id):
        rows = [t for t in await asyncio.to_thread(work.todo_list, include_done=True) if t["id"] == todo_id]
        if rows:
            return (await asyncio.to_thread(_linked, rows))[0]
    # 400 et non 404 : la file hors connexion du Studio prend un 404 pour « tâche déjà supprimée ».
    await _check_todo_ticket(body.ticket)
    if body.snooze_minutes and await asyncio.to_thread(_todo_done, todo_id):
        # « Reporter » d'une notification restée affichée alors que la tâche est faite (cochée ailleurs) : rien
        # à reporter, la tâche reste faite et sans nouveau rappel.
        fields.pop("snooze_minutes", None)
        body.snooze_minutes = None
    if body.snooze_minutes:
        # Temps réel écoulé, gardé comme instant : au changement d'heure, « dans 1 h » reste une heure, même
        # quand l'heure murale revient la même (02:15 reporté d'une heure à l'automne donne 02:15).
        later = datetime.now(UTC) + timedelta(minutes=body.snooze_minutes)
        fields["remind_at"] = later.astimezone().strftime("%Y-%m-%dT%H:%M")  # affichage ; l'instant l'emporte
        fields["remind_ts"] = later.timestamp()
        fields["keep_anchor"] = True   # tâche répétée : seule cette fois est reportée, pas la série
    try:
        item = work.todo_update(todo_id, **fields)
    except work.TodoNotFound as exc:
        # 404 seulement pour une tâche absente : la file hors connexion de l'appli tient un 404 sur « fait »
        # pour déjà traité (tâche supprimée entre-temps).
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise _work_error(exc) from exc
    await _work_changed("todo")
    return (await asyncio.to_thread(_linked, [item]))[0]


def _todo_done(todo_id: int) -> bool:
    return any(t["id"] == todo_id and t["done"] for t in work.todo_list(include_done=True))


class ReminderActionBody(BaseModel):
    action: Literal["done", "snooze"]


@app.post("/api/todos/{todo_id}/reminder")
async def todo_reminder_action(todo_id: int, body: ReminderActionBody) -> dict[str, Any]:
    """Boutons « Fait » et « Reporter 1 h » d'un rappel de l'appli Android (NovaActionReceiver.kt) : comme le
    PATCH du service worker de la PWA, en POST (que la pile HTTP d'Android envoie partout)."""
    change = TodoBody(done=True, from_notification=True) if body.action == "done" \
        else TodoBody(snooze_minutes=60, from_notification=True)
    return await patch_todo(todo_id, change)


@app.delete("/api/todos/{todo_id}")
async def delete_todo(todo_id: int) -> dict[str, Any]:
    try:
        res = work.todo_delete(todo_id)
    except work.TodoNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    await _work_changed("todo")
    return res


@app.get("/api/tickets")
async def list_tickets(state: str = "open", label: str = "", search: str = "") -> list[dict[str, Any]]:
    if not settings.work.enabled:
        return []  # pas de dépôt de tickets : vues vides, jamais d'erreur
    try:
        return await work.ticket_list(state, label, search)
    except RuntimeError as exc:
        raise HTTPException(502, f"GitHub : {exc}") from exc


@app.get("/api/tickets/board")
async def ticket_board(response: Response) -> list[dict[str, Any]]:
    if not settings.work.enabled:
        return []
    try:
        rows = await work.ticket_board()
    except RuntimeError as exc:
        raise HTTPException(502, f"GitHub : {exc}") from exc
    for row in rows:
        row["session"] = _last_session(row["number"])
    if work.board_stale:
        # GitHub refuse (panne, quota, gh déconnecté) : c'est le dernier tableau connu, l'interface le dit.
        at, err = work.board_stale
        response.headers["X-Nova-Stale-Error"] = quote(f"GitHub : {err}"[:300])
        response.headers["X-Nova-Stale-At"] = str(int(at * 1000)) if at else ""
    return rows


def _last_session(number: int) -> dict[str, Any] | None:
    """Dernière session « Confier à Claude » du ticket (lancée dans l'appli), pour proposer de la reprendre."""
    try:
        convs = memory.conversations_for_ticket(number, limit=1, repo=work.ticket_sessions_repo(memory))
    except Exception:  # noqa: BLE001
        return None
    if not convs:
        return None
    c = convs[0]
    meta = c["meta"]
    live = c["id"] in agent.activity
    state = "running" if live else (meta.get("ticket_state") or "done")
    if state == "running" and not live:
        state = "interrupted"
    return {"conversation_id": c["id"], "state": state,
            "ended_at": None if live else meta.get("ticket_ended") or c["updated_at"]}


@app.get("/api/tickets/{number}")
async def get_ticket(number: int) -> dict[str, Any]:
    try:
        return await work.ticket_get(number)
    except work.TicketNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(502, f"GitHub : {exc}") from exc


@app.get("/api/tickets/{number}/sessions")
async def ticket_sessions(number: int, elsewhere: bool = False) -> list[dict[str, Any]]:
    """Sessions « Confier à Claude » de ce ticket, avec leur état en direct (fiche du ticket). `elsewhere` : celles
    du ticket du même numéro dans un autre dépôt (réglage changé depuis), rubrique « Autres dépôts »."""
    out = []
    for c in memory.conversations_for_ticket(number, repo=work.ticket_sessions_repo(memory), elsewhere=elsewhere):
        meta = c["meta"]
        live = agent.activity.get(c["id"])
        state = meta.get("ticket_state") or "done"
        if live:
            state = "running"
        elif state == "running":
            state = "interrupted"  # backend relancé pendant la session
        reply = (c["last_reply"] or "").strip()
        out.append({
            "conversation_id": c["id"],
            "title": c["title"],
            "started_at": meta.get("ticket_started") or c["created_at"],
            "ended_at": None if live else meta.get("ticket_ended"),
            "state": state,
            "label": live.get("label") if live else None,
            "excerpt": reply[:280] if reply else None,
            "repo": meta.get("ticket_repo"),
        })
    return out


@app.post("/api/tickets")
async def create_ticket(body: TicketBody) -> dict[str, Any]:
    try:
        item = await work.ticket_create(body.title, body.body, body.steps, body.labels, body.parent)
    except (RuntimeError, ValueError) as exc:
        raise _work_error(exc) from exc
    await _work_changed("ticket")
    return item


@app.patch("/api/tickets/{number}")
async def patch_ticket(number: int, body: TicketPatch) -> dict[str, Any]:
    # Une écriture qui réussit puis une suivante qui échoue (statut posé, commentaire refusé) :
    # les autres appareils doivent quand même recharger.
    try:
        return await _patch_ticket(number, body)
    finally:
        await _work_changed("ticket")


async def _patch_ticket(number: int, body: TicketPatch) -> dict[str, Any]:
    try:
        item: dict[str, Any] | None = None
        if body.status:
            item = await work.ticket_set_status(number, body.status)
            item.pop("previous_status", None)
        if body.step is not None:
            item = await work.ticket_step(number, body.step, body.step_done, body.step_text)
        if body.add_steps:
            item = await work.ticket_add_steps(number, body.add_steps)
        if body.title or body.body is not None:
            await work.ticket_edit(number, title=body.title or None, body=body.body,
                                   expected_version=body.expected_version)
            item = None
        if body.link:
            await work.ticket_link(number, body.link, body.link_kind or "enfant", remove=body.unlink)
            item = None
        if body.comment:
            await work.ticket_comment(number, body.comment)
            item = None
        # Statut et étapes rendent déjà le ticket relu : pas de seconde lecture GitHub.
        if item is None:
            item = await work.ticket_reread(number)
    except (RuntimeError, ValueError) as exc:
        raise _work_error(exc) from exc
    return item


async def _require_ticket(number: int) -> None:
    """Ticket qui n'existe pas (numéro mal tapé) ou tickets désactivés : refusé avant d'écrire le moindre fichier.
    404 seulement pour un ticket vraiment absent ; GitHub injoignable (réseau, gh pas connecté) : 502."""
    if not settings.work.enabled:
        raise HTTPException(409, "Tickets désactivés sur cette installation")
    try:
        await work.ticket_get(number)
    except (work.TicketNotFound, ValueError) as exc:
        raise HTTPException(404, f"Ticket #{number} introuvable : vérifie son numéro.") from exc
    except RuntimeError as exc:
        raise HTTPException(502, f"GitHub injoignable, réessaie plus tard ({str(exc)[:200]})") from exc


@app.post("/api/tickets/{number}/files")
async def upload_ticket_file(number: int, file: UploadFile = File(...)) -> dict[str, Any]:
    await _require_ticket(number)
    data = await file.read(_TICKET_FILE_MAX + 1)
    if len(data) > _TICKET_FILE_MAX:
        raise HTTPException(413, too_big_message(_TICKET_FILE_MAX))
    saved = work.ticket_save_file(number, file.filename or "fichier", data)
    try:
        await work.ticket_file_comment(number, f"Fichier joint : `{saved['name']}` (sur le Mac : `{saved['path']}`)")
    except RuntimeError:
        pass
    await _work_changed("ticket")
    return saved


@app.post("/api/share/files")
async def share_file(request: Request, file: UploadFile = File(...)) -> dict[str, Any]:
    """« Partager > Nova » d'un fichier (appli Android) : déposé en attendant le choix fait sur la page de partage."""
    data = await file.read(sharing.MAX_BYTES + 1)
    await file.close()
    try:
        return sharing.put(file.filename or "fichier", data)
    except ValueError as exc:
        raise HTTPException(413 if data else 400, str(exc)) from exc


@app.get("/api/share/files")
async def shared_files(ids: str = "") -> list[dict[str, Any]]:
    return sharing.info([i for i in ids.split(",") if i])


class ShareTicketBody(BaseModel):
    number: int = Field(gt=0)


@app.post("/api/share/files/{fid}/keep")
async def keep_shared_file(fid: str) -> dict[str, Any]:
    try:
        kept = sharing.keep(fid)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    alerts.schedule(memory.reindex())   # rangé dans la mémoire : cherchable tout de suite
    return kept


@app.post("/api/share/files/{fid}/ticket")
async def attach_shared_file(fid: str, body: ShareTicketBody) -> dict[str, Any]:
    # Ticket qui n'existe pas (numéro mal tapé) : refusé avant de déplacer le fichier, qui reste partagé.
    await _require_ticket(body.number)
    try:
        saved = sharing.to_ticket(fid, body.number)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    try:
        await work.ticket_file_comment(body.number, f"Fichier joint depuis le téléphone : `{saved['name']}`")
    except RuntimeError:
        pass
    await _work_changed("ticket")
    return saved


@app.get("/api/tickets/{number}/files/{name}")
async def get_ticket_file(number: int, name: str, download: bool = False) -> FileResponse:
    try:
        path = work.ticket_file_path(number, name)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    # Les fichiers joints viennent de partout (sessions Claude, glisser-déposer) et sont servis sur
    # la même origine que le Studio : seuls les formats inertes s'ouvrent dans le navigateur, le
    # texte toujours en text/plain. HTML, SVG et le reste se téléchargent, ils n'exécutent rien.
    ext = path.suffix.lower()
    headers = {"X-Content-Type-Options": "nosniff"}
    if ext in _INLINE_TEXT and not download:
        headers["Content-Security-Policy"] = "sandbox"
        return FileResponse(path, media_type="text/plain; charset=utf-8", headers=headers)
    if ext in _INLINE_SAFE and not download:
        if ext != ".pdf":
            headers["Content-Security-Policy"] = "sandbox"
        return FileResponse(path, headers=headers)
    return FileResponse(path, filename=path.name, headers=headers)


_INLINE_SAFE = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".heic", ".pdf"}
_INLINE_TEXT = {".txt", ".log", ".md", ".json", ".csv", ".yaml", ".yml"}


@app.delete("/api/tickets/{number}/files/{name}")
async def delete_ticket_file(number: int, name: str) -> dict[str, Any]:
    try:
        res = work.ticket_delete_file(number, name)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    await _work_changed("ticket")
    return res


class PushSubscribe(BaseModel):
    subscription: dict[str, Any]
    label: str = ""


@app.get("/api/push/key")
async def push_key() -> dict[str, Any]:
    return {"key": push.public_key(), "devices": push.active_count()}


@app.post("/api/push/subscribe")
async def push_subscribe(body: PushSubscribe, request: Request) -> dict[str, Any]:
    try:
        # Rattaché à l'appareil qui s'abonne : le retirer coupe aussi ses notifications.
        return push.subscribe(body.subscription, body.label, _device_of(request))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


class NativePushBody(BaseModel):
    # « fcm » : jeton et clé de l'appareil ; « poll » : relève toutes les 15 min environ (pas de Firebase).
    mode: Literal["fcm", "poll"] = "fcm"
    token: str = Field(default="", max_length=4096)
    key: str = Field(default="", max_length=200)
    label: str = Field(default="", max_length=60)
    project: str = Field(default="", max_length=100)   # projet Firebase de la construction de l'appli
    # Identifiant de l'installation de l'appli (FCM et relève) : sert seulement quand l'appairage est coupé.
    install: str = Field(default="", max_length=40)


@app.get("/api/push/native")
async def push_native_status() -> dict[str, Any]:
    """Notifications de l'appli Android : la machine maison a-t-elle un projet Firebase (fcm.py) ?"""
    return fcm.status()


@app.post("/api/push/native")
async def push_native_subscribe(body: NativePushBody, request: Request) -> dict[str, Any]:
    """L'appli Android Nova Studio s'abonne : jeton FCM et clé de chiffrement de l'appareil, ou relève."""
    if body.mode == "poll":
        try:
            return push.subscribe_poll(body.label, _app_device(request, body.install))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    st = fcm.status()
    if not st["configured"]:
        raise HTTPException(409, "Notifications de l'appli non configurées sur la machine maison (Firebase)")
    if body.project and body.project != st["project_id"]:
        raise HTTPException(409, f"Appli construite pour le projet Firebase {body.project}, machine maison configurée "
                                 f"pour {st['project_id']} : reconstruis l'appli et installe la mise à jour")
    try:
        # Même identifiant qu'en relève (app-<installation> si l'appairage est coupé) : quand l'appli passe de
        # FCM à la relève ou l'inverse, le nouvel abonnement remplace l'ancien au lieu de doubler les notifications.
        return push.subscribe_native(body.token, body.key, body.label, _app_device(request, body.install))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _app_device(request: Request, install: str = "") -> str | None:
    """Appareil de l'appli (abonnement FCM ou file de relève) : son appareil appairé ; appairage coupé,
    l'identifiant de son installation."""
    device = _device_of(request)
    if device or settings.security.device_pairing:
        return device
    install = install.strip()
    ok = 8 <= len(install) <= 40 and all(c.isalnum() or c == "-" for c in install)
    return f"app-{install}" if ok else None


@app.get("/api/push/poll")
async def push_poll(request: Request, after: int = 0, install: str = "") -> dict[str, Any]:
    """Relève de l'appli Android sans Firebase : ses notifications plus récentes que `after` (le dernier « id »
    reçu par l'appli ; les précédentes quittent la file)."""
    device = _app_device(request, install)
    if not device:
        return {"messages": [], "last": after}
    out = push.queued(device, after)
    kept = await asyncio.to_thread(_still_current, out["messages"])
    # « queued_at » ne sert qu'au tri ci-dessus : l'appli reçoit le message tel qu'il a été envoyé.
    out["messages"] = [{k: v for k, v in m.items() if k != "queued_at"} for m in kept]
    return out


def _still_current(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rappels relevés en retard (appli sans Firebase, toutes les 15 min) : ceux d'une tâche faite, supprimée ou
    déjà cochée ailleurs depuis ne sont plus montrés (ils arrivaient en retard, avec « Fait » à contretemps)."""
    ids = {int(m["todo_id"]) for m in messages if isinstance(m.get("todo_id"), int)}
    if not ids:
        return messages
    open_ids = {t["id"] for t in work.todo_list() if t["id"] in ids and not t.get("done")}
    # Cochée depuis la mise en file seulement : le rappel tout juste mis en file d'une nouvelle fois reste montré
    # (son « déjà cochée » n'est effacé qu'une fois le rappel marqué donné, juste après l'envoi).
    return [m for m in messages if not isinstance(m.get("todo_id"), int)
            or (m["todo_id"] in open_ids
                and not work.todo_checked_since(m["todo_id"], float(m.get("queued_at") or 0)))]


@app.post("/api/push/unsubscribe")
async def push_unsubscribe(body: dict[str, Any]) -> dict[str, Any]:
    return push.unsubscribe(str(body.get("endpoint", "")))


@app.get("/", include_in_schema=False)
async def home() -> Response:
    return RedirectResponse(settings.server.ui_url)
