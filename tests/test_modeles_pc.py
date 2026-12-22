"""Choix des modèles du PC à GPU depuis le Studio (« PC GPU » et « Privé ») et mode Auto qui laisse le PC tranquille
quand quelqu'un s'en sert peut-être (jeu). Aucun vrai réseau : transport httpx simulé."""

import asyncio
import json

import httpx
import pytest
from starlette.testclient import TestClient

from backend import llm
from backend.config import settings
from backend.router import Mode, Router, model_parts

IP = "100.64.0.9"
HF = "hf.co/auteur/Modele-Libre-35B-i1-GGUF:IQ3_M"

TAGS = [
    {"name": HF, "size": 28 * 10**9, "digest": "a1",
     "details": {"parameter_size": "56.4B", "quantization_level": "IQ3_M"},
     "capabilities": ["tools", "thinking", "completion"]},
    {"name": "bge-m3:latest", "size": 10**9, "digest": "b2", "details": {}, "capabilities": ["embedding"]},
    {"name": "gemma4:26b", "size": 18 * 10**9, "digest": "c3",
     "details": {"parameter_size": "25.2B", "quantization_level": "Q4_K_M"},
     "capabilities": ["completion", "vision", "tools", "thinking"]},
]


class FakeOllama:
    """Ollama du PC : /api/tags (avec ou sans capacités), /api/show, /api/ps."""

    def __init__(self, tags=TAGS, with_caps=True, loaded=()):
        self.tags, self.with_caps, self.loaded, self.online = list(tags), with_caps, list(loaded), True
        self.calls: list[tuple[str, bytes]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.url.path, request.content))
        if request.url.host != IP or not self.online:
            raise httpx.ConnectError("muet")
        if request.url.path == "/api/tags":
            models = [m if self.with_caps else {k: v for k, v in m.items() if k != "capabilities"}
                      for m in self.tags]
            return httpx.Response(200, json={"models": models})
        if request.url.path == "/api/show":
            name = json.loads(request.content)["model"]
            entry = next(m for m in self.tags if m["name"] == name)
            return httpx.Response(200, json={"capabilities": entry["capabilities"]})
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": n, "size_vram": 1} for n in self.loaded]})
        return httpx.Response(404)


@pytest.fixture
def pc(monkeypatch, tmp_path):
    # Liste des modèles vue au dernier passage du PC : propre à chaque test.
    monkeypatch.setattr(Router, "_catalog_file", lambda _self: tmp_path / "desktop_models.json")
    fake = FakeOllama()
    monkeypatch.setattr(llm, "_client", httpx.AsyncClient(transport=httpx.MockTransport(fake.handler)))
    monkeypatch.setattr(llm, "_tags", {})
    yield fake
    monkeypatch.setattr(llm, "_client", None)


async def _noop(*_a, **_k):
    return None


def _router(**desktop) -> Router:
    s = settings.model_copy(deep=True)
    s.desktop.tailscale_ip = IP
    s.desktop.model = "gemma4:26b"
    s.desktop.alt_models = []
    s.desktop.private_model = ""
    s.mac.base_url = "http://mac.test:11434"
    for k, v in desktop.items():
        setattr(s.desktop, k, v)
    return Router(s, _noop)


def test_nom_sur_deux_lignes():
    assert model_parts(HF) == ("Modele-Libre-35B-i1", "auteur", "IQ3_M")
    assert model_parts("gemma4:26b") == ("gemma4", "", "26b")
    assert model_parts("qwen3") == ("qwen3", "", "")


def test_catalogue_modeles_installes_sans_plongements(pc):
    cat = asyncio.run(_router().desktop_catalog())
    assert cat["known"]
    names = [m["name"] for m in cat["models"]]
    assert names == [HF, "gemma4:26b"]            # bge-m3 (plongements seuls) écarté
    hf, gemma = cat["models"]
    assert (hf["title"], hf["publisher"], hf["variant"]) == ("Modele-Libre-35B-i1", "auteur", "IQ3_M")
    assert hf["tools"] and not hf["vision"] and hf["installed"] and hf["size_bytes"] == 28 * 10**9
    assert gemma["tools"] and gemma["vision"] and gemma["configured"] and gemma["quantization"] == "Q4_K_M"
    # Liste reprise du sondage en cache : un seul /api/tags, pas de /api/show (les capacités y sont)
    paths = [p for p, _b in pc.calls]
    assert paths.count("/api/tags") == 1 and "/api/show" not in paths


def test_capacites_lues_une_fois_par_modele_quand_tags_les_tait(pc):
    pc.with_caps = False
    router = _router()
    for _ in range(3):
        cat = asyncio.run(router.desktop_catalog())
    assert [m["name"] for m in cat["models"]] == [HF, "gemma4:26b"]
    assert cat["models"][1]["vision"]
    shows = [json.loads(b)["model"] for p, b in pc.calls if p == "/api/show"]
    assert sorted(shows) == sorted(m["name"] for m in TAGS)   # une fois chacun, bge-m3 compris


def test_catalogue_pc_jamais_joint_donne_la_config(pc):
    pc.online = False
    cat = asyncio.run(_router(alt_models=["qwen3:8b"]).desktop_catalog())
    assert not cat["known"]
    assert [(m["name"], m["installed"]) for m in cat["models"]] == [("gemma4:26b", None), ("qwen3:8b", None)]


def test_pc_en_veille_garde_la_liste_vue_a_son_dernier_passage(pc):
    asyncio.run(_router().desktop_catalog())          # le PC répond : sa liste est gardée
    pc.online = False
    llm._tags.clear()                                 # Nova redémarré, PC en veille depuis
    router = _router()
    cat = asyncio.run(router.desktop_catalog())
    assert cat["known"] and cat["seen_at"]
    assert [(m["name"], m["installed"], m["vision"]) for m in cat["models"]] == [
        (HF, True, False), ("gemma4:26b", True, True)]


def test_modele_de_la_config_absent_du_pc_reste_propose(pc):
    cat = asyncio.run(_router(alt_models=["absent:1b"]).desktop_catalog())
    assert ("absent:1b", False) in [(m["name"], m["installed"]) for m in cat["models"]]


def test_choix_retire_du_pc_revient_a_la_config(pc):
    router = _router()
    router.desktop_model = "disparu:7b"
    asyncio.run(router.check("desktop", force=True))
    assert router.desktop_model == "gemma4:26b"
    router.desktop_model = HF                      # installé : gardé
    asyncio.run(router.check("desktop", force=True))
    assert router.desktop_model == HF


def test_prive_choisi_dans_le_studio_remplace_la_config(pc):
    router = _router(private_model="config:1b")
    assert router.private_model == "config:1b"
    router.private_override = HF
    assert router.private_model == HF and router.mode_available(Mode.PRIVE)
    router.private_override = ""
    assert router.private_model == "config:1b"
    sans = _router()
    assert not sans.mode_available(Mode.PRIVE)
    sans.private_override = HF                     # « Cerveau » propose Privé dès qu'un modèle est choisi
    assert sans.mode_available(Mode.PRIVE)
    status = asyncio.run(sans.status_payload())["nodes"]["desktop"]
    assert status["private_model"] == HF and status["private_source"] == "studio"


# ---------------------------------------------------------------- mode Auto et jeu


def _auto_engines(router: Router) -> list[str]:
    return [e.key for e in asyncio.run(router.route(Mode.AUTO)).engines]


@pytest.fixture
def mac_up(monkeypatch, pc):
    real_ping = llm.ping

    async def ping(url, timeout):
        if "mac.test" in url:
            return True, 2.0, [], None
        return await real_ping(url, timeout)
    monkeypatch.setattr(llm, "ping", ping)
    return pc


def test_auto_evite_le_pc_allume_sans_le_modele(mac_up):
    assert _auto_engines(_router()) == ["mac"]     # PC prêt, modèle pas chargé, pas réveillé par Nova


def test_auto_evite_le_pc_quand_un_autre_modele_est_charge(mac_up):
    mac_up.loaded = ["qwen3:8b"]
    assert _auto_engines(_router()) == ["mac"]


def test_auto_prend_le_pc_quand_le_modele_est_charge(mac_up):
    mac_up.loaded = ["gemma4:26b"]
    assert _auto_engines(_router()) == ["desktop", "mac"]


def test_auto_prend_le_pc_reveille_par_nova(mac_up):
    router = _router()
    router.desktop_woken_by_nova = router.desktop_woken_for_task = True
    assert _auto_engines(router) == ["desktop", "mac"]


def test_auto_evite_le_pc_allume_depuis_le_studio(mac_up):
    """Allumé par Nova depuis le Studio ou « réveille le PC » (pas pour une tâche) : Auto ne le prend pas, mais il
    reste « allumé par Nova » pour sa veille."""
    router = _router()
    router.desktop_woken_by_nova = True
    assert _auto_engines(router) == ["mac"]


def test_auto_sans_mac_ni_pc_libre_passe_au_secours(monkeypatch, pc):
    async def ping(url, timeout):
        return (True, 2.0, [], None) if IP in url else (False, None, [], "ConnectError")
    monkeypatch.setattr(llm, "ping", ping)
    route = asyncio.run(_router().route(Mode.AUTO))
    assert route.local_offline and [e.key for e in route.engines] == ["mac"]


def test_pc_gpu_explicite_utilise_toujours_le_pc(mac_up):
    route = asyncio.run(_router().route(Mode.PC_FIXE))
    assert [e.key for e in route.engines] == ["desktop"]


# ---------------------------------------------------------------- routes du Studio


@pytest.fixture
def studio(monkeypatch):
    from backend import main

    catalog = {"known": True, "models": [
        {"name": HF, "title": "Modele-Libre-35B-i1", "installed": True, "tools": False},
        {"name": "gemma4:26b", "title": "gemma4", "installed": True, "tools": True},
    ]}

    async def desktop_catalog():
        return catalog
    monkeypatch.setattr(main.router, "desktop_catalog", desktop_catalog)
    monkeypatch.setattr(main.router, "desktop_model", main.router.desktop_model)
    monkeypatch.setattr(main.router, "private_override", "")
    monkeypatch.setattr(main.router, "mode", main.router.mode)
    monkeypatch.setattr(main.settings.desktop, "tailscale_ip", IP)
    monkeypatch.setattr(main, "_broadcast_all", _noop)
    monkeypatch.setattr(main.router, "status_payload", _noop)
    client = TestClient(main.app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    yield main, client, catalog
    main.memory.kv_set("private_model", "")


def _post(client, path, model):
    return client.post(path, json={"model": model}, headers={"X-Nova": "1"})


def test_pc_gpu_accepte_un_modele_installe_avec_outils(studio):
    main, client, _ = studio
    r = _post(client, "/api/desktop/model", "gemma4:26b")
    assert r.status_code == 200 and main.router.desktop_model == "gemma4:26b"
    assert main.memory.kv_get("desktop_model") == "gemma4:26b"


def test_pc_gpu_refuse_sans_outils_ou_pas_installe(studio):
    main, client, _ = studio
    before = main.router.desktop_model
    r = _post(client, "/api/desktop/model", HF)
    assert r.status_code == 400 and "outils" in r.json()["detail"]
    assert _post(client, "/api/desktop/model", "inconnu:1b").status_code == 400
    assert main.router.desktop_model == before


def test_pc_jamais_joint_seule_la_config(studio):
    main, client, catalog = studio
    catalog["known"] = False
    assert _post(client, "/api/desktop/model", "autre:7b").status_code == 409
    assert _post(client, "/api/desktop/model", main.settings.desktop.model).status_code == 200


def test_prive_accepte_tout_modele_qui_repond_et_vide_revient_a_la_config(studio):
    main, client, _ = studio
    r = _post(client, "/api/desktop/private-model", HF)   # sans outils : très bien pour Privé
    assert r.status_code == 200 and main.router.private_model == HF
    assert main.memory.kv_get("private_model") == HF
    assert main.router.mode_available(Mode.PRIVE)
    main.router.mode = Mode.PRIVE
    r = _post(client, "/api/desktop/private-model", "")
    assert r.status_code == 200 and main.router.private_override == ""
    if not main.settings.desktop.private_model:
        assert main.router.mode == Mode.AUTO               # plus de modèle Privé : retour en Auto
    assert _post(client, "/api/desktop/private-model", "inconnu:1b").status_code == 400


def test_liste_des_modeles_pour_le_studio(studio):
    main, client, _ = studio
    main.router.private_override = HF
    data = client.get("/api/desktop/models").json()
    assert data["known"] and [m["name"] for m in data["models"]] == [HF, "gemma4:26b"]
    assert data["private_model"] == HF and data["private_override"] == HF
    assert "config_model" in data and "config_private_model" in data


def test_studio_choix_en_feuille_et_reponse_gemini_en_direct():
    from pathlib import Path

    studio_dir = Path(__file__).resolve().parents[1] / "livekit_app" / "components" / "studio"
    from tests.conftest import studio_source

    studio = studio_source()
    picker = (studio_dir / "DesktopModels.tsx").read_text(encoding="utf-8")
    # Plus de <select> natif (il coupe les longs noms) : lignes « Modèle de Nova » et « Modèle Privé » en feuille.
    assert "<select" not in picker and "desk.models.map" not in studio
    assert "<DesktopModelRows" in studio
    assert "/backend/api/desktop/private-model" in picker and "/backend/api/desktop/models" in picker
    assert "[overflow-wrap:anywhere]" in picker and "truncate" not in picker
    # Gemini : la réponse du Studio repart de zéro quand le texte passe en note.
    assert "'reply_reset'" in studio and "'reply_set'" in studio
