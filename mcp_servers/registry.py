"""Registre d'outils partagé : une seule définition sert l'agent (en processus) et les serveurs MCP.

Chaque outil déclare un niveau de risque (`read`, `write_local`, `secret`, `external_critical`) et une
règle de confirmation optionnelle. La politique choisie par l'utilisateur (`ask`, `auto`, `unrestricted`)
décide en temps réel s'il faut demander validation dans l'interface.
"""

from __future__ import annotations

import asyncio
import functools
import inspect
import json
import re
import typing
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ValidationError, create_model

RiskLevel = Literal["read", "write_local", "secret", "external_critical"]
# Outils dont la raison « Écraser … » annonce une perte définitive (rien ne va à la Corbeille).
_OVERWRITE_TOOLS = {"files_move_batch", "memory_write"}
# Début de la raison d'un déplacement qui touche à un projet (files_tools.py) : un « Toujours » à part.
PROJECT_MOVE = "Déplacer des fichiers d"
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
    # Lit ou écrit des fichiers (pages de notes, base de la todo) : appelé dans un fil, pour ne jamais figer la
    # boucle du backend (une page en cours de copie tient le verrou des notes).
    blocking: bool = False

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
        # « Toujours » donné pour un « brew install » ne couvre pas un « sudo » ou un « rm -rf » ensuite, ni celui
        # donné pour un déplacement sans risque un lot qui écrase des fichiers (perdus, comme avec « mv »).
        destructive = self.destructive(args, custom_reason)
        if self.session_key(custom_reason) in session_allowed and self.risk not in ("external_critical", "secret") and not destructive:
            return None

        if perm_mode == "unrestricted":
            if not confirm_critical:
                return None
            if self.risk == "external_critical":
                return custom_reason or f"Action externe/critique : {self.name}"
            if destructive:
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

    def session_key(self, reason: str | None) -> str:
        """Ce que « Toujours » autorise jusqu'à la fin de la conversation. Donné pour ranger des téléchargements, il ne
        vaut pas pour sortir un fichier de projet."""
        return f"{self.name}:projet" if str(reason or "").startswith(PROJECT_MOVE) else self.name

    def destructive(self, args: dict[str, Any], reason: str | None) -> bool:
        """La demande perd des données (commande destructive, fichier écrasé) : jamais couverte par « Toujours »,
        ni validée d'un « oui » dit à la voix."""
        command = str(args.get("command", "")) if self.name == "run_shell" else ""
        return bool(reason) and (
            (self.name == "run_shell" and _is_destructive_shell(str(reason), command))
            or (self.name in _OVERWRITE_TOOLS and str(reason).startswith("Écraser")))

    def openai_schema(self) -> dict[str, Any]:
        schema = self.args_model.model_json_schema()
        schema.pop("title", None)
        for prop in schema.get("properties", {}).values():
            prop.pop("title", None)
        return {"type": "function", "function": {"name": self.name, "description": self.description, "parameters": schema}}


# Programmes qui perdent des données, et enveloppes ou interpréteurs dont la vraie commande n'est pas lue
# (« env rm -rf ~ », « sh -c '…' », « find . | xargs rm ») : validés même en Sans limite avec la confirmation des
# actions critiques, et jamais couverts par un « Toujours » donné pour une autre commande.
_DATA_LOSS = {"rm", "rmdir", "unlink", "shred", "srm", "dd", "truncate", "mv", "kill", "killall", "pkill", "shutdown",
              "reboot", "halt", "wipefs", "fdisk", "sudo", "su", "doas",
              # PowerShell et cmd (relecture seule, pas de Windows pour l'essai)
              "stop-process", "taskkill", "clear-disk", "remove-partition", "format", "move-item", "move", "mi"}
_OPAQUE = {"env", "command", "builtin", "exec", "eval", "source", ".", "xargs", "nice", "nohup", "time", "timeout",
           "caffeinate", "if", "then", "else", "elif", "do", "while", "until", "for", "case", "!",
           "iex", "invoke-expression", "start-process"}
# Interpréteurs : un script en fichier vaut « npm test » ; du code en ligne (-c, -e) ou lu sur l'entrée
# (« curl … | sh ») n'est pas lu par Nova.
_INLINE_CODE = {"sh": "-c", "bash": "-c", "zsh": "-c", "dash": "-c", "ksh": "-c", "fish": "-c", "python": "-c",
                "python3": "-c", "perl": "-e", "ruby": "-e", "node": "-e", "osascript": "-e", "powershell": "-c",
                "pwsh": "-c", "cmd": "/c"}
# Autres options qui lancent du code en ligne : « node -p "require('fs').rmSync(…)" », « bun --print … ».
_INLINE_MORE = {"node": ({"-p", "--print"}, "p"), "bun": ({"-e", "--eval", "-p", "--print"}, "ep")}
# Lire l'un de ces fichiers spéciaux, c'est vider la destination (« cp /dev/null ~/these.docx »).
_EMPTY_SOURCES = {"/dev/null", "/dev/zero", "/dev/random", "/dev/urandom"}
_REASON_PROG = re.compile(r"^«\s*([^\s»]+)")
_DESTRUCTIVE_WORDS = re.compile(r"privilège|\brm\b|suppression|dangereuse|redirection|mal formée")
# PowerShell : suppression par .Delete(), commande encodée, redirection, écriture ou effacement par les méthodes
# [IO.File] (« [IO.File]::WriteAllText($f, '') » vide le fichier), appel d'une commande nommée par une variable
# (« & $p », « & "$p" » : la chaîne entre guillemets doubles est développée, aussi opaque qu'iex). « & 'C:\…' »
# reste lisible : les guillemets simples ne développent rien.
_WIN_WRITE = re.compile(r"\.delete\s*\(|\s-enc(?:odedcommand)?\b|(?<![\d&*])>(?!\s*\$null)|"
                        r"\[(?:system\.)?io\.(?:file|directory)\]::(?:write|append|delete|move|replace)|"
                        r"(?:^|[\s;|{(])&\s*(?:\$|\"[^\"]*\$)", re.I)


def _prog_destructive(prog: str, args: list[str]) -> bool:
    prog = prog.lower()
    if prog in _DATA_LOSS or prog in _OPAQUE or prog.startswith(("mkfs", "newfs")) or prog[:1] in {"(", "{"}:
        return True
    low = [a.lower() for a in args]
    if prog in _INLINE_MORE:
        flags, letters = _INLINE_MORE[prog]
        if any(a in flags or (a[:1] == "-" and not a.startswith("--") and any(c in a[1:] for c in letters))
               for a in low):
            return True
    if prog in _INLINE_CODE:
        flag = _INLINE_CODE[prog]
        return not low or "-" in low or any(
            a in {flag, "--eval", "--command", "-command", "-encodedcommand", "-enc", "/k"}
            or (a[:1] == flag[0] and not a.startswith("--") and flag[1] in a[1:]) for a in low)
    if prog in {"deno", "bun"} and low[:1] == ["eval"]:
        return True
    if prog == "crontab":  # -r efface toute la table
        return any(a[:1] == "-" and not a.startswith("--") and "r" in a[1:] for a in low)
    if prog in {"chmod", "chown", "chgrp", "chflags"}:
        # Récursif ou tous les droits retirés (« chmod -R 000 ~/Documents ») : les fichiers deviennent illisibles.
        return any(a == "--recursive" or (a[:1] == "-" and not a.startswith("--") and "R" in a[1:])
                   or re.fullmatch(r"0+", a) for a in args)
    if prog == "cp":
        return any(a in _EMPTY_SOURCES for a in low)
    if prog == "tee":
        # Sans -a, tee vide ses fichiers avant d'écrire, comme « > fichier ».
        append = any(a == "--append" or (a[:1] == "-" and not a.startswith("--") and "a" in a[1:]) for a in low)
        files = [a for a in low if a[:1] != "-" and a not in {"<", "/dev/null"}]
        return not append and bool(files)
    if prog == "diskutil":
        return any(k in a for a in low for k in ("erase", "delete", "partition", "zero", "reformat", "randomdisk"))
    if prog == "rsync":
        return any(a.startswith(("--delete", "--remove-source-files")) for a in low)
    if prog in {"robocopy", "robocopy.exe"}:
        # /MIR et /PURGE effacent à la destination ce qui manque à la source ; /MOV et /MOVE effacent la source.
        return any(a in {"/mir", "/purge", "/mov", "/move"} for a in low)
    if prog in {"docker", "podman"}:
        return any(a in {"rm", "rmi", "prune"} for a in low)
    if prog == "find":
        return any(a in {"-delete", "-exec", "-execdir", "-ok", "-okdir"} for a in low)
    if prog == "reg":
        return low[:1] == ["delete"]
    if prog == "git":
        i = 0  # options globales avant la sous-commande (git -C dossier push …)
        while i < len(args) and args[i].startswith("-"):
            i += 2 if args[i] in {"-C", "-c", "--git-dir", "--work-tree"} else 1
        sub, rest = (args[i], args[i + 1:]) if i < len(args) else ("", [])
        return (
            (sub == "push" and any(a.startswith(":") for a in rest))  # git push origin :main supprime la branche
            or (sub in {"branch", "tag"} and any(a in {"-d", "--delete"} for a in rest))
            or (sub == "reflog" and rest[:1] == ["expire"])
            or (sub == "update-ref" and "-d" in rest)
            or (sub == "worktree" and rest[:1] == ["remove"])
            or (sub == "gc" and any(a.startswith("--prune") for a in rest))
            or sub == "filter-branch"
        )
    return False


NOVA_API_REASON = ("Commande qui s'adresse à Nova lui-même (appairage, validations, réglages) : "
                   "validation obligatoire, à chaque fois")


def _nova_ports() -> set[int]:
    from urllib.parse import urlsplit

    from backend.config import settings

    ports = {int(settings.server.port), 8420, 8430}
    try:
        ports.add(urlsplit(settings.server.ui_url).port or 8430)
    except ValueError:
        pass
    return ports


_LOOPBACK_HOST = r"(?:localhost|127(?:\.\d{1,3}){3}|0\.0\.0\.0|\[?::1\]?|\[?::ffff:127(?:\.\d{1,3}){3}\]?|[\w.-]*\.local|[\w.-]*\.ts\.net)"
# Jeton ou cookie d'appareil, routes d'appairage, de validation et de politique, quel que soit l'hôte.
# Une recherche dans le code de Nova (« grep -rn /api/pair backend ») n'est pas un appel : seule une adresse compte.
# Une adresse, avec ou sans « http:// » et quelle que soit l'écriture de l'hôte (127.1, 0x7f000001, nom du Mac) :
# un hôte collé devant « /api/… » ou « /backend/api/… ». « grep /api/pair backend » (un espace devant) n'en est pas.
_NOVA_API_WORDS = re.compile(r"[\w.\[\]:%@-]/(?:backend/)?api/(?:pair|confirm|permission|agent-permission"
                             r"|agent-question|setup|devices|mcp)\b|nova_device="
                             r"|\.nova/(?:[^\s'\"/]*(?:tok|\*|\?)|cloud\.env|backups|firebase)"
                             # Fichier secret désigné par un chemin, où qu'il soit (copie de la sauvegarde, « ~/.n*/ ») ;
                             # « rg app_token backend » cherche le mot dans le code, sans chemin devant.
                             r"|/(?:app_token|power_token|device_token|cloud\.env|vapid_private|service-account\.json)",
                             re.I)


def nova_api_call(command: str) -> bool:
    """La commande vise l'API de Nova (backend ou Studio de cette machine) ou ses jetons : un appareil s'y
    fabrique un jeton (/api/pair/local du Studio) puis valide ses propres actions ou change la politique. Jamais
    couverte par « Toujours », validée même en Sans limite (avec la confirmation des actions critiques)."""
    if _NOVA_API_WORDS.search(command):
        return True
    ports = "|".join(str(p) for p in sorted(_nova_ports()))
    if re.search(rf"{_LOOPBACK_HOST}\s*[:\s,]\s*['\"]?(?:{ports})\b", command, re.I):
        return True
    # N'importe quel hôte suivi d'un port de Nova (127.1:8430, 0x7f000001:8420, [::]:8430).
    return re.search(rf"[\w.\]-]:(?:{ports})\b", command) is not None


def _command_destructive(command: str) -> bool:
    """Lit la commande elle-même, segment par segment : la raison ne nomme que le premier programme qui écrit."""
    import shlex

    from backend import oskit

    from .macos_tools import SEGMENT_SPLIT  # import tardif : macos_tools importe ce module

    if nova_api_call(command):
        return True
    if oskit.IS_WIN and _WIN_WRITE.search(command):
        return True
    for segment in SEGMENT_SPLIT.split(command):
        try:
            tokens = shlex.split(segment, posix=not oskit.IS_WIN)
        except ValueError:
            continue
        while tokens and re.match(r"^\w+=", tokens[0]):
            tokens.pop(0)
        if tokens and _prog_destructive(tokens[0].replace("\\", "/").rsplit("/", 1)[-1], tokens[1:]):
            return True
    return False


def _is_destructive_shell(reason: str, command: str = "") -> bool:
    """La commande perd des données ou lance une commande non lue : `reason` vient de classify_shell, `command`
    (si connue) est relue en entier."""
    low = reason.lower()
    # « rm » en mot entier : ni « format.sh », ni une adresse (« …/permissions », « #format-spec »). Une commande
    # mal formée n'a pas pu être relue : elle compte comme dangereuse.
    if _DESTRUCTIVE_WORDS.search(low):
        return True
    if command:
        return _command_destructive(command)
    # Commande inconnue (substitution jugée à part) : le programme nommé par la raison, sans ses arguments.
    m = _REASON_PROG.match(reason)
    return bool(m) and m.group(1).lower() not in _INLINE_CODE and _prog_destructive(m.group(1), [])


REGISTRY: dict[str, ToolSpec] = {}


def tool(
    *,
    group: str,
    confirm: ConfirmRule = False,
    risk: RiskLevel = "read",
    name: str | None = None,
    blocking: bool = False,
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
        REGISTRY[tool_name] = ToolSpec(tool_name, inspect.getdoc(fn) or tool_name, fn, model, confirm, group, risk,
                                     blocking)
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
        if spec.blocking:
            result = await asyncio.to_thread(spec.func, **args)   # le contexte (conversation, auteur) suit
        else:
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
            mcp.add_tool(_tool_errors(spec.func), name=spec.name, description=description, annotations=annotations)
        except TypeError:
            mcp.add_tool(_tool_errors(spec.func), name=spec.name, description=description)
    return mcp


def _tool_errors(func: Callable[..., Any]) -> Callable[..., Any]:
    """Le SDK MCP ne montre au client que « Error executing tool X » pour toute exception autre que ToolError :
    « Tâche 999 introuvable » ou « Rappel illisible » n'arrivaient jamais au modèle, qui ne pouvait pas se
    corriger. Le message de l'erreur est rendu tel quel (les erreurs de Nova sont écrites pour être lues)."""
    try:
        from mcp.server.mcpserver.exceptions import ToolError
    except ImportError:
        try:
            from mcp.server.fastmcp.exceptions import ToolError
        except ImportError:
            return func

    def message(exc: Exception) -> str:
        return str(exc) or type(exc).__name__

    if inspect.iscoroutinefunction(func):
        @functools.wraps(func)
        async def run_async(*args: Any, **kwargs: Any) -> Any:
            try:
                return await func(*args, **kwargs)
            except ToolError:
                raise
            except Exception as exc:  # noqa: BLE001 - rendue au modèle
                raise ToolError(message(exc)) from exc
        return run_async

    @functools.wraps(func)
    def run(*args: Any, **kwargs: Any) -> Any:
        try:
            return func(*args, **kwargs)
        except ToolError:
            raise
        except Exception as exc:  # noqa: BLE001 - rendue au modèle
            raise ToolError(message(exc)) from exc
    return run
