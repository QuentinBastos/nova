"""Téléchargement des modèles de l'IA locale depuis le Studio : Ollama simulé, jamais de vrai téléchargement."""

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import llm, model_pull
from backend.config import settings


@pytest.fixture(autouse=True)
def etat_vide():
    model_pull._state.update(running=False, models=[], current="", completed=0, total=0, error="", done=False)
    yield
    model_pull._state.update(running=False, models=[], current="", completed=0, total=0, error="", done=False)


def _ollama(monkeypatch, installed, pulls, lines=None, status=200):
    """Faux Ollama : /api/tags rend `installed`, /api/pull note le modèle demandé et rend `lines`."""

    def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": n} for n in installed]})
        if request.url.path == "/api/pull":
            name = json.loads(request.content)["model"]
            pulls.append(name)
            body = lines if lines is not None else [
                {"status": "pulling manifest"},
                {"status": "pulling a", "digest": "sha256:a", "total": 1000, "completed": 400},
                {"status": "pulling b", "digest": "sha256:b", "total": 3000, "completed": 3000},
                {"status": "pulling a", "digest": "sha256:a", "total": 1000, "completed": 1000},
                {"status": "success"},
            ]
            installed.append(name)
            return httpx.Response(status, content="\n".join(json.dumps(x) for x in body).encode())
        return httpx.Response(404)

    monkeypatch.setattr(llm, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def test_telechargement_des_modeles_manquants(monkeypatch):
    pulls: list[str] = []
    _ollama(monkeypatch, ["autre:1b"], pulls)
    ended = []

    async def run():
        async def on_end():
            ended.append(True)

        first = model_pull.start("http://ollama.test/", ["gemma4:12b", "bge-m3"], on_end)
        assert first["running"] and first["current"] == "gemma4:12b"
        # Un deuxième clic pendant le téléchargement : pas de deuxième téléchargement.
        assert model_pull.start("http://ollama.test", ["gemma4:12b"])["models"] == ["gemma4:12b", "bge-m3"]
        await model_pull._task

    asyncio.run(run())
    st = model_pull.state()
    assert pulls == ["gemma4:12b", "bge-m3"]
    assert st["done"] and not st["running"] and not st["error"]
    assert (st["completed"], st["total"]) == (4000, 4000)
    assert ended == [True]


@pytest.mark.parametrize("lines,status,expected", [
    ([{"error": "pull model manifest: file does not exist"}], 200, "introuvable"),
    ([{"status": "pulling a", "digest": "sha256:a", "total": 10, "completed": 5}], 200, "impossible"),
    ([{"error": "write /models: no space left on device"}], 200, "place"),
])
def test_echec_dit_en_francais(monkeypatch, lines, status, expected):
    _ollama(monkeypatch, [], [], lines, status)

    async def run():
        model_pull.start("http://ollama.test", ["gemma4:12b"])
        await model_pull._task

    asyncio.run(run())
    st = model_pull.state()
    assert not st["running"] and not st["done"] and expected in st["error"]


def test_ollama_injoignable(monkeypatch):
    def handler(request):
        raise httpx.ConnectError("refusé", request=request)

    monkeypatch.setattr(llm, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handler)))

    async def run():
        model_pull.start("http://ollama.test", ["gemma4:12b"])
        await model_pull._task

    asyncio.run(run())
    assert "injoignable" in model_pull.state()["error"]


def test_rien_a_telecharger():
    with pytest.raises(ValueError):
        model_pull.start("http://ollama.test", [])


def test_route_ne_telecharge_que_ce_qui_manque(monkeypatch):
    from backend.main import app

    _ollama(monkeypatch, [settings.mac.model], [])
    started = []
    monkeypatch.setattr(model_pull, "start", lambda url, models, on_end=None: started.append((url, models)) or
                        {"running": True, "models": models})
    client = TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    status = client.get("/api/status?fresh=1").json()["nodes"]["mac"]
    assert status["model_installed"] is True and status["embed_installed"] is False
    r = client.post("/api/models/pull", headers={"X-Nova": "1"})
    assert r.status_code == 200, r.text
    assert started == [(settings.mac.base_url, [settings.mac.embed_model])]
    assert client.get("/api/models/pull").json()["running"] is False


def test_route_rien_a_telecharger(monkeypatch):
    from backend.main import app

    _ollama(monkeypatch, [settings.mac.model, f"{settings.mac.embed_model}:latest"], [])
    client = TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    r = client.post("/api/models/pull", headers={"X-Nova": "1"})
    assert r.status_code == 409 and "déjà" in r.json()["detail"]


def test_route_ollama_coupe(monkeypatch):
    from backend.main import app

    def handler(request):
        raise httpx.ConnectError("refusé", request=request)

    monkeypatch.setattr(llm, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    client = TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    r = client.post("/api/models/pull", headers={"X-Nova": "1"})
    assert r.status_code == 409 and "coupée" in r.json()["detail"]


def test_route_refusee_sans_en_tete_nova(monkeypatch):
    """Une page web tierce ne lance pas un téléchargement de plusieurs Go (POST sans X-Nova ni JSON)."""
    from backend.main import app

    monkeypatch.setattr(model_pull, "start", lambda *a, **k: pytest.fail("téléchargement lancé"))
    client = TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    assert client.post("/api/models/pull").status_code == 403
