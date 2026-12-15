"""Serveur MCP « nova-permission » : Claude Code y demande l'autorisation de chaque action.

Branché par `--permission-prompt-tool mcp__nova-permission__approve`. La décision vient du backend
Nova, qui applique le mode choisi dans le Studio (Demander / Auto / Sans limite) et, s'il le faut,
affiche la demande sur le machine maison et téléphone.
"""

from __future__ import annotations

import json
import os
from typing import Any

import httpx

try:  # mcp 2.x a renommé FastMCP en MCPServer
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:
    from mcp.server.fastmcp import FastMCP

API = os.environ.get("NOVA_API", "http://127.0.0.1:8420")


def _auth() -> dict[str, str]:
    """Jeton des outils locaux (~/.nova/app_token), écrit par le backend au démarrage."""
    path = os.path.expanduser(os.environ.get("NOVA_APP_TOKEN_FILE", "~/.nova/app_token"))
    try:
        with open(path, encoding="utf-8") as fh:
            token = fh.read().strip()
    except OSError:
        return {}
    return {"Authorization": f"Bearer {token}"} if token else {}
mcp = FastMCP("nova-permission")


@mcp.tool(structured_output=False)  # réponse en texte seul : Claude lit le JSON du bloc texte
async def approve(tool_name: str, input: dict[str, Any], tool_use_id: str | None = None) -> str:  # noqa: A002
    """Décide si Claude Code peut lancer un outil (réponse au format permission-prompt-tool)."""
    try:
        async with httpx.AsyncClient(timeout=None) as client:
            # Dossier de travail de Claude : un chemin relatif (« cat .ssh/config ») part de là.
            r = await client.post(f"{API}/api/agent-permission", json={"tool_name": tool_name, "input": input,
                                        "conversation_id": os.environ.get("NOVA_CONVERSATION_ID"),
                                        "cwd": os.environ.get("NOVA_CLAUDE_CWD") or os.getcwd(),
                                        "tool_use_id": tool_use_id},
                                  headers=_auth())
            r.raise_for_status()
            data = r.json()
            allowed, message = data["allow"], data.get("message", "")
            # Question (AskUserQuestion) : Nova renvoie les réponses du chat dans l'entrée de l'outil.
            updated = data.get("updated_input") if isinstance(data.get("updated_input"), dict) else input
    except Exception as exc:  # noqa: BLE001 - backend injoignable : on refuse
        allowed, message, updated = False, f"Nova injoignable ({exc})", input
    if allowed:
        return json.dumps({"behavior": "allow", "updatedInput": updated})
    return json.dumps({"behavior": "deny", "message": message or "Refusé depuis Nova."})


if __name__ == "__main__":
    mcp.run()
