"""/api/status sert les sondes récentes (cache des machines) ; ?fresh=1 force une nouvelle sonde."""

from __future__ import annotations

from starlette.testclient import TestClient


def test_statut_garde_le_cache_sauf_fresh(monkeypatch):
    from backend import main

    seen: list[bool] = []

    async def payload(force: bool = False):
        seen.append(force)
        return {"type": "status"}

    monkeypatch.setattr(main.router, "status_payload", payload)
    # Sans « with » : le démarrage et l'arrêt de l'appli (qui ferment la base) ne doivent pas toucher les autres tests.
    client = TestClient(main.app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    assert client.get("/api/status").status_code == 200
    assert client.get("/api/status?fresh=1").status_code == 200
    assert seen[-2:] == [False, True]
