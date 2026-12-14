"""Accès à l'API : appairage, clients natifs, navigateurs, clés API (sans démarrer les services de fond)."""

import pytest
from starlette.testclient import TestClient

from backend import devices
from backend.main import app


def _paired() -> dict[str, str]:
    """En-têtes d'un appareil appairé : codes, clés, appareils et configuration lui sont réservés."""
    token, _ = devices.register("Studio de test", "browser")
    return {"X-Nova": "1", "Authorization": f"Bearer {token}"}

LOCAL = ("127.0.0.1", 50000)


@pytest.fixture
def native():
    return TestClient(app, client=LOCAL, base_url="http://127.0.0.1:8420")


def test_client_natif_local(native):
    assert native.get("/api/status").status_code == 200


def test_navigateur_sans_jeton_refuse(native):
    assert native.get("/api/status", headers={"Sec-Fetch-Mode": "cors"}).status_code == 401
    assert native.get("/api/status", headers={"X-Forwarded-Host": "x"}).status_code == 401
    assert native.get("/api/status", headers={"x-nova-ui": "1"}).status_code == 401


def test_navigateur_maison_et_tailnet(native):
    maison = {"x-nova-ui": "1", "x-nova-ui-bind": "127.0.0.1", "x-forwarded-host": "127.0.0.1:8430",
              "x-forwarded-for": "127.0.0.1"}
    assert native.get("/api/pair/status", headers=maison).json()["local"] is True
    sans_bind = {**maison, "x-nova-ui-bind": ""}
    assert native.get("/api/pair/status", headers=sans_bind).json()["local"] is False
    tailnet = {**maison, "x-forwarded-for": "100.64.1.2", "tailscale-user-login": "a@b"}
    assert native.get("/api/pair/status", headers=tailnet).json()["local"] is False


def test_cle_api_limitee():
    token, _ = devices.register("Clé", "api")
    c = TestClient(app, client=("100.64.1.2", 50000))
    auth = {"Authorization": f"Bearer {token}"}
    assert c.get("/v1/models", headers=auth).status_code == 200
    assert c.get("/api/devices", headers=auth).status_code == 403


def test_code_d_appairage_par_un_appareil(native):
    code = native.post("/api/pair/code", headers=_paired()).json()["code"]
    phone = TestClient(app, client=("100.64.1.2", 50000))
    r = phone.post("/api/pair/claim", json={"code": code, "label": "Téléphone"})
    assert r.status_code == 200 and devices.COOKIE in r.cookies
    assert phone.get("/api/status").status_code == 200
