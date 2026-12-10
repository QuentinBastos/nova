"""Serveur MCP « jarvis-memory » : la mémoire ~/JarvisMemory, partagée avec Claude et Gemini.

    uv run python -m mcp_servers.memory_server
"""

from __future__ import annotations

from mcp_servers import macos_tools  # noqa: F401 - enregistre les outils mémoire
from mcp_servers.registry import build_fastmcp

NAMES = {"memory_search", "memory_read", "memory_write", "memory_list"}

if __name__ == "__main__":
    build_fastmcp("jarvis-memory", {macos_tools.GROUP}, names=NAMES).run()
