"""Coffre (Bitwarden) depuis les Réglages : état et déverrouillage par les routes /api/mcp/{name}/vault, sans passer
par le modèle. Seul un appareil appairé y a droit ; le déverrouillage déclenche la saisie du mot de passe (pop-up)."""

import json

import pytest
from starlette.testclient import TestClient

import backend.main as main
from backend import devices
from backend.main import app

BROWSER = {"x-nova-ui": "1"}


class StubHub:
    """Faux hub : un coffre « coffre » (verrouillable) et un connecteur ordinaire « plat »."""

    def __init__(self) -> None:
        self.locked = True
        self.unlock_calls = 0

    def status(self, name: str) -> dict:
        if name == "coffre":
            return {"name": name, "vault": True, "state": "ready", "tools": []}
        if name == "plat":
            return {"name": name, "vault": False, "state": "ready", "tools": []}
        raise KeyError(name)

    async def call_tool(self, server: str, tool: str, args: dict | None = None) -> str:
        if tool == "status":
            return json.dumps({"status": "locked" if self.locked else "unlocked"})
        if tool == "lock":
            self.locked = True
            return "{}"
        if tool == "unlock":   # en vrai : demande le mot de passe (pop-up) ; ici, déverrouille directement
            self.unlock_calls += 1
            self.locked = False
            return "{}"
        raise KeyError(tool)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(main, "mcp_hub", StubHub())
    main._VAULT_UNLOCKS.clear()
    token, device = devices.register("Appareil de test")
    try:
        c = TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
        paired = {**BROWSER, "Authorization": f"Bearer {token}", "X-Nova": "1"}
        yield c, paired
    finally:
        devices.revoke(device["id"])
        main._VAULT_UNLOCKS.clear()


def test_etat_du_coffre_reserve_a_un_appareil_appaire(client):
    c, paired = client
    # Sans jeton d'appareil appairé : refusé (401 de l'authentification globale, ou 403 du garde des connecteurs).
    assert c.get("/api/mcp/coffre/vault", headers={**BROWSER, "X-Nova": "1"}).status_code in (401, 403)
    assert c.post("/api/mcp/coffre/vault", json={"action": "unlock"},
                  headers={**BROWSER, "X-Nova": "1"}).status_code in (401, 403)
    r = c.get("/api/mcp/coffre/vault", headers=paired)
    assert r.status_code == 200 and r.json() == {"status": "locked"}


def test_un_connecteur_ordinaire_n_a_pas_de_coffre(client):
    c, paired = client
    assert c.get("/api/mcp/plat/vault", headers=paired).status_code == 404
    assert c.post("/api/mcp/plat/vault", json={"action": "unlock"}, headers=paired).status_code == 404
    assert c.get("/api/mcp/inconnu/vault", headers=paired).status_code == 404


def test_verrouiller_et_deverrouiller(client):
    c, paired = client
    # Déverrouillage : la requête n'attend pas la saisie, elle répond « lancé », puis l'état passe à déverrouillé.
    assert c.post("/api/mcp/coffre/vault", json={"action": "unlock"}, headers=paired).json() == {"started": True}
    for _ in range(20):
        if c.get("/api/mcp/coffre/vault", headers=paired).json()["status"] == "unlocked":
            break
    assert c.get("/api/mcp/coffre/vault", headers=paired).json() == {"status": "unlocked"}
    assert main.mcp_hub.unlock_calls == 1
    # Verrouiller : immédiat.
    assert c.post("/api/mcp/coffre/vault", json={"action": "lock"}, headers=paired).json() == {"status": "locked"}


def test_action_invalide_refusee(client):
    c, paired = client
    assert c.post("/api/mcp/coffre/vault", json={"action": "ouvre"}, headers=paired).status_code == 422
