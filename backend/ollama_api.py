"""API compatible Ollama, servie sous /ollama : n'importe quel client Ollama (dont l'app Nova
dérivée d'Enchanted) parle à Nova sans le savoir.

Les quatre modes de Nova y apparaissent comme quatre « modèles » : choisir le modèle, c'est
choisir le mode. Le routage, la bascule Mac, les outils, la mémoire et la délégation à Claude Code
restent côté Nova. Les confirmations de sécurité ne passent pas par ce flux : elles partent sur
le WebSocket /ws, que l'app écoute en parallèle.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse

from . import devices, updater
from .router import Mode

if TYPE_CHECKING:
    from .agent import Agent

VIRTUAL_MODELS: dict[str, tuple[Mode, str]] = {
    "nova-auto": (Mode.AUTO, "Auto : règles, Claude, Gemini, PC à GPU ou Mac"),
    "nova-mac": (Mode.MAC_ONLY, "Modèle local du Mac"),
    "nova-pc": (Mode.PC_FIXE, "PC à GPU"),
    "nova-claude": (Mode.CLAUDE, "Claude Code"),
    "nova-gemini": (Mode.GEMINI, "Gemini CLI (compte Google)"),
    "nova-codex": (Mode.CODEX, "Codex (compte OpenAI)"),
    "nova-antigravity": (Mode.ANTIGRAVITY, "Antigravity (compte Google)"),
}
TOOL_LABELS = {
    "memory_search": "mémoire", "memory_read": "mémoire", "memory_write": "écriture mémoire",
    "memory_edit": "écriture mémoire", "memory_list": "mémoire",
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
    """Ancienne identité d'une conversation cliente : le premier message utilisateur seul (deux discussions
    qui commençaient par « Salut » se mélangeaient). Gardée pour retrouver les conversations d'avant."""
    first = next((m.get("content", "") for m in messages if m.get("role") == "user"), "")
    return "ext-" + hashlib.sha1(first.encode("utf-8")).hexdigest()[:10]


def _norm(text: Any) -> str:
    return " ".join(str(text or "").split())[:400]


def _pair_key(user: Any, reply: Any, caller: str = "") -> str:
    # Sans appelant identifié (client natif de la machine maison), la clé garde son ancienne forme.
    head = f"{caller}\n" if caller else ""
    return "ext-pair:" + hashlib.sha1(f"{head}{_norm(user)}\n{_norm(reply)}".encode()).hexdigest()[:16]


def _deep_key(users: list[Any], replies: list[Any], caller: str = "") -> str:
    """Deux premiers échanges : départage deux discussions dont le premier échange est identique."""
    parts = [caller, _norm(users[0]), _norm(replies[0]), _norm(users[1]), _norm(replies[1])]
    return "ext-pair2:" + hashlib.sha1("\n".join(parts).encode()).hexdigest()[:16]


def caller_of(request: Request) -> str:
    """Appareil appairé derrière la requête (clé API, navigateur, app, agent vocal), ou "" pour un client natif de
    la machine maison sans jeton et quand l'appairage est coupé. Deux clés différentes ne
    partagent ainsi jamais une discussion ni une demande en attente."""
    device = device_of(request)
    return str(device["id"]) if device else ""


def device_of(request: Request) -> dict[str, Any] | None:
    """Fiche de l'appareil appairé derrière la requête (None sans jeton valable)."""
    auth = request.headers.get("authorization") or ""
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    token = token or (request.headers.get("x-nova-token") or "").strip() or request.cookies.get(devices.COOKIE, "")
    return devices.verify(token) if token else None


async def read_json(request: Request) -> dict[str, Any]:
    """Corps JSON d'une requête. Venue d'un navigateur (Origin, Sec-Fetch-Mode), elle doit l'annoncer en
    application/json : un formulaire ou un fetch « no-cors » d'une autre page (autre port de 127.0.0.1,
    autre nœud du tailnet) ne le peut pas, et ne pilote donc pas l'agent avec le cookie de l'appareil.
    Les clients natifs (Ollama, OpenAI, agent vocal) n'envoient ni Origin ni Sec-Fetch-Mode."""
    ctype = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if (request.headers.get("origin") or request.headers.get("sec-fetch-mode")) and ctype != "application/json":
        raise HTTPException(415, "Corps JSON requis (Content-Type: application/json)")
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "Corps JSON invalide") from None
    return body if isinstance(body, dict) else {}


def resolve_conversation(messages: list[dict[str, Any]], memory: Any, caller: str = "") -> str:
    """Conversation d'un client sans identifiant (Enchanted, clients OpenAI) : le client renvoie tout
    l'historique à chaque tour. Au premier tour (aucune réponse encore), une conversation neuve ; ensuite,
    le couple « premier message + première réponse reçue », propre à l'appelant (clé API). Quand ce couple
    est commun à deux discussions du même appelant, les deux premiers échanges les départagent. Une
    conversation d'avant ce changement est retrouvée par l'ancienne règle (clients natifs seulement)."""
    users = [m.get("content") for m in messages if m.get("role") == "user"]
    replies = [m.get("content") for m in messages if m.get("role") == "assistant"]
    if not replies:
        return "ext-" + uuid.uuid4().hex[:12]
    found = memory.kv_get(_pair_key(users[0] if users else "", replies[0], caller))
    if found == "":
        # Couple ambigu : jamais la conversation d'un autre fil, au pire une conversation neuve.
        if len(users) >= 2 and len(replies) >= 2:
            deep = memory.kv_get(_deep_key(users, replies, caller))
            if isinstance(deep, str) and deep:
                return deep
        return "ext-" + uuid.uuid4().hex[:12]
    if isinstance(found, str) and found:
        return found
    # L'ancien identifiant (premier message seul) est commun à tous les fils qui commencent pareil : un
    # appelant identifié n'y retombe jamais.
    return _conversation_id(messages) if not caller else "ext-" + uuid.uuid4().hex[:12]


def _remember(memory: Any, key: str, cid: str) -> None:
    known = memory.kv_get(key)
    if known is None:
        memory.kv_set(key, cid)
    elif known and known != cid:
        memory.kv_set(key, "")   # couple commun à deux fils : il ne désigne plus aucun des deux


def remember_shown(cid: str, memory: Any, messages: list[dict[str, Any]], shown: str, caller: str = "") -> None:
    """Après un tour : retient la conversation sous le texte que le client a reçu (marques d'outil, de bascule
    ou question de confirmation comprises), c'est lui qu'il renverra dans l'historique. Au premier tour, le
    couple premier message + réponse ; au deuxième, les deux échanges si ce couple est ambigu."""
    users = [m.get("content") for m in messages if m.get("role") == "user"]
    replies = [m.get("content") for m in messages if m.get("role") == "assistant"]
    if not _norm(shown) or not users:
        return
    if not replies:
        _remember(memory, _pair_key(users[0], shown, caller), cid)
    elif len(replies) == 1 and len(users) >= 2 and memory.kv_get(_pair_key(users[0], replies[0], caller)) == "":
        _remember(memory, _deep_key([users[0], users[1]], [replies[0], shown], caller), cid)


def remember_conversation(cid: str, memory: Any) -> None:
    """Premier tour relu depuis la base : remember_shown avec le premier message et la première réponse
    enregistrée. Les routeurs appellent remember_shown avec le texte envoyé ; seuls des tests passent par ici."""
    try:
        msgs = memory.messages(cid)
    except Exception:  # noqa: BLE001
        return
    first_user = next((m.get("content") for m in msgs if m.get("role") == "user"), None)
    first_reply = next((m.get("content") for m in msgs if m.get("role") == "assistant"), None)
    if first_user and first_reply:
        remember_shown(cid, memory, [{"role": "user", "content": first_user}], first_reply)


def build_router(agent: Agent) -> APIRouter:
    api = APIRouter(prefix="/ollama")

    @api.get("/", response_class=PlainTextResponse)
    @api.head("/", response_class=PlainTextResponse)
    async def root() -> str:
        return "Nova is running"

    @api.get("/api/version")
    async def version() -> dict[str, str]:
        return {"version": "0.0.0-nova"}

    @api.get("/api/tags")
    async def tags() -> dict[str, Any]:
        stamp = _now()
        return {"models": [
            {
                "name": f"{name}:latest", "model": f"{name}:latest", "modified_at": stamp, "size": 0,
                "digest": hashlib.sha256(name.encode()).hexdigest(),
                "details": {"parent_model": "", "format": "nova", "family": "nova", "families": ["nova"],
                            "parameter_size": "", "quantization_level": "", "description": desc},
            }
            for name, (_mode, desc) in VIRTUAL_MODELS.items()
        ]}

    @api.post("/api/show")
    async def show(request: Request) -> dict[str, Any]:
        body = await read_json(request)
        name = str(body.get("model") or body.get("name") or "nova-auto")
        return {"modelfile": "", "parameters": "", "template": "", "capabilities": ["completion", "tools"],
                "details": {"parent_model": "", "format": "nova", "family": "nova", "families": ["nova"],
                            "parameter_size": "", "quantization_level": ""},
                "model_info": {"nova.mode": _mode_for(name).value}}

    @api.post("/api/chat")
    async def chat(request: Request) -> Any:
        body = await read_json(request)
        model = str(body.get("model") or "nova-auto")
        messages = [m for m in body.get("messages") or [] if isinstance(m, dict)]
        last_user = next((m for m in reversed(messages) if m.get("role") == "user"), None)
        if last_user is None or not str(last_user.get("content", "")).strip():
            return JSONResponse({"error": "aucun message utilisateur"}, status_code=400)
        if updater.blocking():   # le redémarrage de la fin couperait ce tour
            return JSONResponse({"error": updater.UPDATING}, status_code=503)

        mode = _mode_for(model)
        text = str(last_user["content"])
        caller = caller_of(request)
        cid = resolve_conversation(messages, agent.memory, caller)
        shown: list[str] = []   # ce que le client reçoit et renverra dans son historique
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
            shown.append(content)
            return {"model": model, "created_at": _now(), "message": {"role": "assistant", "content": content},
                    "done": done, **extra}

        async def events() -> AsyncIterator[dict[str, Any]]:
            task = asyncio.create_task(run())
            started = time.perf_counter()
            tokens = 0
            last: dict[str, Any] | None = None
            try:
                while (event := await queue.get()) is not None:
                    kind = event.get("type")
                    if kind == "token":
                        tokens += 1
                        yield chunk(event["text"])
                    elif kind == "reply_reset":
                        # Texte de Gemini suivi d'un appel d'outil : déjà envoyé, séparé de la suite par un paragraphe.
                        yield chunk("\n\n")
                    elif kind == "fallback":
                        yield chunk(f"\n\n> ↯ {event.get('from')} indisponible, bascule sur {event.get('to')}\n\n")
                    elif kind == "tool" and event.get("state") in {"running", "denied"}:
                        label = TOOL_LABELS.get(event.get("name", ""), event.get("name", ""))
                        mark = "refusé" if event["state"] == "denied" else "en cours"
                        yield chunk(f"\n\n> ⚙ {label} · {mark}\n\n")
                    elif kind == "error":
                        yield chunk(f"\n\nErreur : {event.get('text')}")
                    elif kind == "user_added":
                        yield chunk("\n\n")   # message ajouté depuis le Studio : une seconde réponse suit
                    elif kind == "done":
                        last = event   # la fin se dit une seule fois, après la dernière réponse du tour
                if last is not None:
                    elapsed_ns = int((time.perf_counter() - started) * 1e9)
                    tps = last.get("tokens_per_s")
                    eval_duration = int(tokens / tps * 1e9) if tps else elapsed_ns
                    yield chunk("", done=True, done_reason="stop", total_duration=elapsed_ns,
                                eval_count=tokens, eval_duration=eval_duration,
                                nova_engine=last.get("engine"), nova_model=last.get("model"))
                remember_shown(cid, agent.memory, messages, "".join(shown), caller)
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
