"""PC à GPU : « allumé » n'est pas « modèle chargé ». États affichés (veille, IA coupée, modèle pas chargé, modèle
en mémoire vidéo), « Libérer la mémoire vidéo » sans mettre le PC en veille, veille automatique seulement quand
Nova a lui-même réveillé le PC (quelqu'un joue peut-être dessus). Aucun vrai réseau : transport httpx simulé."""

import asyncio
from types import SimpleNamespace

import httpx
import pytest
from starlette.testclient import TestClient

from backend import desktop as desktop_mod
from backend import llm
from backend.config import settings
from backend.router import NodeStatus, Router

IP = "100.64.0.9"


def _settings(tmp_path, monkeypatch):
    s = settings.model_copy(deep=True)
    s.desktop.tailscale_ip = IP
    s.desktop.label = "Tour de jeu"
    s.desktop.model = "gemma4:26b"
    s.desktop.power_token_file = str(tmp_path / "jeton")
    (tmp_path / "jeton").write_text("x" * 40, encoding="utf-8")
    monkeypatch.delenv("NOVA_POWER_TOKEN", raising=False)
    s.router.auto_sleep_idle_s = 0
    s.router.heavy_task_min_s = 1
    return s


class FakePc:
    """Le PC vu du réseau : agent d'alimentation (/health, /sleep) et Ollama (/api/tags, /api/ps, /api/generate)."""

    def __init__(self, windows=True, ollama=True, loaded=()):
        self.windows, self.ollama, self.loaded = windows, ollama, list(loaded)
        self.calls: list[tuple[str, str, bytes]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, request.url.path, request.content))
        if request.url.host != IP:
            raise httpx.ConnectError("hors du PC")
        if request.url.port == 8421:
            if not self.windows:
                raise httpx.ConnectTimeout("veille")
            if request.url.path == "/health":
                return httpx.Response(200, json={"ok": True})
            if request.url.path == "/sleep":
                return httpx.Response(200, json={"sleeping": True})
        if not (self.windows and self.ollama):
            raise httpx.ConnectError("ollama muet")
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "gemma4:26b"}]})
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [
                {"name": n, "model": n, "size_vram": v} for n, v in self.loaded]})
        if request.url.path == "/api/generate":
            import json
            body = json.loads(request.content)
            if body.get("keep_alive") == 0:
                self.loaded = [m for m in self.loaded if m[0] != body["model"]]
            return httpx.Response(200, json={"done": True, "done_reason": "unload"})
        return httpx.Response(404)


@pytest.fixture
def pc(monkeypatch):
    fake = FakePc()
    monkeypatch.setattr(llm, "_client", httpx.AsyncClient(transport=httpx.MockTransport(fake.handler)))
    yield fake
    monkeypatch.setattr(llm, "_client", None)


def _router(tmp_path, monkeypatch, events=None):
    async def broadcast(event):
        if events is not None:
            events.append(event)
    return Router(_settings(tmp_path, monkeypatch), broadcast)


@pytest.mark.parametrize("windows,ollama,loaded,state,power_on,model_loaded", [
    (False, False, [], "asleep", False, False),
    (True, False, [], "no_ollama", True, False),
    (True, True, [], "ready", True, False),
    (True, True, [("qwen3:8b", 6 * 10**9)], "ready", True, False),
    (True, True, [("gemma4:26b", 18 * 10**9)], "loaded", True, True),
])
def test_etats_du_pc(pc, tmp_path, monkeypatch, windows, ollama, loaded, state, power_on, model_loaded):
    pc.windows, pc.ollama, pc.loaded = windows, ollama, loaded
    router = _router(tmp_path, monkeypatch)
    node = asyncio.run(router.status_payload(force=True))["nodes"]["desktop"]
    assert (node["state"], node["power_on"], node["model_loaded"]) == (state, power_on, model_loaded)
    assert node["online"] is ollama           # le routage ne regarde toujours qu'Ollama
    assert node["loaded_models"] == [{"name": n, "vram_bytes": v} for n, v in loaded]
    # Agent d'alimentation sondé seulement quand Ollama se tait ; /api/ps seulement quand il répond
    paths = [p for _m, p, _b in pc.calls]
    assert ("/health" in paths) is (not ollama)
    assert ("/api/ps" in paths) is ollama


def test_sondages_en_cache(pc, tmp_path, monkeypatch):
    pc.ollama = False
    router = _router(tmp_path, monkeypatch)
    for _ in range(3):
        asyncio.run(router.status_payload())
    assert [p for _m, p, _b in pc.calls].count("/health") == 1


def test_pc_non_configure_sans_sondage(pc, tmp_path, monkeypatch):
    router = _router(tmp_path, monkeypatch)
    router.s.desktop.tailscale_ip = ""
    node = asyncio.run(router.status_payload(force=True))["nodes"]["desktop"]
    assert node["state"] == "unconfigured" and not any(p == "/health" for _m, p, _b in pc.calls)


def test_liberer_la_memoire_video_sans_veille(pc, tmp_path, monkeypatch):
    pc.loaded = [("gemma4:26b", 18 * 10**9), ("qwen3:8b", 6 * 10**9)]
    events: list[dict] = []
    router = _router(tmp_path, monkeypatch, events)
    power = desktop_mod.DesktopPower(router)
    result = asyncio.run(power.unload())
    assert result == {"ok": True, "unloaded": ["gemma4:26b", "qwen3:8b"]}
    unloads = [b for m, p, b in pc.calls if p == "/api/generate"]
    assert all(b'"keep_alive":0' in b.replace(b" ", b"") for b in unloads) and len(unloads) == 2
    assert not any(p == "/sleep" for _m, p, _b in pc.calls)
    status = [e for e in events if e.get("type") == "status"][-1]["nodes"]["desktop"]
    assert status["state"] == "ready" and status["power_on"] and status["loaded_models"] == []


def test_liberer_refuse_pendant_une_reponse(pc, tmp_path, monkeypatch):
    pc.loaded = [("gemma4:26b", 1)]
    router = _router(tmp_path, monkeypatch)
    router._desktop_active = 1
    result = asyncio.run(desktop_mod.DesktopPower(router).unload())
    assert result["busy"] and not any(p == "/api/generate" for _m, p, _b in pc.calls)


def test_veille_manuelle_garde_force_et_affiche_en_veille(pc, tmp_path, monkeypatch):
    router = _router(tmp_path, monkeypatch)
    router.desktop_woken_by_nova = True
    result = asyncio.run(desktop_mod.DesktopPower(router).sleep(force=True))
    assert result["ok"]
    sleep_body = next(b for _m, p, b in pc.calls if p == "/sleep")
    assert b"true" in sleep_body
    assert router.desktop_woken_by_nova is False
    pc.windows = False
    node = asyncio.run(router.status_payload())["nodes"]["desktop"]
    assert node["state"] == "asleep" and not node["power_on"]


def test_route_liberer_gardee_par_x_nova(monkeypatch):
    from backend import main

    calls = []

    async def fake_unload(model=None):
        calls.append(model)
        return {"ok": True, "unloaded": [model or "tout"]}
    monkeypatch.setattr(main.desktop, "unload", fake_unload)
    native = TestClient(main.app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    assert native.post("/api/desktop/unload").status_code == 403
    assert native.post("/api/desktop/unload", content="model=x",
                       headers={"Content-Type": "text/plain"}).status_code == 403
    r = native.post("/api/desktop/unload", json={}, headers={"X-Nova": "1"})
    assert r.status_code == 200 and r.json()["ok"] and calls == [None]
    native.post("/api/desktop/unload", json={"model": "gemma4:26b"}, headers={"X-Nova": "1"})
    assert calls[-1] == "gemma4:26b"


# ---------------------------------------------------------------- veille automatique


def _auto_sleep_router(tmp_path, monkeypatch):
    router = _router(tmp_path, monkeypatch)
    router.auto_sleep = True
    slept = []

    async def cb():
        slept.append(True)
    router.sleep_callback = cb
    return router, slept


def test_pas_de_veille_auto_si_le_pc_tournait_deja(tmp_path, monkeypatch):
    router, slept = _auto_sleep_router(tmp_path, monkeypatch)

    async def go():
        router._desktop_begin()
        router._desktop_end(60)
        await asyncio.sleep(0.05)
    asyncio.run(go())
    assert router._sleep_task is None and slept == []


def test_veille_auto_apres_un_reveil_de_nova(tmp_path, monkeypatch):
    router, slept = _auto_sleep_router(tmp_path, monkeypatch)
    router.desktop_woken_by_nova = True

    async def go():
        router._desktop_begin()
        router._desktop_end(60)
        await router._sleep_task
    asyncio.run(go())
    assert slept == [True]


def test_veille_auto_annulee_si_le_pc_est_vu_endormi_entre_temps(pc, tmp_path, monkeypatch):
    """Le PC s'est endormi (ou a été éteint à la main) puis rallumé par quelqu'un : plus « allumé par Nova »."""
    pc.windows = False
    router, _slept = _auto_sleep_router(tmp_path, monkeypatch)
    router.desktop_woken_by_nova = True
    asyncio.run(router.status_payload(force=True))
    assert router.desktop_woken_by_nova is False


def test_veille_auto_apres_un_allumage_depuis_le_studio(tmp_path, monkeypatch):
    """PC allumé depuis le Studio ou par « réveille le PC » puis servi : il se rendort seul comme après une tâche."""
    router, power, _ = _waking(tmp_path, monkeypatch, was_on=False)
    assert asyncio.run(power.wake(warmup=False))["ok"]
    slept = []

    async def sleep_cb():
        slept.append(True)
    router.sleep_callback = sleep_cb
    router.auto_sleep = True
    monkeypatch.setattr(router.s.router, "auto_sleep_idle_s", 0)

    async def broadcast(_e):
        return None
    monkeypatch.setattr(router, "broadcast", broadcast)

    async def go():
        router._desktop_begin()
        router._desktop_end(10_000)
        await router._sleep_task
    asyncio.run(go())
    assert slept == [True]


def _waking(tmp_path, monkeypatch, *, was_on):
    router = _router(tmp_path, monkeypatch)
    router.s.desktop.wol.mac_address = "aa:bb:cc:dd:ee:ff"
    router.s.desktop.wol.poll_interval_s = 0
    router.s.desktop.wol.boot_timeout_s = 5
    checks = iter([False, False, True])

    async def check(_node, force=False):
        return NodeStatus(online=next(checks, True))

    async def alive(force=False):
        return was_on

    async def status_payload(force=False):
        return {"type": "status"}

    async def no_progress(_event):
        return None
    warmups = []

    async def warmup(engine):
        warmups.append(engine.model)
        return 1.0
    monkeypatch.setattr(router, "check", check)
    monkeypatch.setattr(router, "power_agent_alive", alive)
    monkeypatch.setattr(router, "status_payload", status_payload)
    monkeypatch.setattr(desktop_mod, "report_progress", no_progress)
    monkeypatch.setattr(desktop_mod, "send_local", lambda *a: ["255.255.255.255"])
    monkeypatch.setattr(desktop_mod.llm, "warmup", warmup)
    return router, desktop_mod.DesktopPower(router), warmups


def test_reveil_depuis_la_veille_note_nova(tmp_path, monkeypatch):
    """Réveil pour une tâche (préchauffage, ou outil wake_desktop_pc) : le PC est noté allumé par Nova."""
    router, power, warmups = _waking(tmp_path, monkeypatch, was_on=False)
    result = asyncio.run(power.wake(warmup=True))
    assert result["ok"] and router.desktop_woken_by_nova is True and warmups == ["gemma4:26b"]
    router, power, warmups = _waking(tmp_path, monkeypatch, was_on=False)
    result = asyncio.run(power.wake(warmup=False, for_task=True))
    assert result["ok"] and router.desktop_woken_by_nova is True and warmups == []
    assert router.desktop_woken_for_task is True


def test_allumage_a_la_main_pas_pour_une_tache(tmp_path, monkeypatch):
    """Interrupteur du Studio ou « allume le PC » (warmup=False) : allumé par Nova (veille automatique, extinction
    sans confirmation), mais pour jouer peut-être : Auto ne charge pas son modèle."""
    router, power, warmups = _waking(tmp_path, monkeypatch, was_on=False)
    result = asyncio.run(power.wake(warmup=False))
    assert result["ok"] and router.desktop_woken_by_nova is True and warmups == []
    assert router.desktop_woken_for_task is False


def test_reveil_pour_une_tache_charge_le_modele(tmp_path, monkeypatch):
    _router, power, warmups = _waking(tmp_path, monkeypatch, was_on=False)
    result = asyncio.run(power.wake(warmup=True))
    assert result["ok"] and warmups == ["gemma4:26b"]


def test_pc_deja_allume_sans_ollama_pas_note_nova(tmp_path, monkeypatch):
    router, power, _ = _waking(tmp_path, monkeypatch, was_on=True)
    result = asyncio.run(power.wake(warmup=False))
    assert result["ok"] and router.desktop_woken_by_nova is False


def test_interrupteur_et_phrase_allument_sans_charger(monkeypatch):
    """L'interrupteur du Studio (/api/desktop/wake) et « allume le PC » : le PC seul, pas le modèle."""
    from backend import agent, main

    seen = []

    async def wake(warmup=True):
        seen.append(warmup)
        return {"ok": True, "already_online": True}
    monkeypatch.setattr(main.desktop, "wake", wake)

    async def no_broadcast(_e):
        return None
    monkeypatch.setattr(main, "_broadcast_all", no_broadcast)
    asyncio.run(main._wake_and_report())

    power = SimpleNamespace(s=SimpleNamespace(label="Tour de jeu"),
                            router=SimpleNamespace(broadcast=no_broadcast), wake=wake)
    asyncio.run(agent._wake_and_report(power))
    assert seen == [False, False]
