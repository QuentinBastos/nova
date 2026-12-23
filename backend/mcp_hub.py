"""Serveurs MCP partagés (mcp.yaml) : client pour le modèle local, fichiers de config pour Claude et Gemini.

Une seule déclaration sert trois consommateurs :
- le modèle local de Nova, qui parle aux serveurs `local` par ce module (client MCP stdio) ;
- Claude Code, qui reçoit `~/.nova/mcp/claude.json` par `--mcp-config` ;
- Gemini CLI, qui reçoit `~/.nova/mcp/gemini-system.json` par GEMINI_CLI_SYSTEM_SETTINGS_PATH.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import ConfigDict, create_model

from mcp_servers.registry import RiskLevel, ToolSpec

from .config import ROOT, expand, settings

log = logging.getLogger("nova.mcp")

CONFIG_FILE = Path(os.environ.get("NOVA_MCP_CONFIG", ROOT / "mcp.yaml"))
OUT_DIR = settings.data_path / "mcp"
CLAUDE_CONFIG = OUT_DIR / "claude.json"
GEMINI_SETTINGS = OUT_DIR / "gemini-system.json"
PERMISSION_SERVER = "nova-permission"
PERMISSION_TOOL = f"mcp__{PERMISSION_SERVER}__approve"

_CRITICAL = re.compile(r"(send|delete|remove|trash|post|publish|reply|forward|share|purchase|pay|revoke|invite|approve|deny|quit|kill)", re.I)
_READ = re.compile(r"^(status|list|get|search|read|find|query|snapshot|lock|sync)", re.I)

# Une demande de saisie (mot de passe maître Bitwarden…) : message, champs -> valeurs ou None si refus.
InputAsker = Callable[[str, str, dict[str, Any]], Awaitable[dict[str, Any] | None]]


@dataclass
class ServerDef:
    name: str
    command: str
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    targets: list[str] = field(default_factory=list)
    expose: list[str] | None = None
    risk: dict[str, RiskLevel] = field(default_factory=dict)
    trust: bool = False
    requires: str = ""
    requires_cmd: str = ""   # commande externe appelée par le serveur (ex. « bw ») : sert au traitement du verrouillage


def _subst(value: str) -> str:
    value = value.replace("{python}", sys.executable).replace("{repo}", str(ROOT))
    return str(expand(value)) if value.startswith("~") else os.path.expandvars(value)


def local_file() -> Path:
    """Serveurs propres à cette machine (mcp.local.yaml, à côté de mcp.yaml, jamais versionné) : ajoutés à ceux de
    mcp.yaml, ou à leur place quand ils portent le même nom. Comme config.local.yaml : mcp.yaml reste tel que le dépôt
    le donne, et une mise à jour de Nova n'est pas bloquée par une modification locale."""
    return CONFIG_FILE.with_name(f"{CONFIG_FILE.stem}.local{CONFIG_FILE.suffix}")


def _declared() -> dict[Any, Any]:
    """Serveurs de mcp.yaml, puis ceux de mcp.local.yaml par-dessus (le serveur entier est remplacé)."""
    merged: dict[Any, Any] = {}
    for path in (CONFIG_FILE, local_file()):
        if not path.is_file():
            continue
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if not isinstance(raw, dict) or not isinstance(raw.get("servers") or {}, dict):
            raise ValueError(f"{path.name} : « servers » doit lister les serveurs par leur nom (nom: {{command: …}})")
        merged.update(raw.get("servers") or {})
    return merged


def load_servers(ignored: dict[str, tuple[list[str], str]] | None = None) -> dict[str, ServerDef]:
    """Serveurs utilisables de mcp.yaml (et mcp.local.yaml). `ignored` reçoit les autres : cibles et raison (montrées
    dans le Studio)."""
    out: dict[str, ServerDef] = {}
    for name, cfg in _declared().items():
        if isinstance(name, bool):
            # YAML 1.1 lit « off », « on », « yes », « no » comme des booléens : le nom d'origine est perdu.
            raise ValueError(f"mcp.yaml : un serveur s'appelle {'on/yes' if name else 'off/no'}, mettez son nom "
                             "entre guillemets (\"off\": …)")
        name = str(name)

        def skip(reason: str, cfg: Any = cfg, name: str = name) -> None:
            if ignored is not None:
                targets = list(cfg.get("targets") or []) if isinstance(cfg, dict) else []
                ignored[name] = (targets, reason)

        if not isinstance(cfg, dict) or not cfg.get("command"):
            skip("déclaration incomplète (command manquant)")
            continue
        for key, kind, label in (("args", list, "une liste"), ("targets", list, "une liste"),
                                 ("env", dict, "des paires nom: valeur"), ("risk", dict, "des paires outil: risque")):
            if cfg.get(key) is not None and not isinstance(cfg[key], kind):
                raise ValueError(f"mcp.yaml : « {key} » du serveur {name} doit être {label}")
        if cfg.get("enabled") is False:
            skip("coupé dans mcp.yaml (enabled: false)")
            continue
        if cfg.get("requires") and not expand(str(cfg["requires"])).exists():
            log.info("MCP %s ignoré : %s absent", name, cfg["requires"])
            skip(f"{cfg['requires']} absent")
            continue
        if cfg.get("requires_cmd"):
            from .oskit import tool_path

            if not shutil.which(str(cfg["requires_cmd"]), path=tool_path()):
                log.info("MCP %s ignoré : commande %s absente", name, cfg["requires_cmd"])
                skip(f"commande {cfg['requires_cmd']} absente")
                continue
        out[name] = ServerDef(
            name=name,
            command=_subst(str(cfg["command"])),
            args=[_subst(str(a)) for a in cfg.get("args") or []],
            env={k: _subst(str(v)) for k, v in (cfg.get("env") or {}).items()},
            targets=list(cfg.get("targets") or []),
            expose=cfg.get("expose"),
            risk=dict(cfg.get("risk") or {}),
            trust=bool(cfg.get("trust", False)),
            requires_cmd=str(cfg.get("requires_cmd") or ""),
        )
    return out


# ====================================================================== configs Claude / Gemini
def _permission_bridge() -> dict[str, Any]:
    return {"command": sys.executable, "args": ["-m", "mcp_servers.permission_bridge"],
            # Jeton là où le backend l'écrit (data_dir réglable) : sans lui, toute demande de Claude Code est refusée.
            "env": {"PYTHONPATH": str(ROOT), "NOVA_API": f"http://127.0.0.1:{settings.server.port}",
                    "NOVA_APP_TOKEN_FILE": str(settings.data_path / "app_token")}}


def write_client_configs() -> None:
    """Écrit les configs MCP de Claude et Gemini à partir de mcp.yaml (appelé au démarrage du backend)."""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    servers = load_servers()

    claude: dict[str, Any] = {PERMISSION_SERVER: _permission_bridge()}
    for s in servers.values():
        if "claude" in s.targets:
            # NOVA_ACTOR : les outils nova-work savent que l'écriture vient d'un Claude lancé par Nova.
            claude[s.name] = {"command": s.command, "args": s.args, "env": {**s.env, "NOVA_ACTOR": "claude-nova"}}
    CLAUDE_CONFIG.write_text(json.dumps({"mcpServers": claude}, indent=2), encoding="utf-8")

    gemini: dict[str, Any] = {}
    for s in servers.values():
        if "gemini" in s.targets:
            gemini[s.name] = {"command": s.command, "args": s.args, "trust": s.trust,
                              "env": {**s.env, "NOVA_ACTOR": "gemini-nova"}}
    # Ne s'applique qu'aux Gemini lancés par Nova : sans confiance du dossier, Gemini coupe tout MCP.
    # Ces réglages « système » remplacent la clé security entière : on reprend celle de l'utilisateur
    # (mode de connexion OAuth compris), sinon Gemini redemande à se connecter.
    user_security: dict[str, Any] = {}
    try:
        user_security = json.loads((Path.home() / ".gemini" / "settings.json").read_text(encoding="utf-8")).get("security") or {}
    except (OSError, ValueError):
        pass
    GEMINI_SETTINGS.write_text(json.dumps({
        "mcpServers": gemini,
        "security": {**user_security, "folderTrust": {"enabled": False}},
    }, indent=2), encoding="utf-8")


def claude_mcp_args() -> list[str]:
    if not CLAUDE_CONFIG.is_file():
        write_client_configs()
    return ["--mcp-config", str(CLAUDE_CONFIG), "--strict-mcp-config", "--permission-prompt-tool", PERMISSION_TOOL]


def gemini_env() -> dict[str, str]:
    if not GEMINI_SETTINGS.is_file():
        write_client_configs()
    return {"GEMINI_CLI_SYSTEM_SETTINGS_PATH": str(GEMINI_SETTINGS)}


# ====================================================================== client pour le modèle local
def _risk_for(server: ServerDef, tool: str) -> RiskLevel:
    if tool in server.risk:
        return server.risk[tool]
    if _CRITICAL.search(tool):
        return "external_critical"
    if _READ.search(tool):
        return "read"
    return "write_local"


@dataclass
class McpToolSpec(ToolSpec):
    raw_schema: dict[str, Any] = field(default_factory=dict)

    def openai_schema(self) -> dict[str, Any]:
        return {"type": "function", "function": {"name": self.name, "description": self.description,
                                                 "parameters": self.raw_schema}}


_PASSTHROUGH = create_model("mcp_args", __config__=ConfigDict(extra="allow"))


def _render(result: Any) -> str:
    parts: list[str] = []
    for block in getattr(result, "content", None) or []:
        text = getattr(block, "text", None)
        parts.append(text if text is not None else f"[{getattr(block, 'type', 'contenu')}]")
    body = "\n".join(parts).strip()
    if getattr(result, "is_error", False) or getattr(result, "isError", False):
        return json.dumps({"error": body or "Erreur du serveur MCP"}, ensure_ascii=False)
    return body or json.dumps({"ok": True})


class _Worker:
    """Un serveur MCP stdio vivant : ouvert et fermé dans la même tâche (exigence anyio)."""

    def __init__(self, sdef: ServerDef, ask_input: InputAsker):
        self.sdef = sdef
        self.ask_input = ask_input
        self.tools: list[Any] = []
        self._queue: asyncio.Queue[tuple[str, dict[str, Any], str | None, asyncio.Future[str]]] = asyncio.Queue()
        # Conversation de l'appel en cours : une saisie demandée par le serveur (mot de passe) lui est rattachée,
        # et « Arrêter » ou la suppression de la conversation la refusent.
        self._conversation: str | None = None
        self._awaiting_input = 0  # saisies en cours (mot de passe maître…) : ce silence-là ne doit pas couper l'appel
        self._beat = 0.0          # dernier signe de vie de l'appel en cours (progression) : garde-fou de silence
        self._ready: asyncio.Future[None] | None = None
        self._task: asyncio.Task[None] | None = None
        self.error = ""          # dernière cause d'arrêt, vide quand il tourne
        self.restarts = 0
        self.closed = False      # arrêté pour de bon (coupé, relancé, mcp.yaml relu) : ne redémarre plus
        self._used = 0.0         # dernier échange avec le serveur (time.monotonic)

    async def _elicit(self, _context: Any, params: Any) -> Any:
        from mcp import types

        schema = getattr(params, "requested_schema", None) or getattr(params, "requestedSchema", None) or {}
        if hasattr(schema, "model_dump"):
            schema = schema.model_dump(by_alias=True, exclude_none=True)
        from .events import current_conversation

        # Le rappel tourne dans la tâche de lecture de la session, pas dans celle du tour de chat.
        token = current_conversation.set(self._conversation)
        self._awaiting_input += 1   # l'appel attend ta saisie : le garde-fou de silence ne doit pas le couper
        try:
            values = await self.ask_input(self.sdef.name, getattr(params, "message", "") or "", schema)
        finally:
            self._awaiting_input -= 1
            current_conversation.reset(token)
        if values is None:
            return types.ElicitResult(action="decline")
        return types.ElicitResult(action="accept", content=values)

    async def _run(self) -> None:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        assert self._ready is not None
        current: asyncio.Future[str] | None = None
        # File et tâche de ce lancement : un serveur relancé pendant que l'ancien se ferme a les siennes.
        queue, ready = self._queue, self._ready
        me = asyncio.current_task()
        crashed = False
        from .oskit import tool_path

        env = {**os.environ, "PATH": tool_path(), **self.sdef.env}
        params = StdioServerParameters(command=self.sdef.command, args=self.sdef.args, env=env)
        try:
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write, elicitation_callback=self._elicit) as session:
                    await session.initialize()
                    self.tools = list((await session.list_tools()).tools)
                    self.error = ""
                    self._used = time.monotonic()
                    ready.set_result(None)
                    while True:
                        name, args, conversation, fut = await queue.get()
                        current = fut
                        self._conversation = conversation
                        # Après un moment sans rien demander, le serveur a pu mourir entre deux appels (tué,
                        # mémoire) : un ping le vérifie avant d'envoyer. Mort, l'appel n'est pas parti : il
                        # est rejoué sur le serveur relancé au lieu d'échouer.
                        if time.monotonic() - self._used > _IDLE_CHECK_S:
                            try:
                                await asyncio.wait_for(session.send_ping(), 5)
                            except Exception as exc:  # noqa: BLE001
                                fut.set_result(_RETRY)
                                current = None
                                if self._task is me:
                                    self._task = None
                                    self._queue = asyncio.Queue()
                                crashed = True
                                raise ConnectionError("serveur arrêté entre deux appels") from exc
                        # Coffre Bitwarden verrouillé : « list » et « get » resteraient bloqués sans jamais rendre
                        # d'erreur (la CLI attend le mot de passe maître). L'outil « status » du serveur, lui, répond
                        # vite et connaît la session : on lui demande d'abord, et le modèle comprend tout de suite.
                        if self.sdef.requires_cmd == "bw" and name in {"list", "get"}:
                            try:
                                st = await session.call_tool("status", {}, read_timeout_seconds=10)
                                locked = '"unlocked"' not in _render(st).lower()
                            except Exception:  # noqa: BLE001 - au moindre doute, l'appel normal (protégé) se fait
                                locked = False
                            if locked:
                                fut.set_result(json.dumps({"error": BW_LOCKED}, ensure_ascii=False))
                                self._used = time.monotonic()
                                current = None
                                continue

                        self._beat = time.monotonic()

                        async def _bump(*_a: Any) -> None:
                            self._beat = time.monotonic()   # le serveur donne des nouvelles (progression) : pas figé

                        call = asyncio.create_task(
                            session.call_tool(name, args, read_timeout_seconds=INPUT_TIMEOUT_S + 60,
                                              progress_callback=_bump))
                        # Un appel abandonné (serveur figé) ne sera plus lu : sa fin, quand la fermeture du serveur la
                        # provoque, ne doit pas laisser d'« exception never retrieved ».
                        call.add_done_callback(lambda t: t.cancelled() or t.exception())
                        try:
                            while True:
                                done, _ = await asyncio.wait({call}, timeout=min(5.0, TOOL_SILENCE_S))
                                if call in done:
                                    fut.set_result(_render(call.result()))
                                    break
                                if self._awaiting_input > 0:
                                    self._beat = time.monotonic()   # attend ta saisie (mot de passe) : ne compte pas
                                elif time.monotonic() - self._beat >= TOOL_SILENCE_S:
                                    # Muet trop longtemps (outil figé, comme « bw » sur un coffre verrouillé) : on
                                    # relance le serveur, ce qui tue aussi ses sous-processus bloqués (groupe), au lieu
                                    # de laisser le tour gelé des minutes. On n'attend pas la fin de l'appel annulé :
                                    # le serveur figé n'acquitterait jamais l'annulation ; sa fermeture, juste après,
                                    # l'achève.
                                    call.cancel()
                                    fut.set_result(json.dumps(
                                        {"error": f"{name} : pas de réponse en {int(TOOL_SILENCE_S)} s, serveur relancé "
                                                  "(outil probablement bloqué). Ne réessaie pas en boucle."},
                                        ensure_ascii=False))
                                    if self._task is me:
                                        self._task = None
                                        self._queue = asyncio.Queue()
                                    crashed = True
                                    raise ConnectionError(f"{name} figé, serveur relancé")
                        except Exception as exc:  # noqa: BLE001 - rendu au modèle
                            if not fut.done():
                                fut.set_result(json.dumps({"error": _reason(exc)}, ensure_ascii=False))
                            if crashed or _dead(exc):
                                # Processus mort ou relancé : on sort, le prochain appel le relance (sinon chaque
                                # appel suivant échouait jusqu'au redémarrage de Nova). Les appels qui arrivent
                                # pendant la fermeture vont déjà au serveur suivant.
                                if self._task is me:
                                    self._task = None
                                    self._queue = asyncio.Queue()
                                crashed = True
                                raise
                        finally:
                            self._used = time.monotonic()
                        current = None
        except Exception as exc:  # noqa: BLE001
            if crashed:
                # Planté en plein travail : relancé au prochain appel, ce n'est pas une panne à montrer.
                log.warning("Serveur MCP %s arrêté, relancé au prochain appel : %s", self.sdef.name, _reason(exc))
            elif self._task is me or self._task is None:
                self.error = _reason(exc)
                log.warning("Serveur MCP %s arrêté : %s", self.sdef.name, self.error)
            if not ready.done():
                ready.set_exception(exc)
        finally:
            if self._task is me:
                self._task = None
            # Arrêté pendant son démarrage (coupé, relancé) : celui qui l'attend le sait tout de suite.
            if not ready.done():
                ready.set_exception(ConnectionError("arrêté pendant son démarrage"))
                ready.exception()   # lue : pas d'avertissement « exception never retrieved »
            # Serveur mort en plein appel : l'appel en cours et ceux en file reçoivent une erreur au
            # lieu d'attendre pour toujours (le tour restait figé, la conversation en 409).
            gone = json.dumps({"error": f"Serveur {self.sdef.name} arrêté pendant l'appel"}, ensure_ascii=False)
            if current is not None and not current.done():
                current.set_result(gone)
            # Ceux encore en file ne sont jamais partis : rejoués sur le serveur relancé (ou refusés s'il est coupé).
            while not queue.empty():
                *_, fut = queue.get_nowait()
                if not fut.done():
                    fut.set_result(_RETRY)

    async def start(self, timeout: float | None = None) -> None:
        timeout = START_TIMEOUT_S if timeout is None else timeout
        if self._task is not None and self._ready is not None and self._ready.done() and not self._ready.exception():
            return
        if self.closed:
            raise ConnectionError("connecteur arrêté")
        self._ready = asyncio.get_running_loop().create_future()
        task = self._task = asyncio.create_task(self._run(), name=f"mcp:{self.sdef.name}")
        try:
            await asyncio.wait_for(asyncio.shield(self._ready), timeout)
        except TimeoutError:
            # Trop lent (premier téléchargement par npx…) : arrêté, sinon il finirait par tourner sans que ses
            # outils soient jamais donnés au modèle. « Relancer » le réessaie.
            self.error = f"pas prêt en {int(timeout)} s"
            task.cancel()
            raise

    @property
    def alive(self) -> bool:
        return (self._task is not None and self._ready is not None and self._ready.done()
                and not self._ready.cancelled() and self._ready.exception() is None)

    async def call(self, tool: str, args: dict[str, Any]) -> str:
        for _attempt in range(2):
            if self.closed:
                # Coupé ou relancé depuis que le modèle a choisi l'outil (pendant une validation) : jamais
                # relancé en douce par un appel en retard.
                return json.dumps({"error": f"{self.sdef.name} est coupé ou vient d'être relancé : réessaie"},
                                  ensure_ascii=False)
            if self._task is None:
                self.restarts += 1
                try:
                    await self.start()
                except Exception as exc:  # noqa: BLE001 - rendu au modèle
                    return json.dumps({"error": f"{self.sdef.name} ne redémarre pas : {_reason(exc)}"},
                                      ensure_ascii=False)
            fut: asyncio.Future[str] = asyncio.get_running_loop().create_future()
            from .events import current_conversation

            await self._queue.put((tool, args, current_conversation.get(), fut))
            # Filet : même si le serveur se tait sans mourir, l'appel finit par rendre une erreur.
            limit = INPUT_TIMEOUT_S + 180
            try:
                result = await asyncio.wait_for(asyncio.shield(fut), limit)
            except TimeoutError:
                return json.dumps({"error": f"{self.sdef.name} n'a pas répondu en {limit} s"}, ensure_ascii=False)
            if result != _RETRY:
                return result
        return json.dumps({"error": f"{self.sdef.name} ne répond plus"}, ensure_ascii=False)

    async def stop(self) -> None:
        self.closed = True
        task = self._task
        if task:
            task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(task), 5)
            except (asyncio.CancelledError, TimeoutError, Exception):  # noqa: BLE001 - arrêt au mieux
                pass


_RETRY = "\x00rejouer"     # l'appel n'est pas parti (serveur mort entre deux appels) : rejoué sur le suivant
_IDLE_CHECK_S = 30
# Saisie demandée par un serveur (mot de passe) : 10 min. L'appel en cours attend un peu plus, sans suivre les 12 h
# d'une demande d'accord : un serveur muet figerait le tour.
INPUT_TIMEOUT_S = 600
START_TIMEOUT_S = 90.0
# Un outil muet aussi longtemps (sans progression ni saisie en cours) est tenu pour figé : le serveur est relancé
# (ce qui tue ses sous-processus bloqués), au lieu de geler le tour pendant des minutes.
TOOL_SILENCE_S = 90.0
# Rendu au modèle quand « list »/« get » tombe sur un coffre Bitwarden verrouillé : pour qu'il comprenne, et arrête.
BW_LOCKED = ("Coffre Bitwarden verrouillé (ou session fermée) : impossible de lire les identifiants. Dis à "
             "l'utilisateur de le déverrouiller dans l'app Bitwarden, ou continue sans ces identifiants. "
             "Ne réessaie pas en boucle.")


def _reason(exc: BaseException) -> str:
    """Cause lisible d'un échec : le vrai message au fond des groupes d'exceptions d'anyio."""
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    if isinstance(exc, TimeoutError):
        return "pas de réponse au démarrage"
    if isinstance(exc, FileNotFoundError):
        return f"programme introuvable : {exc.filename or exc}"
    text = str(exc).strip()
    return f"{type(exc).__name__} : {text}" if text else type(exc).__name__


def _dead(exc: BaseException) -> bool:
    """Le serveur ne répond plus du tout (processus mort, tube fermé) : il faut le relancer."""
    import anyio

    if isinstance(exc, (anyio.ClosedResourceError, anyio.BrokenResourceError, anyio.EndOfStream, BrokenPipeError)):
        return True
    return "connection closed" in str(exc).lower()


def _is_vault(name: str, tools: list[str]) -> bool:
    """Coffre déverrouillable (Bitwarden…) : le serveur expose status, unlock et lock. Les Réglages montrent alors
    son état et un bouton « Déverrouiller »."""
    pref = _tool_name(name, "")
    shorts = {t[len(pref):] for t in tools if t.startswith(pref)}
    return {"status", "unlock", "lock"} <= shorts


def _tool_name(prefix: str, tool: str) -> str:
    """Nom montré au modèle : lettres, chiffres, _ et -, 64 caractères au plus (règle des API d'outils)."""
    full = re.sub(r"[^A-Za-z0-9_-]", "_", f"{prefix}_{tool}")
    if len(full) <= 64:
        return full
    import hashlib

    # Empreinte stable d'un démarrage à l'autre (hash() de Python change à chaque lancement).
    return f"{full[:55]}_{hashlib.sha1(full.encode()).hexdigest()[:8]}"


def _strip_descriptions(schema: Any, depth: int = 0) -> Any:
    """Les longues descriptions de champs coûtent des milliers de jetons au modèle local : on n'en garde que le début."""
    if isinstance(schema, dict):
        out = {}
        for k, v in schema.items():
            if k == "description" and isinstance(v, str):
                out[k] = _short(v, 120)
            else:
                out[k] = _strip_descriptions(v, depth + 1)
        return out
    if isinstance(schema, list):
        return [_strip_descriptions(v, depth + 1) for v in schema]
    return schema


def _short(text: str, limit: int = 300) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("; "))
    return (cut[: end + 1] if end > limit // 3 else cut.rstrip() + "…")


DISABLED_KEY = "mcp_local_disabled"


def _write_configs_quietly() -> None:
    """Fichiers de Claude et Gemini réécrits après un changement de mcp.yaml ; un échec ne bloque rien."""
    try:
        write_client_configs()
    except Exception as exc:  # noqa: BLE001
        log.warning("Configs MCP de Claude et Gemini non réécrites : %s", exc)


def _disabled() -> set[str]:
    """Serveurs coupés pour le modèle local depuis le Studio (mcp.yaml reste tel quel, il vient du dépôt)."""
    from .memory import get_store

    return set(get_store().kv_get(DISABLED_KEY) or [])


class McpHub:
    def __init__(self) -> None:
        self.specs: dict[str, McpToolSpec] = {}
        self._workers: dict[str, _Worker] = {}
        self._defs: dict[str, ServerDef] = {}
        self._ignored: dict[str, tuple[list[str], str]] = {}
        self._starting: set[str] = set()
        self._missing: dict[str, list[str]] = {}
        self._lock = asyncio.Lock()
        self.config_error = ""
        self.ask_input: InputAsker = self._no_input

    @staticmethod
    async def _no_input(_server: str, _message: str, _schema: dict[str, Any]) -> dict[str, Any] | None:
        return None

    async def _ask(self, server: str, message: str, schema: dict[str, Any]) -> dict[str, Any] | None:
        return await self.ask_input(server, message, schema)

    async def start(self) -> None:
        """Démarre les serveurs `local` en même temps (un serveur lent ou en panne ne retarde pas les autres).
        mcp.yaml cassé au démarrage : aucun serveur, et la raison montrée dans le Studio."""
        async with self._lock:
            try:
                await self._start_locked()
            except (yaml.YAMLError, OSError, ValueError) as exc:
                self.config_error = f"mcp.yaml illisible : {exc}"
                log.warning("%s", self.config_error)

    async def _start_locked(self) -> None:
        ignored: dict[str, tuple[list[str], str]] = {}
        self._defs = load_servers(ignored)
        self.config_error = ""
        self._ignored = ignored
        off = _disabled()
        todo = [d for d in self._defs.values() if "local" in d.targets and d.name not in off]
        await asyncio.gather(*(self._start_one(d) for d in todo))

    async def _start_one(self, sdef: ServerDef) -> None:
        await self._stop_one(sdef.name)      # jamais deux processus pour un même serveur
        worker = _Worker(sdef, self._ask)
        self._workers[sdef.name] = worker
        self._starting.add(sdef.name)
        try:
            await worker.start()
        except Exception as exc:  # noqa: BLE001
            worker.error = worker.error or _reason(exc)
            if not worker.error.startswith("pas prêt"):
                worker.error = _reason(exc)
            log.warning("MCP %s indisponible : %s", sdef.name, worker.error)
            return
        finally:
            self._starting.discard(sdef.name)
        prefix = re.sub(r"\W", "_", sdef.name)
        names = {t.name for t in worker.tools}
        self._missing[sdef.name] = [n for n in (sdef.expose or []) if n not in names]
        if self._missing[sdef.name]:
            log.warning("MCP %s : outils de expose inconnus du serveur : %s", sdef.name,
                        ", ".join(self._missing[sdef.name]))
        for t in worker.tools:
            if sdef.expose is not None and t.name not in sdef.expose:
                continue
            schema = dict(getattr(t, "input_schema", None) or getattr(t, "inputSchema", None) or {"type": "object", "properties": {}})
            schema.pop("$schema", None)
            schema = _strip_descriptions(schema)
            full = _tool_name(prefix, t.name)

            async def _call(_w: _Worker = worker, _t: str = t.name, **kwargs: Any) -> str:
                return await _w.call(_t, kwargs)

            self.specs[full] = McpToolSpec(
                name=full, description=f"[{sdef.name}] {_short(t.description or t.name)}", func=_call,
                args_model=_PASSTHROUGH, confirm=False, group=f"mcp:{sdef.name}",
                risk=_risk_for(sdef, t.name), raw_schema=schema,
            )
        log.info("MCP %s : %d outil(s) pour le modèle local", sdef.name, len(self._tools_of(sdef.name)))

    def _tools_of(self, name: str) -> list[str]:
        return [s.name for s in self.specs.values() if s.group == f"mcp:{name}"]

    async def _stop_one(self, name: str) -> None:
        for full in self._tools_of(name):
            self.specs.pop(full, None)
        self._missing.pop(name, None)
        worker = self._workers.pop(name, None)
        if worker:
            await worker.stop()

    async def restart(self, name: str) -> dict[str, Any]:
        """Relance un serveur (mcp.yaml relu pour lui) : après une panne ou une modification de sa déclaration."""
        async with self._lock:
            ignored: dict[str, tuple[list[str], str]] = {}
            defs = load_servers(ignored)
            if name not in defs and name not in ignored:
                raise KeyError(name)
            await self._stop_one(name)
            self._defs.pop(name, None)
            self._ignored.pop(name, None)
            if name in ignored:
                self._ignored[name] = ignored[name]
            else:
                self._defs[name] = defs[name]
                if "local" in defs[name].targets and name not in _disabled():
                    await self._start_one(defs[name])
        _write_configs_quietly()
        return self.status(name)

    async def set_enabled(self, name: str, enabled: bool) -> dict[str, Any]:
        """Allume ou coupe un serveur pour le modèle local, sans redémarrer Nova (choix gardé)."""
        from .memory import get_store

        ignored: dict[str, tuple[list[str], str]] = {}
        defs = load_servers(ignored)
        if name not in defs and name not in ignored:   # mcp.yaml lu d'abord : rien d'enregistré
            raise KeyError(name)                        # s'il est cassé ou sans ce serveur
        # Serveur ajouté à mcp.yaml depuis le démarrage : connu du hub avant d'en donner l'état.
        if name not in self._defs and name not in self._ignored:
            if name in defs:
                self._defs[name] = defs[name]
            else:
                self._ignored[name] = ignored[name]
        off = _disabled()
        off.discard(name) if enabled else off.add(name)
        get_store().kv_set(DISABLED_KEY, sorted(off))
        if enabled:
            return await self.restart(name)
        async with self._lock:
            await self._stop_one(name)
        return self.status(name)

    async def reload(self) -> list[dict[str, Any]]:
        """mcp.yaml relu en entier : serveurs ajoutés, modifiés ou retirés pris en compte sans redémarrer Nova."""
        load_servers({})   # mcp.yaml mal écrit : erreur ici, avant d'arrêter ce qui marche
        async with self._lock:   # arrêt et départ d'un seul tenant : une relance ne peut pas s'intercaler
            for name in list(self._workers):
                await self._stop_one(name)
            await self._start_locked()
        _write_configs_quietly()  # Claude et Gemini voient aussi les serveurs ajoutés ou retirés
        return self.listing()

    def status(self, name: str) -> dict[str, Any]:
        off = _disabled()
        if name in self._ignored:
            targets, reason = self._ignored[name]
            return {"name": name, "targets": targets, "local": "local" in targets, "state": "ignored",
                    "detail": reason, "tools": [], "enabled": name not in off}
        sdef = self._defs[name]
        worker = self._workers.get(name)
        local = "local" in sdef.targets
        tools = self._tools_of(name)
        if not local:
            state, detail = "elsewhere", ""
        elif name in off:
            state, detail = "off", ""
        elif name in self._starting:
            state, detail = "starting", ""
        elif worker and worker.alive:
            state, detail = "ready", ""
        elif worker and worker.error:
            state, detail = "error", worker.error
        elif worker and tools:
            state, detail = "idle", "arrêté, relancé au prochain appel"
        else:
            state, detail = "error", "pas démarré"
        missing = self._missing.get(name) or []
        return {"name": name, "targets": sdef.targets, "local": local, "state": state, "detail": detail,
                "tools": tools, "missing": missing, "enabled": name not in off,
                "vault": _is_vault(name, tools), "restarts": worker.restarts if worker else 0}

    async def call_tool(self, server: str, tool: str, args: dict[str, Any] | None = None) -> str:
        """Appelle un outil d'un serveur (hors modèle) : déverrouiller un coffre depuis les Réglages, p. ex."""
        spec = self.specs.get(_tool_name(server, tool))
        if spec is None:
            raise KeyError(f"{server}·{tool}")
        return await spec.func(**(args or {}))

    def listing(self) -> list[dict[str, Any]]:
        return [self.status(n) for n in sorted({*self._defs, *self._ignored})]

    async def stop(self) -> None:
        for w in self._workers.values():
            await w.stop()

    def openai_tools(self) -> list[dict[str, Any]]:
        return [s.openai_schema() for s in self.specs.values()]


mcp_hub = McpHub()
