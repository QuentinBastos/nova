"""Registre d'outils partagé : une seule définition sert l'agent (en processus) et les serveurs MCP.

Chaque outil déclare un niveau de risque (`read`, `write_local`, `secret`, `external_critical`) et une
règle de confirmation optionnelle. La politique choisie par l'utilisateur (`ask`, `auto`, `unrestricted`)
décide en temps réel s'il faut demander validation dans l'interface.
"""

from __future__ import annotations

import inspect
import json
import typing
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ValidationError, create_model

RiskLevel = Literal["read", "write_local", "secret", "external_critical"]
ConfirmRule = bool | Callable[[dict[str, Any], dict[str, Any]], str | None]


@dataclass
class ToolSpec:
    name: str
    description: str
    func: Callable[..., Any]
    args_model: type[BaseModel]
    confirm: ConfirmRule
    group: str
    risk: RiskLevel = "read"

    def confirmation_reason(self, args: dict[str, Any], ctx: dict[str, Any]) -> str | None:
        perm_mode = str(ctx.get("permission_mode", "auto"))
        confirm_critical = bool(ctx.get("confirm_critical_external", True))
        session_allowed = ctx.get("session_allowed_tools") or set()

        custom_reason: str | None = None
        if callable(self.confirm):
            custom_reason = self.confirm(args, ctx)
        elif self.confirm:
            custom_reason = f"Action sensible : {self.name}"

        # L'utilisateur a autorisé cet outil pour toute la session (sauf actions externes critiques).
        # « Toujours » donné pour un « brew install » ne couvre pas un « sudo » ou un « rm -rf » ensuite.
        destructive = self.name == "run_shell" and bool(custom_reason) and _is_destructive_shell(custom_reason)
        if self.name in session_allowed and self.risk != "external_critical" and not destructive:
            return None

        if perm_mode == "unrestricted":
            if not confirm_critical:
                return None
            if self.risk == "external_critical":
                return custom_reason or f"Action externe/critique : {self.name}"
            if self.name == "run_shell" and custom_reason and _is_destructive_shell(custom_reason):
                return custom_reason
            return None

        if perm_mode == "ask":
            if self.risk == "read" and not custom_reason:
                return None
            return custom_reason or f"Confirmer l'action : {self.name}"

        # Mode "auto" par défaut : lecture & écriture locale non destructive sans demander ;
        # secrets, suppressions/écrasements destructifs et actions externes demandent confirmation.
        if custom_reason:
            return custom_reason
        if self.risk in {"secret", "external_critical"}:
            return f"Confirmer l'action ({self.risk}) : {self.name}"
        return None

    def openai_schema(self) -> dict[str, Any]:
        schema = self.args_model.model_json_schema()
        schema.pop("title", None)
        for prop in schema.get("properties", {}).values():
            prop.pop("title", None)
        return {"type": "function", "function": {"name": self.name, "description": self.description, "parameters": schema}}


def _is_destructive_shell(reason: str) -> bool:
    low = reason.lower()
    return any(k in low for k in ("privilège", "rm", "suppression", "dangereuse", "redirection"))


REGISTRY: dict[str, ToolSpec] = {}


def tool(
    *,
    group: str,
    confirm: ConfirmRule = False,
    risk: RiskLevel = "read",
    name: str | None = None,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
        hints = typing.get_type_hints(fn, include_extras=True)
        fields: dict[str, Any] = {}
        for pname, param in inspect.signature(fn).parameters.items():
            annotation = hints.get(pname, str)
            default = ... if param.default is inspect.Parameter.empty else param.default
            fields[pname] = (annotation, default)
        tool_name = name or fn.__name__
        model = create_model(f"{tool_name}_args", **fields)  # type: ignore[call-overload]
        REGISTRY[tool_name] = ToolSpec(tool_name, inspect.getdoc(fn) or tool_name, fn, model, confirm, group, risk)
        return fn

    return deco


def openai_tools(groups: set[str] | None = None, exclude: set[str] | None = None) -> list[dict[str, Any]]:
    return [s.openai_schema() for s in REGISTRY.values()
            if (groups is None or s.group in groups) and s.name not in (exclude or set())]


def parse_args(spec: ToolSpec, raw: Any) -> dict[str, Any]:
    if isinstance(raw, str):
        raw = json.loads(raw or "{}")
    return spec.args_model.model_validate(raw or {}).model_dump()


async def call(name: str, args: dict[str, Any]) -> str:
    spec = REGISTRY.get(name)
    if spec is None:
        return json.dumps({"error": f"Outil inconnu : {name}"}, ensure_ascii=False)
    try:
        result = spec.func(**args)
        if inspect.isawaitable(result):
            result = await result
    except ValidationError as exc:
        result = {"error": f"Arguments invalides : {exc.errors()[:3]}"}
    except Exception as exc:  # noqa: BLE001 - l'erreur est rendue au modèle, pas levée
        result = {"error": f"{type(exc).__name__} : {exc}"}
    if isinstance(result, str):
        return result
    return json.dumps(result, ensure_ascii=False, default=str)


def build_fastmcp(server_name: str, groups: set[str], names: set[str] | None = None) -> Any:
    """Expose les outils d'un groupe en serveur MCP (stdio) pour Claude Desktop, Claude Code, etc."""
    try:  # mcp 2.x a renommé FastMCP en MCPServer
        from mcp.server.mcpserver import MCPServer as FastMCP
    except ImportError:
        from mcp.server.fastmcp import FastMCP

    mcp = FastMCP(server_name)
    for spec in REGISTRY.values():
        if spec.group not in groups or (names is not None and spec.name not in names):
            continue
        description = spec.description
        if spec.confirm or spec.risk in {"secret", "external_critical"}:
            description = "[ACTION SENSIBLE : confirmer avec l'utilisateur] " + description
        try:
            from mcp.types import ToolAnnotations

            annotations = ToolAnnotations(destructiveHint=spec.risk == "external_critical", readOnlyHint=spec.risk == "read")
            mcp.add_tool(spec.func, name=spec.name, description=description, annotations=annotations)
        except TypeError:
            mcp.add_tool(spec.func, name=spec.name, description=description)
    return mcp
