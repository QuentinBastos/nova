"""Interrupteurs des services locaux (Studio, IA locale Ollama, Voix), quel que soit le système.

Le gestionnaire dépend du système (launchd sur macOS, systemd utilisateur sous Linux, Planificateur de
tâches sous Windows, voir backend/oskit.py). Sans gestionnaire, ou service non installé, l'interrupteur
se désactive : `group_status` le dit (`manageable`, `installed`) et `set_group` refuse sans lever.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from . import oskit

log = logging.getLogger("nova.services")

GROUPS = oskit.GROUPS


async def is_running(name: str) -> bool:
    return await oskit.service_running(name)


async def docker_status() -> dict[str, Any]:
    """Docker Desktop (macOS) tourne-t-il, et combien de RAM sa machine virtuelle réserve-t-elle ?

    Sa VM garde sa réservation entière : avec un modèle local de ~8 Go, 16 Go ne suffisent pas.
    Ailleurs, Docker partage la mémoire du système : rien à signaler.
    """
    if not oskit.IS_MAC:
        return {"running": False, "memory_gb": None}
    _, out = await oskit.run("/bin/ps", "-axo", "args=")
    for line in out.splitlines():
        if "com.docker.virtualization" in line:
            match = re.search(r"--memoryMiB\s+(\d+)", line)
            return {"running": True, "memory_gb": round(int(match.group(1)) / 1024, 1) if match else None}
    return {"running": False, "memory_gb": None}


async def group_status() -> dict[str, dict[str, Any]]:
    """État de chaque groupe de services et de Docker, lus en même temps : relu par chaque page ouverte (statut des
    machines), il ne doit pas attendre chaque groupe l'un après l'autre (ps pour Docker prend ~25 ms sur un Mac)."""
    manager, why = oskit.service_manager()

    async def one(names: list[str]) -> dict[str, Any]:
        if manager is None:
            # Sans gestionnaire (conteneur Docker) : l'état est inconnu, pas « éteint ». null reste faux pour
            # l'interface, qui peut afficher « géré hors de Nova ».
            return {"running": None, "all_running": None, "installed": False, "manageable": False, "detail": why}
        states, installed = await asyncio.gather(
            asyncio.gather(*(is_running(n) for n in names)),
            asyncio.gather(*(oskit.service_installed(n) for n in names)))
        ok = all(installed)
        return {"running": any(states), "all_running": all(states), "installed": ok, "manageable": ok,
                "detail": "" if ok else f"service non installé ({manager})"}

    groups = list(GROUPS.items())
    *states, docker = await asyncio.gather(*(one(names) for _, names in groups), docker_status())
    result: dict[str, dict[str, Any]] = {group: state for (group, _), state in zip(groups, states, strict=True)}
    result["docker"] = docker
    return result


async def set_group(group: str, enabled: bool) -> dict[str, Any]:
    if group not in GROUPS:
        raise ValueError(f"Groupe inconnu : {group}")
    manager, why = oskit.service_manager()
    if manager is None:
        return {"group": group, "enabled": False, "ok": False, "error": why, "status": await group_status()}
    names = GROUPS[group]
    changed: list[str] = []
    errors: list[str] = []
    for name in names:
        if not await oskit.service_installed(name):
            continue
        ok, detail = await oskit.service_set(name, enabled)
        if ok:
            changed.append(oskit.service_id(name))
        else:
            errors.append(f"{name} : {detail}")

    if not enabled:
        for _ in range(30):
            if not any(await asyncio.gather(*(is_running(n) for n in names))):
                break
            await asyncio.sleep(0.3)

    res: dict[str, Any] = {"group": group, "enabled": enabled, "labels": changed, "ok": not errors,
                           "status": await group_status()}
    if errors:
        res["error"] = "; ".join(errors)
    if not changed and not errors:
        res.update(ok=False, error=f"Service « {group} » non installé sur cette machine")
    return res
