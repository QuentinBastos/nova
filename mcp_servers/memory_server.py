"""Serveur MCP « nova-memory » : la mémoire ~/NovaMemory, partagée avec Claude et Gemini.

    uv run python -m mcp_servers.memory_server
"""

from __future__ import annotations

from mcp_servers import macos_tools  # noqa: F401 - enregistre les outils mémoire
from mcp_servers.registry import build_fastmcp

NAMES = {"memory_search", "memory_read", "memory_write", "memory_edit", "memory_list"}

if __name__ == "__main__":
    build_fastmcp("nova-memory", {macos_tools.GROUP}, names=NAMES).run()
