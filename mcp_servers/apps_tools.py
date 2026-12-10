"""Outils « mémoire du Mac » : quelles applications tiennent la RAM, et les fermer proprement.

    uv run python -m mcp_servers.apps_tools
"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from backend import apps_memory
from mcp_servers.registry import build_fastmcp, tool

GROUP = "apps"


@tool(group=GROUP, risk="read")
async def apps_memory_usage() -> dict[str, Any]:
    """RAM du Mac : mémoire utilisée, swap, et les applications qui en prennent le plus (Docker, Chrome,
    Discord, émulateur Android, simulateur iOS…), regroupées comme dans le Moniteur d'activité."""
    data = await apps_memory.usage()
    data.pop("_raw", None)
    data["apps"] = data["apps"][:12]
    return data


@tool(group=GROUP, risk="write_local", confirm=lambda args, _c: f"Fermer « {args.get('name')} » pour libérer de la RAM")
async def quit_app(
    name: Annotated[str, Field(description="Nom exact tel que donné par apps_memory_usage (ex. Docker, Google Chrome, Discord, Émulateur Android)")],
) -> dict[str, Any]:
    """Ferme proprement une application pour libérer de la RAM (Docker : arrêt de sa machine virtuelle,
    émulateur Android et simulateur iOS : arrêt des appareils). Claude et Jarvis ne sont jamais fermés."""
    return await apps_memory.quit_app(name)


if __name__ == "__main__":
    # Servi à Claude : la RAM du Mac et l'alimentation du PC fixe (réveil par Wake-on-LAN, relais compris).
    from mcp_servers import macos_tools

    names = {"apps_memory_usage", "quit_app", "wake_desktop_pc", "sleep_desktop_pc", "desktop_status"}
    build_fastmcp("jarvis-apps", {GROUP, macos_tools.GROUP}, names=names).run()
