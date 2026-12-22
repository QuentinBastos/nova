"""Statut des services : les groupes et Docker sont lus en même temps (relu par chaque page ouverte), avec le même
résultat qu'avant."""

from __future__ import annotations

import asyncio
import time

from backend import oskit, services


def test_groupes_et_docker_lus_en_meme_temps(monkeypatch):
    async def lent_running(name):
        await asyncio.sleep(0.05)
        return name == "agent"

    async def installe(name):
        return True

    async def docker():
        await asyncio.sleep(0.05)
        return {"running": False, "memory_gb": None}

    monkeypatch.setattr(oskit, "service_manager", lambda: ("launchd", ""))
    monkeypatch.setattr(services, "is_running", lent_running)
    monkeypatch.setattr(oskit, "service_installed", installe)
    monkeypatch.setattr(services, "docker_status", docker)
    t = time.perf_counter()
    result = asyncio.run(services.group_status())
    elapsed = time.perf_counter() - t
    # L'un après l'autre : (groupes + Docker) × 50 ms ; en même temps : ~50 ms.
    assert elapsed < 0.05 * (len(services.GROUPS) + 1) * 0.6, elapsed
    assert set(result) == {*services.GROUPS, "docker"}
    assert result["studio"]["running"] is True and result["studio"]["all_running"] is False
    assert result["studio"]["installed"] is True and result["docker"] == {"running": False, "memory_gb": None}


def test_sans_gestionnaire_etat_inconnu(monkeypatch):
    async def docker():
        return {"running": False, "memory_gb": None}

    monkeypatch.setattr(oskit, "service_manager", lambda: (None, "conteneur"))
    monkeypatch.setattr(services, "docker_status", docker)
    result = asyncio.run(services.group_status())
    assert all(result[g]["running"] is None and result[g]["detail"] == "conteneur" for g in services.GROUPS)
