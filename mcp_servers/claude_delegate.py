"""Serveur MCP « nova-claude » : délègue une tâche d'ingénierie à Claude Code (CLI, mode headless).

    uv run python -m mcp_servers.claude_delegate
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import time
from collections.abc import Awaitable, Callable
from typing import Annotated, Any

from pydantic import Field

from backend.config import expand, settings
from backend.events import report_progress
from mcp_servers.registry import build_fastmcp, tool

GROUP = "claude"
OnEvent = Callable[[dict[str, Any]], Awaitable[None]]


def _claude_binary() -> str:
    configured = settings.claude.binary
    from backend.oskit import tool_path

    found = shutil.which(configured) or shutil.which("claude", path=tool_path())
    if not found:
        raise FileNotFoundError("CLI « claude » introuvable (installe Claude Code ou règle claude.binary)")
    return found


def _summarize_tool_input(name: str, data: dict[str, Any]) -> str:
    for key in ("file_path", "path", "command", "pattern", "url", "description"):
        if key in data and isinstance(data[key], str):
            value = data[key]
            return f"{name} · {value[:90]}"
    return name


# Lancé par Nova : passer par ses outils plutôt que par le shell, dont chaque commande non lue
# seule attend une validation dans le Studio (et personne ne la voit si on parle depuis le téléphone).
def nova_hint() -> str:
    user = settings.user.name.strip()
    who = f"l'assistante de {user}" if user else "l'assistante personnelle de la machine"
    tickets = (f", et tickets / plans {settings.work.display} = issues GitHub de {settings.work.github_repo} : un plan "
               "est un ticket avec des étapes à cocher, statut à faire / en cours / bloqué / fait, journal en "
               "commentaires") if settings.work.enabled else ""
    return (
        f"Tu es lancé par {settings.user.assistant_name or 'Nova'}, {who}, qui te parle en français : réponds en "
        "français, en tutoyant. Quand un outil MCP de Nova couvre la demande, utilise-le au lieu du shell : "
        "nova-apps (RAM de la machine, fermer une application, réveiller ou endormir le PC à GPU), nova-memory "
        "(sa mémoire, dont un éventuel profil/machines.md qui décrit les machines), thunderbird (mails), playwright "
        f"(navigateur), nova-work (todo{tickets}). "
        "Toute action qui modifie quelque chose passe par une validation dans le Studio."
    )


LOGIN_HINT = ("Le profil Claude de Nova n'est pas connecté. Dans un terminal : "
              "CLAUDE_CONFIG_DIR={dir} claude, puis /login avec ton compte perso.")


def _needs_login(text: str) -> bool:
    low = text.lower()
    return any(k in low for k in ("/login", "not logged in", "invalid api key", "please run", "authentication", "oauth token"))


async def run_claude(project_path: str, task: str, *, session_id: str | None = None,
                     on_event: OnEvent | None = None, studio_mode: str = "auto") -> dict[str, Any]:
    cwd = expand(project_path or settings.claude.default_project)
    if not cwd.is_dir():
        return {"ok": False, "error": f"Projet introuvable : {cwd}"}
    streaming = on_event is not None
    from backend.mcp_hub import claude_mcp_args

    # Mode Demander : même les éditions passent par la validation du Studio (nova-permission).
    perm = "default" if studio_mode == "ask" else settings.claude.permission_mode
    # Une consigne dictée en liste (« - corrige… ») serait lue comme une option de la CLI : une espace
    # devant suffit à en faire un texte.
    prompt = f" {task}" if task.startswith("-") else task
    argv = [_claude_binary(), "-p", prompt, "--output-format", "stream-json" if streaming else "json",
            "--permission-mode", perm, *claude_mcp_args(), "--append-system-prompt", nova_hint()]
    if streaming:
        argv.append("--verbose")
    if settings.claude.allowed_tools:
        argv += ["--allowedTools", ",".join(settings.claude.allowed_tools)]
    if settings.claude.model:
        argv += ["--model", settings.claude.model]
    if session_id:
        argv += ["--resume", session_id]

    # Une session Claude Code parente pose ces variables ; un enfant headless doit partir propre.
    env = {k: v for k, v in os.environ.items() if k not in {"CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"}}
    from backend.oskit import tool_path

    env["PATH"] = tool_path(env.get("PATH"))
    from backend.events import current_conversation

    # Le pont de permission (lancé par Claude, il hérite de cet environnement) dit de quelle conversation vient
    # chaque demande de validation.
    if (conv := current_conversation.get()):
        env["NOVA_CONVERSATION_ID"] = conv
    from backend.setup import cloud_env

    env.update(cloud_env())  # clés ANTHROPIC_API_KEY / GEMINI_API_KEY de l'assistant, si données
    # Profil Claude propre à Nova (compte perso) : ni les connecteurs ni le compte du travail.
    if settings.claude.config_dir.strip():
        profile = expand(settings.claude.config_dir)
        profile.mkdir(parents=True, exist_ok=True)
        env["CLAUDE_CONFIG_DIR"] = str(profile)
    # Laisse le temps de répondre à une demande de validation dans le Studio.
    env.setdefault("MCP_TOOL_TIMEOUT", str((settings.security.confirm_timeout_s + 30) * 1000))

    started = time.perf_counter()
    proc = await asyncio.create_subprocess_exec(*argv, cwd=cwd, env=env, stdin=asyncio.subprocess.DEVNULL,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                                                limit=16 * 1024 * 1024)
    final: dict[str, Any] | None = None
    raw_lines: list[str] = []

    async def consume() -> None:
        nonlocal final
        assert proc.stdout is not None
        async for raw in proc.stdout:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            raw_lines.append(line)
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            if data.get("type") == "result" or not streaming:
                final = data
            elif data.get("type") == "assistant" and on_event:
                for block in (data.get("message") or {}).get("content") or []:
                    if block.get("type") == "tool_use":
                        await on_event({"kind": "tool", "text": _summarize_tool_input(block.get("name", "?"), block.get("input") or {})})
                    elif block.get("type") == "text" and block.get("text", "").strip():
                        await on_event({"kind": "text", "text": block["text"].strip()[:300]})

    try:
        await asyncio.wait_for(consume(), settings.claude.timeout_s)
        await proc.wait()
    except TimeoutError:
        proc.kill()
        return {"ok": False, "error": f"Claude Code a dépassé {settings.claude.timeout_s} s", "project_path": str(cwd)}
    except asyncio.CancelledError:
        proc.kill()
        raise

    stderr = (await proc.stderr.read()).decode("utf-8", errors="replace") if proc.stderr else ""
    if final is None and raw_lines and not streaming:
        try:
            final = json.loads("\n".join(raw_lines))
        except json.JSONDecodeError:
            final = None
    if final is None or (final.get("is_error") and _needs_login(str(final.get("result", "")))):
        error = (stderr or "\n".join(raw_lines))[-2000:] or f"code de sortie {proc.returncode}"
        if _needs_login(error + str((final or {}).get("result", ""))):
            error = LOGIN_HINT.format(dir=settings.claude.config_dir)
        return {"ok": False, "error": error, "project_path": str(cwd)}
    return {
        "ok": not final.get("is_error", False) and proc.returncode == 0,
        "result": final.get("result", ""),
        "session_id": final.get("session_id"),
        "duration_ms": final.get("duration_ms") or int((time.perf_counter() - started) * 1000),
        "cost_usd": final.get("total_cost_usd"),
        "num_turns": final.get("num_turns"),
        "project_path": str(cwd),
    }


def _confirm_delegation(args: dict[str, Any], ctx: dict[str, Any]) -> str | None:
    if ctx.get("explicit_claude"):
        return None
    return f"Laisser Claude Code modifier {args.get('project_path') or settings.claude.default_project}"


@tool(group=GROUP, risk="write_local", confirm=_confirm_delegation)
async def delegate_to_claude_code(
    project_path: Annotated[str, Field(description="Chemin absolu ou ~ du projet (dépôt) concerné")],
    task: Annotated[str, Field(description="Consigne complète et autonome pour Claude Code")],
) -> dict[str, Any]:
    """Délègue à Claude Code une tâche d'ingénierie logicielle complexe (multi-fichiers, refactor, débogage,
    tests) dans un projet local. Renvoie le compte rendu, la durée et le coût."""

    async def forward(event: dict[str, Any]) -> None:
        await report_progress({"type": "tool_progress", "text": event["text"]})

    return await run_claude(project_path, task, on_event=forward)


if __name__ == "__main__":
    build_fastmcp("nova-claude", {GROUP}).run()
