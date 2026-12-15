"""Backend : notes partagées, retrait d'un appareil, voix, push, assistant, mémoire, applications, modèles."""

import asyncio
import json
import os
import stat
import sys
import types

import httpx
import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend import apps_memory, devices, hardware, llm, oskit, push, services, setup, voice
from backend.config import load_settings, settings
from backend.memory import MemoryStore
from backend.spoken import MODE_SWITCH, NO, approves, plain


def _paired() -> dict[str, str]:
    """En-têtes d'un appareil appairé : codes, clés, appareils et configuration lui sont réservés."""
    token, _ = devices.register("Studio de test", "browser")
    return {"X-Nova": "1", "Authorization": f"Bearer {token}"}

LOCAL = ("127.0.0.1", 50000)


@pytest.fixture
def native():
    from backend.main import app

    return TestClient(app, client=LOCAL, base_url="http://127.0.0.1:8420")


# ---------------------------------------------------------------- notes partagées
def test_deux_notes_de_meme_titre_dans_la_minute(native):
    a = native.post("/api/memory/note", json={"title": "Même", "text": "PREMIERE"}).json()["path"]
    b = native.post("/api/memory/note", json={"title": "Même", "text": "SECONDE"}).json()["path"]
    assert a != b
    assert "PREMIERE" in (settings.memory_path / a).read_text(encoding="utf-8")
    assert "SECONDE" in (settings.memory_path / b).read_text(encoding="utf-8")


def test_note_partagee_cherchable_tout_de_suite(native, monkeypatch):
    """La note est indexée juste après le partage, pas à la passe des 5 minutes."""
    from backend import alerts, main

    scheduled: list = []
    monkeypatch.setattr(alerts, "schedule", lambda coro: (scheduled.append(coro), coro.close()))
    r = native.post("/api/memory/note", json={"title": "Portail", "text": "Le code est ZQX4512B."})
    assert r.status_code == 200 and len(scheduled) == 1
    assert scheduled[0].cr_code is main.memory.reindex.__func__.__code__
    (settings.memory_path / r.json()["path"]).unlink()


# ---------------------------------------------------------------- retrait d'un appareil
def _coupe(ws) -> bool:
    """Vrai si le serveur ferme le socket au lieu d'appliquer la demande (un « pong » prouverait le contraire)."""
    ws.send_json({"type": "set_permission", "permission_mode": "unrestricted"})
    ws.send_json({"type": "ping"})
    try:
        while ws.receive_json().get("type") != "pong":
            pass
    except WebSocketDisconnect:
        return True
    return False


def test_appareil_retire_perd_son_websocket(native):
    from backend.main import agent, app

    token, device = devices.register("Ordinateur perdu", "browser")
    before = agent.permission_mode
    phone = TestClient(app, client=("100.64.1.2", 50000))
    with phone.websocket_connect(f"/ws?token={token}") as ws:
        ws.receive_json()   # statut
        assert native.delete(f"/api/devices/{device['id']}", headers=_paired()).status_code == 200
        assert _coupe(ws)
    assert agent.permission_mode == before


def test_appareil_retire_hors_du_processus_ne_valide_plus_rien():
    from backend.main import agent, app

    token, device = devices.register("Client volé", "browser")
    before = agent.permission_mode
    phone = TestClient(app, client=("100.64.1.2", 50000))
    with phone.websocket_connect(f"/ws?token={token}") as ws:
        ws.receive_json()
        devices.revoke(device["id"])   # devices.json réécrit sans passer par la route
        assert _coupe(ws)
    assert agent.permission_mode == before


def test_appareil_retire_pendant_l_ouverture_du_websocket(native, monkeypatch):
    """Retrait tombé entre la vérification du jeton et l'inscription du socket : rien ne passe."""
    from backend import main

    token, device = devices.register("Client volé", "browser")
    add = main.hub.add

    async def add_then_revoke(ws):
        await add(ws)
        devices.revoke(device["id"])   # DELETE /api/devices/{id} arrivé pendant l'ouverture

    monkeypatch.setattr(main.hub, "add", add_then_revoke)
    phone = TestClient(main.app, client=("100.64.1.2", 50000))
    with phone.websocket_connect(f"/ws?token={token}") as ws:
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()   # ni statut, ni demande de validation en attente
    assert main.hub.count == 0 and not main._device_conns.get(device["id"])


def test_appareil_retire_avant_la_route_sse(monkeypatch):
    """Le middleware a vu le jeton, l'appareil est retiré avant que la route lise son id : 401."""
    from backend import main

    token, _device = devices.register("Client volé", "browser")
    verify = devices.verify

    def verify_then_revoked(tok):
        f = sys._getframe(1)
        while f is not None:
            if f.f_code.co_name == "sse_events":
                return None
            f = f.f_back
        return verify(tok)

    monkeypatch.setattr(devices, "verify", verify_then_revoked)
    phone = TestClient(main.app, client=("100.64.1.2", 50000))
    r = phone.get("/api/events", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401
    assert not main._sse_subscribers


def test_connexion_sans_appareil_reverifiee():
    from backend import main

    token, device = devices.register("Client volé", "browser")
    conn = types.SimpleNamespace(headers={"authorization": f"Bearer {token}"}, cookies={}, query_params={},
                                 client=types.SimpleNamespace(host="100.64.1.2"),
                                 url=types.SimpleNamespace(path="/api/events"))
    assert main._still_authorized(conn, device["id"])
    devices.revoke(device["id"])
    assert not main._still_authorized(conn, None) and not main._still_authorized(conn, device["id"])


def test_retrait_coupe_le_flux_sse():
    from backend import main

    queue: asyncio.Queue = asyncio.Queue(maxsize=2)
    main._sse_subscribers.add(queue)
    main._device_conns.setdefault("abc", set()).add(queue)
    asyncio.run(main._drop_device_connections("abc"))
    assert queue not in main._sse_subscribers and "abc" not in main._device_conns
    assert queue.get_nowait()["type"] == "_revoked"


# ---------------------------------------------------------------- voix
@pytest.mark.parametrize("said", ["Oui.", "ok", "Oui, vas-y.", "d'accord, merci", "Je confirme.", "oui oui",
                                  "Ouais vas-y", "D’accord", "c'est bon"])
def test_accord_a_la_voix(said):
    assert approves(plain(said))


@pytest.mark.parametrize("said", ["Ok, non.", "ok stop", "oui non attends", "ok ne supprime pas",
                                  "C'est bon, laisse tomber", "je confirme pas", "autorise rien", "ouais non",
                                  "vas-y pas", "OK, mais pas celui-là", "ok annule", "Non"])
def test_refus_a_la_voix(said):
    assert not approves(plain(said))


@pytest.mark.parametrize("said", ["Ok, non.", "ok stop", "oui non attends", "C'est bon, laisse tomber", "Non"])
def test_refus_reconnu(said):
    assert NO.match(plain(said))


@pytest.mark.parametrize("said, mode", [("Passe en mode PC fixe.", "pc fixe"), ("passe sur mac", "mac"),
                                        ("Bascule sur Gemini, s'il te plaît.", "gemini"),
                                        ("Mets-toi en mode automatique", "automatique")])
def test_changement_de_mode(said, mode):
    assert MODE_SWITCH.search(plain(said)).group(1) == mode


@pytest.mark.parametrize("said", ["Le courant passe sur pc portable ?", "Passe sur Claude et dis-moi l'heure",
                                  "Elle passe en automatique la boîte de vitesse ?"])
def test_phrase_ordinaire_ne_change_pas_de_mode(said):
    assert MODE_SWITCH.search(plain(said)) is None


def test_sonde_cuda_prend_les_bandes_du_modele(monkeypatch):
    np = pytest.importorskip("numpy")

    class Model:
        n_mels = 128

        def encode(self, view):
            assert view.shape == (1, 128, 3000), view.shape

    class Whisper:
        def __init__(self, *a, **k):
            self.model = Model()

    fw = types.ModuleType("faster_whisper")
    fw.WhisperModel = Whisper
    c2 = types.ModuleType("ctranslate2")
    c2.StorageView = types.SimpleNamespace(from_array=lambda a: a)
    monkeypatch.setitem(sys.modules, "faster_whisper", fw)
    monkeypatch.setitem(sys.modules, "ctranslate2", c2)
    exec(voice._CUDA_PROBE, {"np": np})


# ---------------------------------------------------------------- push
@pytest.fixture
def subs(monkeypatch, tmp_path):
    monkeypatch.setattr(push, "_subs_path", lambda: tmp_path / "subs.json")
    return tmp_path / "subs.json"


def _sub(endpoint, device_id="absent"):
    s = {"endpoint": endpoint, "keys": {"p256dh": "x", "auth": "y"}}
    if device_id != "absent":
        s["device_id"] = device_id
    return s


def test_push_refuse_n_est_pas_compte_comme_envoye(subs, monkeypatch):
    push._save([_sub("https://push/a", None), _sub("https://push/b", None), _sub("https://push/c", None)])
    verdicts = {"https://push/a": "ok", "https://push/b": "fail", "https://push/c": "dead"}
    monkeypatch.setattr(push, "_send_one", lambda s, payload: verdicts[s["endpoint"]])
    assert asyncio.run(push.send_all("Nova", "test")) == 1
    assert [s["endpoint"] for s in push._load()] == ["https://push/a", "https://push/b"]


def test_push_titre_tres_long(subs, monkeypatch):
    push._save([_sub("https://push/a", None)])
    sent = []
    monkeypatch.setattr(push, "_send_one", lambda s, payload: sent.append(payload) or "ok")
    asyncio.run(push.send_all("é" * 5000, "é" * 5000 + "\n" * 3000, todo_id=1, badge=3))
    assert len(sent[0].encode("utf-8")) <= push._MAX_PAYLOAD
    assert json.loads(sent[0])["todo_id"] == 1


def test_appareil_retire_ne_recoit_plus_de_push(subs, monkeypatch):
    _, keep = devices.register("Téléphone gardé", "browser")
    _, lost = devices.register("Téléphone perdu", "browser")
    push.subscribe(_sub("https://push/garde"), "a", keep["id"])
    push.subscribe(_sub("https://push/perdu"), "b", lost["id"])
    push.subscribe(_sub("https://push/local"), "c", None)
    sent = []
    monkeypatch.setattr(push, "_send_one", lambda s, payload: sent.append(s["endpoint"]) or "ok")
    devices.revoke(lost["id"])   # retrait hors de la route : le filet de send_all l'écarte quand même
    asyncio.run(push.send_all("Rappel", "x"))
    assert sorted(sent) == ["https://push/garde", "https://push/local"]
    assert push.forget_device(lost["id"]) == 1
    assert {s["endpoint"] for s in push._load()} == {"https://push/garde", "https://push/local"}


def test_retrait_garde_les_abonnements_d_avant_le_rattachement(subs):
    """Un abonnement sans « device_id » (pris avant cette version) ne dit pas à qui il est : il reste."""
    push._save([_sub("https://push/ancien"), _sub("https://push/perdu", "dev-perdu"),
                _sub("https://push/garde", "dev-garde")])
    assert push.forget_device("dev-perdu") == 1
    assert {s["endpoint"] for s in push._load()} == {"https://push/ancien", "https://push/garde"}


def test_route_de_retrait_efface_les_abonnements(subs, native):
    token, device = devices.register("Téléphone", "browser")
    phone = TestClient(native.app, client=("100.64.1.2", 50000))
    r = phone.post("/api/push/subscribe", json={"subscription": _sub("https://push/t"), "label": "t"},
                   headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200 and push._load()[0]["device_id"] == device["id"]
    assert native.delete(f"/api/devices/{device['id']}", headers=_paired()).status_code == 200
    assert push._load() == []


# ---------------------------------------------------------------- fichiers privés
@pytest.mark.skipif(os.name == "nt", reason="droits Unix (chmod 600/700) : sans effet sous Windows")
def test_jeton_local_et_dossier_de_donnees_prives(tmp_path, monkeypatch):
    data = tmp_path / "neuf"
    local = tmp_path / "local.yaml"
    local.write_text(f"data_dir: {data}\nmemory_dir: {tmp_path / 'mem'}\n", encoding="utf-8")
    s = load_settings(local=local)
    assert stat.S_IMODE(s.data_path.stat().st_mode) == 0o700
    monkeypatch.setattr(devices, "_app_token_path", lambda: data / "app_token")
    devices.ensure_app_token()
    assert stat.S_IMODE((data / "app_token").stat().st_mode) == 0o600


# ---------------------------------------------------------------- assistant
def test_assistant_suit_le_mode_qui_tourne():
    body = setup.SetupBody(ai="cloud")
    assert setup.build_local(body, "gemini")["router"]["default_mode"] == "gemini"
    assert setup.build_local(body, "mac_only")["router"]["default_mode"] == "claude"
    pc_off = setup.SetupBody(ai="both", desktop=setup.SetupDesktop(enabled=False))
    assert setup.build_local(pc_off, "pc_fixe")["router"]["default_mode"] == "auto"


def test_assistant_remplace_le_mode_memorise(native, monkeypatch, tmp_path):
    from backend.main import memory, router

    monkeypatch.setattr(setup, "LOCAL_CONFIG_PATH", tmp_path / "config.local.yaml")
    monkeypatch.setattr(setup, "schedule_restart", lambda *a, **k: None)
    monkeypatch.setattr(router, "mode", router.mode)   # rendu tel quel après le test
    previous = memory.kv_get("mode")
    try:
        assert native.post("/api/mode", json={"mode": "mac_only"}, headers={"X-Nova": "1"}).status_code == 200
        assert native.post("/api/setup", json={"ai": "cloud"}, headers=_paired()).status_code == 200
        assert memory.kv_get("mode") == "claude"
    finally:
        memory.kv_set("mode", previous)


@pytest.mark.parametrize("ip", ["1.2.3.4:99", "http://1.2.3.4", "a b", "evil.com/x#", "100.1.2.3\n  evil: 1"])
def test_adresse_du_pc_invalide(ip):
    with pytest.raises(ValueError):
        setup.build_local(setup.SetupBody(desktop=setup.SetupDesktop(enabled=True, tailscale_ip=ip)))


@pytest.mark.parametrize("ip", ["100.101.102.103", "pc.tailnet.ts.net", "pc-gpu"])
def test_adresse_du_pc_valide(ip):
    out = setup.build_local(setup.SetupBody(desktop=setup.SetupDesktop(enabled=True, tailscale_ip=ip)))
    assert out["desktop"]["tailscale_ip"] == ip


# ---------------------------------------------------------------- mémoire
def test_fichiers_refuses_ne_bloquent_pas_l_indexation(tmp_path, monkeypatch):
    mem = tmp_path / "mem"
    mem.mkdir()
    outside = tmp_path / "dehors.md"
    outside.write_text("secret", encoding="utf-8")
    for i in range(3):
        (mem / f"a{i}_lien.md").symlink_to(outside)
        (mem / f"refuse{i}.md").write_text("refusé", encoding="utf-8")
    for i in range(5):
        (mem / f"note{i}.md").write_text(f"note {i}", encoding="utf-8")
    monkeypatch.setattr(settings, "memory_dir", str(mem))
    monkeypatch.setattr(settings, "memory_mounts", {})

    async def embed(base, model, texts):
        if any("refuse" in t.split("\n", 1)[0] for t in texts):
            raise httpx.HTTPStatusError("500", request=httpx.Request("POST", base),
                                        response=httpx.Response(500))
        return [[1.0, 0.0] for _ in texts]

    monkeypatch.setattr(llm, "embed", embed)
    store = MemoryStore(tmp_path / "t.sqlite3", mem, "http://127.0.0.1:1", "x")
    res = asyncio.run(store.reindex())
    # Texte de tous les fichiers gardé (recherche par mots-clés) ; vecteurs seulement pour ceux acceptés.
    assert res["indexed"] == 8 and res["errors"] == 3 and res["files"] == 8 and res["pending"] == 3
    embedded = {r["path"] for r in store._q("SELECT path FROM chunks WHERE embedding IS NOT NULL")}
    assert embedded == {f"note{i}.md" for i in range(5)}


def test_serveur_d_embeddings_eteint_arrete_la_passe(tmp_path, monkeypatch):
    mem = tmp_path / "mem"
    mem.mkdir()
    for i in range(6):
        (mem / f"n{i}.md").write_text("x", encoding="utf-8")
    monkeypatch.setattr(settings, "memory_dir", str(mem))
    monkeypatch.setattr(settings, "memory_mounts", {})
    calls = []

    async def embed(base, model, texts):
        calls.append(1)
        raise httpx.ConnectError("refusé")

    monkeypatch.setattr(llm, "embed", embed)
    store = MemoryStore(tmp_path / "t.sqlite3", mem, "http://127.0.0.1:1", "x")
    # Un seul appel : le serveur est ensuite en pause, le texte des six notes est gardé sans vecteur.
    res = asyncio.run(store.reindex())
    assert len(calls) == 1 and res["indexed"] == 6 and res["pending"] == 6 and res["embeddings"] is False


# ---------------------------------------------------------------- applications (Linux)
@pytest.mark.skipif(os.name == "nt", reason="processus et utilisateurs Unix")
def test_linux_ne_ferme_ni_la_session_ni_nova(monkeypatch):
    procs = {10: "/usr/bin/gnome-shell", 11: "/usr/bin/Xwayland", 12: "/usr/bin/node", 13: "/usr/lib/firefox/firefox",
             14: "/lib/systemd/systemd", 15: "-bash", 16: "sshd:", 17: "sshd-session:"}
    me = str(os.getuid())

    async def linux_processes():
        return {p: 500.0 for p in procs}, {p: (me, path) for p, path in procs.items()}, 4.0, 0.0

    monkeypatch.setattr(oskit, "IS_MAC", False)
    monkeypatch.setattr(oskit, "IS_WIN", False)
    monkeypatch.setattr(oskit, "IS_LINUX", True)
    monkeypatch.setattr(oskit, "linux_processes", linux_processes)
    monkeypatch.setattr(apps_memory, "_linux_nova", lambda pid: pid == 12)   # interface Next lancée du dépôt
    signals = []
    monkeypatch.setattr(apps_memory, "_signal", lambda *a: signals.append(a), raising=False)
    apps = {a["name"]: a for a in asyncio.run(apps_memory.usage(min_mb=0))["apps"]}
    assert apps["firefox"]["protected"] is None
    for name in ("gnome-shell", "Xwayland", "Nova", "systemd", "-bash", "sshd:", "sshd-session:"):
        assert apps[name]["protected"], name
        assert asyncio.run(apps_memory.quit_app(name))["ok"] is False
    assert "node" not in apps and signals == []


# ---------------------------------------------------------------- matériel, modèles, services
def test_carte_sans_vram_connue_n_est_pas_sans_carte():
    rec = hardware.recommend(16, [{"name": "AMD Radeon", "vram_gb": None, "unified": False}])
    assert rec["model"] == "gemma3:4b"
    assert "Sans carte graphique" not in rec["reason"] and "processeur seul" not in rec["reason"]
    assert "Sans carte graphique" in hardware.recommend(16, [])["reason"]


@pytest.mark.parametrize("name", ["Intel Corporation Alder Lake-P GT2 [Iris Xe Graphics]", "Intel(R) UHD Graphics",
                                  "Microsoft Basic Display Adapter", "AMD Radeon(TM) Graphics",
                                  "Intel(R) Arc(TM) Graphics", "Red Hat, Inc. Virtio 1.0 GPU"])
def test_puce_integree_reste_processeur_seul(name):
    rec = hardware.recommend(16, [{"name": name, "vram_gb": None, "unified": False}])
    assert "processeur seul" in rec["reason"] and "Sans carte graphique" in rec["reason"]


@pytest.mark.parametrize("name", ["NVIDIA Corporation GA102 [GeForce RTX 3090]", "AMD Radeon RX 7900 XTX",
                                  "Advanced Micro Devices, Inc. [AMD/ATI] Navi 31", "Intel(R) Arc(TM) A770 Graphics"])
def test_carte_dediee_sans_vram_connue(name):
    rec = hardware.recommend(16, [{"name": name, "vram_gb": None, "unified": False}])
    assert "processeur seul" not in rec["reason"] and "inconnue" in rec["reason"]


@pytest.mark.parametrize("model", ["gemma4:12b", "qwen3:4b-thinking-2507"])
def test_modele_absent(monkeypatch, model):
    def reply(request):
        return httpx.Response(404, json={"error": f"model '{model}' not found, try pulling it first"})

    async def run():
        monkeypatch.setattr(llm, "_client", httpx.AsyncClient(transport=httpx.MockTransport(reply)))
        engine = llm.Engine("mac", "Mac", "http://ollama", model, 2048, think=False)
        try:
            async for _ in llm.stream_chat(engine, [{"role": "user", "content": "x"}]):
                pass
        finally:
            await llm.close()

    with pytest.raises(llm.ModelMissingError, match=f"ollama pull {model}"):
        asyncio.run(run())


def test_services_sans_gestionnaire_etat_inconnu(monkeypatch):
    monkeypatch.setattr(oskit, "service_manager", lambda: (None, "systemd absent (conteneur ?)"))
    state = asyncio.run(services.group_status())
    assert state["studio"]["running"] is None and state["studio"]["manageable"] is False


# ---------------------------------------------------------------- passe 2 : demandes des autres lots
def test_commande_de_connexion_claude(monkeypatch):
    monkeypatch.setattr(setup.os, "name", "posix")   # forme du shell Unix d'abord, PowerShell ensuite
    monkeypatch.setattr(settings.claude, "config_dir", "~/a b")
    cmd = setup._claude_login_command()
    assert "~" not in cmd and cmd.endswith(" claude") and "/login" not in cmd
    assert cmd.startswith("CLAUDE_CONFIG_DIR='") and "a b'" in cmd
    monkeypatch.setattr(settings.claude, "config_dir", "  ")
    assert setup._claude_login_command() == "claude"
    monkeypatch.setattr(settings.claude, "config_dir", "C:/Nova/l'ami $HOME")
    monkeypatch.setattr(setup.os, "name", "nt")
    cmd = setup._claude_login_command()
    assert cmd.startswith("$env:CLAUDE_CONFIG_DIR='") and "l''ami" in cmd and cmd.endswith("'; claude")
    monkeypatch.undo()
    assert setup.state()["claude_login"] == setup._claude_login_command()


def test_commande_locale_sans_jeton_ne_change_pas_la_politique(native):
    from backend.main import agent

    before = agent.permission_mode
    r = native.post("/api/permission", json={"permission_mode": "unrestricted"})
    assert r.status_code == 403 and agent.permission_mode == before
    assert native.post("/api/confirm/inconnu", json={"approved": True}).status_code == 403
    token = devices.ensure_app_token()
    ok = native.post("/api/permission", json={"permission_mode": before}, headers={"Authorization": f"Bearer {token}"})
    assert ok.status_code == 200 and agent.permission_mode == before


def test_websocket_local_sans_jeton_ne_change_pas_la_politique(native, monkeypatch):
    from backend import main
    from backend.main import agent

    # Le client de test du WebSocket ne vient pas de 127.0.0.1 : il est déclaré client natif ici.
    monkeypatch.setattr(main, "_native_local", lambda conn: True)
    before = agent.permission_mode
    with native.websocket_connect("/ws") as ws:
        ws.send_json({"type": "set_permission", "permission_mode": "unrestricted"})
        ws.send_json({"type": "ping"})
        seen = []
        while (event := ws.receive_json()).get("type") != "pong":
            seen.append(event)
    assert agent.permission_mode == before
    assert any(e.get("type") == "error" and "appairé" in e.get("text", "") for e in seen)


def test_mise_a_jour_refusee_pendant_un_tour(native, monkeypatch):
    from backend import main, openai_api, updater

    monkeypatch.setattr(updater, "supported", lambda: (True, ""))
    monkeypatch.setattr(updater, "dirty", lambda: False)
    monkeypatch.setattr(updater.subprocess, "Popen", lambda *a, **k: pytest.fail("mise à jour lancée"))
    monkeypatch.setattr(openai_api, "_voice_seen", 0.0)   # pas d'appel vocal laissé par un autre test
    monkeypatch.setitem(main.agent.activity, "conv-test", {"label": "Claude : je travaille"})
    r = native.post("/api/update", headers={"X-Nova": "1"})
    assert r.status_code == 409 and "travaille encore : 1 tâche" in r.json()["detail"]


def test_tableau_perime_signale(native, monkeypatch):
    from urllib.parse import unquote

    from backend import main

    monkeypatch.setattr(settings.work, "github_repo", "moi/depot")
    monkeypatch.setattr(main.work, "ticket_board", lambda: asyncio.sleep(0, result=[]))
    monkeypatch.setattr(main.work, "board_stale", (1_700_000_000.5, "quota épuisé"))
    r = native.get("/api/tickets/board")
    assert r.status_code == 200
    assert unquote(r.headers["x-nova-stale-error"]) == "GitHub : quota épuisé"
    assert r.headers["x-nova-stale-at"] == "1700000000500"
    monkeypatch.setattr(main.work, "board_stale", None)
    assert "x-nova-stale-error" not in native.get("/api/tickets/board").headers


def test_fermeture_de_la_base_vide_le_wal(tmp_path):
    db = tmp_path / "nova.sqlite3"
    store = MemoryStore(db, tmp_path / "mem", "http://127.0.0.1:9", "x")
    store.kv_set("cle", "valeur")
    store.close()
    assert not (tmp_path / "nova.sqlite3-wal").exists() or (tmp_path / "nova.sqlite3-wal").stat().st_size == 0
    assert MemoryStore(db, tmp_path / "mem", "http://127.0.0.1:9", "x").kv_get("cle") == "valeur"


def test_commandes_push_en_ligne_de_commande(subs, capsys):
    push.subscribe(_sub("https://push.example/a"), label="Téléphone perdu")
    push.subscribe(_sub("https://push.example/b"), label="Tablette")
    assert devices._main(["devices", "push"]) == 0
    assert "Téléphone perdu" in capsys.readouterr().out
    assert devices._main(["devices", "push-off", "9"]) == 2
    assert devices._main(["devices", "push-off", "1"]) == 0
    assert [s["label"] for s in push.devices()] == ["Tablette"]


def test_prechauffage_exige_json_ou_x_nova(native, monkeypatch):
    """Un formulaire forgé sans corps ne lance pas le préchargement de Whisper et Kokoro."""
    from backend import main

    calls = []

    async def _preload():
        calls.append("voix")

    async def _prime(*a, **k):
        calls.append(k.get("greeting"))

    monkeypatch.setattr(main.voice, "preload", _preload)
    monkeypatch.setattr(main.agent, "prime", _prime)
    assert native.post("/v1/prime").status_code == 403
    assert native.post("/v1/prime", content=b"a=1",
                       headers={"content-type": "application/x-www-form-urlencoded"}).status_code == 403
    assert calls == []
    assert native.post("/v1/prime", json={"greeting": "Salut"}).status_code == 200
    assert calls == ["voix", "Salut"]
