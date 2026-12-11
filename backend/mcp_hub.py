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


def _subst(value: str) -> str:
    value = value.replace("{python}", sys.executable).replace("{repo}", str(ROOT))
    return str(expand(value)) if value.startswith("~") else os.path.expandvars(value)


def load_servers() -> dict[str, ServerDef]:
    if not CONFIG_FILE.is_file():
        return {}
    raw = yaml.safe_load(CONFIG_FILE.read_text(encoding="utf-8")) or {}
    out: dict[str, ServerDef] = {}
    for name, cfg in (raw.get("servers") or {}).items():
        if not cfg or cfg.get("enabled") is False:
            continue
        if cfg.get("requires") and not expand(str(cfg["requires"])).exists():
            log.info("MCP %s ignoré : %s absent", name, cfg["requires"])
            continue
        if cfg.get("requires_cmd"):
            from .oskit import tool_path

            if not shutil.which(str(cfg["requires_cmd"]), path=tool_path()):
                log.info("MCP %s ignoré : commande %s absente", name, cfg["requires_cmd"])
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
        )
    return out


# ====================================================================== configs Claude / Gemini
def _permission_bridge() -> dict[str, Any]:
    return {"command": sys.executable, "args": ["-m", "mcp_servers.permission_bridge"],
            "env": {"PYTHONPATH": str(ROOT), "NOVA_API": f"http://127.0.0.1:{settings.server.port}"}}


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
        self._queue: asyncio.Queue[tuple[str, dict[str, Any], asyncio.Future[str]]] = asyncio.Queue()
        self._ready: asyncio.Future[None] | None = None
        self._task: asyncio.Task[None] | None = None

    async def _elicit(self, _context: Any, params: Any) -> Any:
        from mcp import types

        schema = getattr(params, "requested_schema", None) or getattr(params, "requestedSchema", None) or {}
        if hasattr(schema, "model_dump"):
            schema = schema.model_dump(by_alias=True, exclude_none=True)
        values = await self.ask_input(self.sdef.name, getattr(params, "message", "") or "", schema)
        if values is None:
            return types.ElicitResult(action="decline")
        return types.ElicitResult(action="accept", content=values)

    async def _run(self) -> None:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        assert self._ready is not None
        current: asyncio.Future[str] | None = None
        from .oskit import tool_path

        env = {**os.environ, "PATH": tool_path(), **self.sdef.env}
        params = StdioServerParameters(command=self.sdef.command, args=self.sdef.args, env=env)
        try:
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write, elicitation_callback=self._elicit) as session:
                    await session.initialize()
                    self.tools = list((await session.list_tools()).tools)
                    self._ready.set_result(None)
                    while True:
                        name, args, fut = await self._queue.get()
                        current = fut
                        try:
                            res = await session.call_tool(name, args, read_timeout_seconds=settings.security.confirm_timeout_s + 60)
                            fut.set_result(_render(res))
                        except Exception as exc:  # noqa: BLE001 - rendu au modèle
                            if not fut.done():
                                fut.set_result(json.dumps({"error": f"{type(exc).__name__} : {exc}"}, ensure_ascii=False))
        except Exception as exc:  # noqa: BLE001
            log.warning("Serveur MCP %s arrêté : %s", self.sdef.name, exc)
            if not self._ready.done():
                self._ready.set_exception(exc)
        finally:
            self._task = None
            # Serveur mort en plein appel : l'appel en cours et ceux en file reçoivent une erreur au
            # lieu d'attendre pour toujours (le tour restait figé, la conversation en 409).
            gone = json.dumps({"error": f"Serveur {self.sdef.name} arrêté pendant l'appel"}, ensure_ascii=False)
            if current is not None and not current.done():
                current.set_result(gone)
            while not self._queue.empty():
                *_, fut = self._queue.get_nowait()
                if not fut.done():
                    fut.set_result(gone)

    async def start(self, timeout: float = 90) -> None:
        if self._task is not None and self._ready is not None and self._ready.done() and not self._ready.exception():
            return
        self._ready = asyncio.get_running_loop().create_future()
        self._task = asyncio.create_task(self._run(), name=f"mcp:{self.sdef.name}")
        await asyncio.wait_for(asyncio.shield(self._ready), timeout)

    async def call(self, tool: str, args: dict[str, Any]) -> str:
        if self._task is None:
            await self.start()
        fut: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        await self._queue.put((tool, args, fut))
        # Filet : même si le serveur se tait sans mourir, l'appel finit par rendre une erreur.
        limit = settings.security.confirm_timeout_s + 180
        try:
            return await asyncio.wait_for(asyncio.shield(fut), limit)
        except TimeoutError:
            return json.dumps({"error": f"{self.sdef.name} n'a pas répondu en {limit} s"}, ensure_ascii=False)

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()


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


class McpHub:
    def __init__(self) -> None:
        self.specs: dict[str, McpToolSpec] = {}
        self._workers: dict[str, _Worker] = {}
        self.ask_input: InputAsker = self._no_input

    @staticmethod
    async def _no_input(_server: str, _message: str, _schema: dict[str, Any]) -> dict[str, Any] | None:
        return None

    async def _ask(self, server: str, message: str, schema: dict[str, Any]) -> dict[str, Any] | None:
        return await self.ask_input(server, message, schema)

    async def start(self) -> None:
        """Démarre les serveurs `local` et enregistre leurs outils. Un serveur en panne n'empêche rien."""
        for sdef in load_servers().values():
            if "local" not in sdef.targets:
                continue
            worker = _Worker(sdef, self._ask)
            self._workers[sdef.name] = worker
            try:
                await worker.start()
            except Exception as exc:  # noqa: BLE001
                log.warning("MCP %s indisponible : %s", sdef.name, exc)
                continue
            prefix = re.sub(r"\W", "_", sdef.name)
            for t in worker.tools:
                if sdef.expose is not None and t.name not in sdef.expose:
                    continue
                schema = dict(getattr(t, "input_schema", None) or getattr(t, "inputSchema", None) or {"type": "object", "properties": {}})
                schema.pop("$schema", None)
                schema = _strip_descriptions(schema)
                full = f"{prefix}_{t.name}"

                async def _call(_w: _Worker = worker, _t: str = t.name, **kwargs: Any) -> str:
                    return await _w.call(_t, kwargs)

                self.specs[full] = McpToolSpec(
                    name=full, description=f"[{sdef.name}] {_short(t.description or t.name)}", func=_call,
                    args_model=_PASSTHROUGH, confirm=False, group=f"mcp:{sdef.name}",
                    risk=_risk_for(sdef, t.name), raw_schema=schema,
                )
            log.info("MCP %s : %d outil(s) pour le modèle local", sdef.name,
                     sum(1 for s in self.specs.values() if s.group == f"mcp:{sdef.name}"))

    async def stop(self) -> None:
        for w in self._workers.values():
            await w.stop()

    def openai_tools(self) -> list[dict[str, Any]]:
        return [s.openai_schema() for s in self.specs.values()]


mcp_hub = McpHub()
