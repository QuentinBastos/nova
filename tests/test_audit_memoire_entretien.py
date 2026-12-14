"""Audit mémoire, entretien et assistant : recherche sans embeddings, panne du serveur d'embeddings, index vu
par un autre processus, changement de modèle, sauvegarde ratée, assistant relancé, interrupteurs, fermeture
d'applications sous Windows. Tout se passe dans des dossiers temporaires."""

import asyncio
import logging
import os
import sqlite3

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend import apps_memory, llm, maintenance, oskit, setup
from backend.config import settings
from backend.memory import CHUNK_CHARS, MemoryStore, chunk_text, normalize


@pytest.fixture
def native():
    from backend.main import app

    return TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")


def _paired() -> dict[str, str]:
    """En-têtes d'un appareil appairé : codes, clés, appareils et configuration lui sont réservés."""
    from backend import devices

    token, _ = devices.register("Studio de test", "browser")
    return {"X-Nova": "1", "Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------- mémoire
@pytest.fixture
def mem(tmp_path, monkeypatch):
    folder = tmp_path / "mem"
    folder.mkdir()
    monkeypatch.setattr(settings, "memory_dir", str(folder))
    monkeypatch.setattr(settings, "memory_mounts", {})
    return folder


class FakeEmbed:
    """Serveur d'embeddings simulé : éteint (ConnectError), ou des vecteurs de dimension `dim`."""

    def __init__(self, dim=2, down=False):
        self.dim, self.down, self.calls = dim, down, 0

    async def __call__(self, base, model, texts):
        self.calls += 1
        if self.down:
            raise httpx.ConnectError("refusé")
        return [[1.0] + [0.0] * (self.dim - 1) for _ in texts]


def test_recherche_par_mots_cles_sans_embeddings(tmp_path, mem, monkeypatch):
    (mem / "voyage.md").write_text("Réservation de l'Hôtel à Évian pour l'été", encoding="utf-8")
    (mem / "courses.md").write_text("Acheter du pain et des pommes", encoding="utf-8")
    (mem / "100%_sur.md").write_text("cent pour cent", encoding="utf-8")
    monkeypatch.setattr(llm, "embed", FakeEmbed(down=True))
    store = MemoryStore(tmp_path / "t.sqlite3", mem, "http://127.0.0.1:1", "x")
    asyncio.run(store.reindex())
    # Texte gardé sans vecteur : la recherche sémantique ne rend rien, les mots-clés trouvent.
    assert asyncio.run(store.search("hotel")) == []
    hits = store.keyword_search("hotel EVIAN")
    assert [h["path"] for h in hits] == ["voyage.md"] and hits[0]["matches"] == "2/2"
    # Mots en désordre, sans accents ni casse ; les petits mots (« de », « l ») sont ignorés.
    assert store.keyword_search("ete de evian")[0]["path"] == "voyage.md"
    # Tous les mots d'abord, puis ceux qui n'en ont qu'une partie.
    ordre = [h["path"] for h in store.keyword_search("pommes evian hotel")]
    assert ordre == ["voyage.md", "courses.md"]
    # % et _ sont des caractères comme les autres.
    assert [h["path"] for h in store.keyword_search("100%_")] == ["100%_sur.md"]
    assert store.keyword_search("zzz introuvable") == []


def test_vecteurs_calcules_au_retour_du_serveur(tmp_path, mem, monkeypatch):
    (mem / "a.md").write_text("alpha", encoding="utf-8")
    fake = FakeEmbed(down=True)
    monkeypatch.setattr(llm, "embed", fake)
    store = MemoryStore(tmp_path / "t.sqlite3", mem, "http://127.0.0.1:1", "x")
    assert asyncio.run(store.reindex())["pending"] == 1
    fake.down = False
    store._embed_retry_at = 0.0   # pause écoulée
    res = asyncio.run(store.reindex())
    assert res["pending"] == 0 and res["embeddings"] is True and res["indexed"] == 0
    assert asyncio.run(store.search("alpha"))[0]["path"] == "a.md"


def test_panne_d_embeddings_signalee_une_fois(tmp_path, mem, monkeypatch, caplog):
    (mem / "a.md").write_text("alpha", encoding="utf-8")
    monkeypatch.setattr(llm, "embed", FakeEmbed())
    store = MemoryStore(tmp_path / "t.sqlite3", mem, "http://127.0.0.1:1", "x")
    asyncio.run(store.reindex())
    fake = FakeEmbed(down=True)
    monkeypatch.setattr(llm, "embed", fake)
    with caplog.at_level(logging.INFO, logger="nova.memory"):
        for _ in range(5):
            assert asyncio.run(store.search("alpha")) == []
        (mem / "b.md").write_text("beta", encoding="utf-8")
        asyncio.run(store.reindex())
    # Un seul appel (puis pause d'une minute) et un seul message pour toute la série.
    assert fake.calls == 1
    assert sum("indisponibles" in r.getMessage() for r in caplog.records) == 1
    fake.down = False
    store._embed_retry_at = 0.0
    with caplog.at_level(logging.INFO, logger="nova.memory"):
        assert asyncio.run(store.search("alpha"))
    assert any("de nouveau disponibles" in r.getMessage() for r in caplog.records)


def test_autre_processus_voit_les_nouvelles_notes(tmp_path, mem, monkeypatch):
    monkeypatch.setattr(llm, "embed", FakeEmbed())
    (mem / "a.md").write_text("alpha", encoding="utf-8")
    backend = MemoryStore(tmp_path / "t.sqlite3", mem, "http://127.0.0.1:1", "x")
    asyncio.run(backend.reindex())
    mcp = MemoryStore(tmp_path / "t.sqlite3", mem, "http://127.0.0.1:1", "x")   # serveur nova-memory
    assert {h["path"] for h in asyncio.run(mcp.search("x", top_k=5))} == {"a.md"}
    (mem / "b.md").write_text("beta", encoding="utf-8")
    asyncio.run(backend.reindex())
    assert {h["path"] for h in asyncio.run(mcp.search("x", top_k=5))} == {"a.md", "b.md"}


def test_changement_de_modele_d_embeddings(tmp_path, mem, monkeypatch):
    (mem / "a.md").write_text("alpha", encoding="utf-8")
    monkeypatch.setattr(llm, "embed", FakeEmbed(dim=2))
    db = tmp_path / "t.sqlite3"
    asyncio.run(MemoryStore(db, mem, "http://127.0.0.1:1", "ancien").reindex())
    # Nouveau modèle, autre dimension : la recherche ne plante pas avant la réindexation...
    monkeypatch.setattr(llm, "embed", FakeEmbed(dim=3))
    store = MemoryStore(db, mem, "http://127.0.0.1:1", "nouveau")
    assert asyncio.run(store.search("alpha")) == []
    # ... puis les vecteurs sont recalculés avec le nouveau modèle, le texte reste.
    res = asyncio.run(store.reindex())
    assert res["pending"] == 0
    assert {len(r["embedding"]) for r in store._q("SELECT embedding FROM chunks")} == {12}
    assert asyncio.run(store.search("alpha"))[0]["path"] == "a.md"
    assert store.kv_get("embed_index") == {"model": "nouveau", "dim": 3}


def test_dimensions_melangees_ne_plantent_pas(tmp_path, mem, monkeypatch):
    monkeypatch.setattr(llm, "embed", FakeEmbed(dim=2))
    store = MemoryStore(tmp_path / "t.sqlite3", mem, "http://127.0.0.1:1", "x")
    store._q("INSERT INTO chunks (path, idx, text, embedding) VALUES ('a.md', 0, 'a', ?)",
             (np.ones(2, dtype=np.float32).tobytes(),))
    store._q("INSERT INTO chunks (path, idx, text, embedding) VALUES ('b.md', 0, 'b', ?)",
             (np.ones(3, dtype=np.float32).tobytes(),))
    store._q("INSERT INTO chunks (path, idx, text, embedding) VALUES ('c.md', 0, 'c', ?)",
             (np.ones(2, dtype=np.float32).tobytes(),))
    hits = asyncio.run(store.search("x", top_k=5))
    assert {h["path"] for h in hits} == {"a.md", "c.md"}


def test_ancienne_base_sans_colonne_norm(tmp_path, mem, monkeypatch):
    db = tmp_path / "t.sqlite3"
    con = sqlite3.connect(db)
    con.executescript("CREATE TABLE chunks (id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT NOT NULL, idx INTEGER, "
                      "text TEXT, embedding BLOB);"
                      "INSERT INTO chunks (path, idx, text) VALUES ('vieux.md', 0, 'Café crème');")
    con.close()
    monkeypatch.setattr(llm, "embed", FakeEmbed(down=True))
    store = MemoryStore(db, mem, "http://127.0.0.1:1", "x")
    asyncio.run(store.reindex())   # vieux.md n'est plus sur le disque : retiré ; la colonne existe
    store._q("INSERT INTO chunks (path, idx, text) VALUES ('n.md', 0, 'Café crème')")
    asyncio.run(store.reindex())
    assert store.keyword_search("cafe")[0]["path"] == "n.md"


def test_paragraphe_geant_ne_colle_pas_le_bloc_en_cours():
    texte = "intro courte\n\n" + "x" * (CHUNK_CHARS * 2 + 50) + "\n\nfin"
    morceaux = chunk_text(texte)
    assert morceaux[0] == "intro courte"
    assert max(len(m) for m in morceaux) <= CHUNK_CHARS + 2 + 200
    assert all(len(m) <= CHUNK_CHARS for m in morceaux[1:-1])


def test_normalisation():
    assert normalize("Été À ÉVIAN") == "ete a evian"


# ---------------------------------------------------------------- assistant
def test_assistant_garde_codex_et_antigravity():
    for mode in ("codex", "antigravity"):
        assert setup.build_local(setup.SetupBody(ai="cloud"), mode)["router"]["default_mode"] == mode
        assert setup.build_local(setup.SetupBody(ai="both"), mode)["router"]["default_mode"] == mode


def test_assistant_garde_le_mode_prive_du_studio():
    desk = {"enabled": True, "tailscale_ip": "100.101.102.103", "private_model": None}
    out = setup.build_local(setup.SetupBody(ai="local", desktop=desk), "prive", current_private="studio-model")
    assert out["router"]["default_mode"] == "prive" and "private_model" not in out["desktop"]


def test_assistant_n_efface_pas_le_modele_prive_du_studio(native, monkeypatch, tmp_path):
    from backend.main import memory, router

    monkeypatch.setattr(setup, "LOCAL_CONFIG_PATH", tmp_path / "config.local.yaml")
    monkeypatch.setattr(setup, "schedule_restart", lambda *a, **k: None)
    monkeypatch.setattr(router, "private_override", "hf.co/a/b:Q4")
    monkeypatch.setattr(router, "mode", router.mode)
    previous = {k: memory.kv_get(k) for k in ("mode", "private_model")}
    try:
        memory.kv_set("private_model", "hf.co/a/b:Q4")
        r = native.get("/api/setup", headers={"X-Nova": "1"})
        assert r.json()["current"]["desktop"]["private_model"] == "hf.co/a/b:Q4"
        # Ancien client : renvoie la valeur pré-remplie telle quelle. Rien n'est effacé.
        body = {"ai": "local", "desktop": {"enabled": True, "tailscale_ip": "100.1.2.3",
                                           "private_model": "hf.co/a/b:Q4"}}
        assert native.post("/api/setup", json=body, headers=_paired()).status_code == 200
        assert memory.kv_get("private_model") == "hf.co/a/b:Q4"
        assert "private_model" not in setup._read_yaml(setup.LOCAL_CONFIG_PATH)["desktop"]
        # Autre modèle : il remplace celui du Studio.
        body["desktop"]["private_model"] = "autre:7b"
        assert native.post("/api/setup", json=body, headers=_paired()).status_code == 200
        assert memory.kv_get("private_model") == ""
    finally:
        for k, v in previous.items():
            memory.kv_set(k, v)


def test_nom_de_machine_efface_et_commentaires_gardes(monkeypatch, tmp_path):
    local = tmp_path / "config.local.yaml"
    monkeypatch.setattr(setup, "LOCAL_CONFIG_PATH", local)
    monkeypatch.setattr(setup, "_save_cloud", lambda body: False)
    local.write_text("# mon réglage\nmac:\n  label: Vieux nom\n  model: m:1\n", encoding="utf-8")
    merged = setup.save(setup.SetupBody(machine_label=""))
    assert "label" not in merged["mac"] and merged["mac"]["model"] == "m:1"
    assert setup.backup_path().read_text(encoding="utf-8").startswith("# mon réglage")
    merged = setup.save(setup.SetupBody(machine_label="Bureau"))
    assert merged["mac"]["label"] == "Bureau"


def test_yaml_invalide_rend_un_400(native, monkeypatch, tmp_path):
    local = tmp_path / "config.local.yaml"
    local.write_text("mac: [pas fermé\n", encoding="utf-8")
    monkeypatch.setattr(setup, "LOCAL_CONFIG_PATH", local)
    monkeypatch.setattr(setup, "schedule_restart", lambda *a, **k: None)
    r = native.post("/api/setup", json={"ai": "cloud"}, headers=_paired())
    assert r.status_code == 400 and "YAML" in r.json()["detail"]


# ---------------------------------------------------------------- sauvegarde
class _Kv:
    def __init__(self):
        self.data = {}

    def kv_get(self, key, default=None):
        return self.data.get(key, default)

    def kv_set(self, key, value):
        self.data[key] = value


@pytest.fixture
def donnees(tmp_path, monkeypatch):
    data = tmp_path / "donnees"
    data.mkdir()
    monkeypatch.setattr(type(settings), "data_path", property(lambda self: data))
    monkeypatch.setattr(maintenance, "_DATABASES", ())
    monkeypatch.setattr(maintenance, "LOCAL_CONFIG_PATH", tmp_path / "absent.yaml")
    return data


def test_sauvegarde_ratee_notee_et_nettoyee(donnees, monkeypatch):
    racine = maintenance.backups_dir()
    (racine / ".2020-01-01.tmp").mkdir(parents=True)
    (racine / ".2020-01-02.old").mkdir()
    kv = _Kv()

    def boom(*a, **k):
        raise OSError("disque plein")

    (donnees / "devices.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(maintenance.shutil, "copy2", boom)
    with pytest.raises(OSError):
        maintenance.backup_now(kv)
    assert kv.data["backup_error"]["error"].endswith("disque plein")
    # Débris des jours passés et du jour retirés.
    assert [p.name for p in racine.iterdir()] == []
    monkeypatch.undo()


def test_sauvegarde_reussie_efface_l_erreur_et_garde_les_cles(donnees, tmp_path, monkeypatch):
    (donnees / "cloud.env").write_text("ANTHROPIC_API_KEY=abc\n", encoding="utf-8")
    jeton = tmp_path / "power_token"
    jeton.write_text("secret", encoding="utf-8")
    monkeypatch.setattr(settings.desktop, "power_token_file", str(jeton))
    kv = _Kv()
    kv.data["backup_error"] = {"error": "x", "at": 1}
    result = maintenance.backup_now(kv)
    assert kv.data["backup_error"] is None
    assert {"cloud.env", "power_token"} <= set(result["files"])
    copie = maintenance.backups_dir() / result["day"]
    if os.name != "nt":
        assert oct((copie / "power_token").stat().st_mode & 0o777) == "0o600"


def test_sauvegarde_de_nuit_attend_une_heure_apres_un_echec(donnees, monkeypatch, caplog):
    monkeypatch.setattr(maintenance, "BACKUP_AT", (0, 0))
    calls = []

    def boom(memory=None):
        calls.append(1)
        raise OSError("disque plein")

    monkeypatch.setattr(maintenance, "backup_now", boom)
    kv, state = _Kv(), {}
    for _ in range(3):
        asyncio.run(maintenance.nightly_once(kv, state))
    assert len(calls) == 1 and state["retry_at"] > 0
    state["retry_at"] = 0   # une heure plus tard
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="nova.maintenance"):
        asyncio.run(maintenance.nightly_once(kv, state))
    assert len(calls) == 2 and state["failures"] == 2
    assert not any(r.exc_info for r in caplog.records)   # pas de nouvelle trace complète
    monkeypatch.setattr(maintenance, "backup_now", lambda memory=None: {})
    state["retry_at"] = 0
    asyncio.run(maintenance.nightly_once(kv, state))
    assert state["failures"] == 0 and kv.data["backup_day"]


# ---------------------------------------------------------------- interrupteurs
def test_le_studio_ne_s_eteint_pas_depuis_lui_meme(native, monkeypatch):
    from backend import services

    async def status():
        return {"studio": {"running": True, "all_running": True, "manageable": True}}

    called = []

    async def set_group(group, enabled):
        called.append((group, enabled))
        return {"ok": True}

    monkeypatch.setattr(services, "group_status", status)
    monkeypatch.setattr(services, "set_group", set_group)
    for action in ("off", "toggle"):
        r = native.post(f"/api/services/studio/{action}", headers={"X-Nova": "1"})
        assert r.status_code == 409 and "Studio" in r.json()["detail"]
    assert called == []


def test_groupe_a_moitie_lance_se_rallume(native, monkeypatch):
    from backend import services

    async def status():
        return {"voice": {"running": True, "all_running": False, "manageable": True}}

    called = []

    async def set_group(group, enabled):
        called.append((group, enabled))
        return {"ok": True}

    monkeypatch.setattr(services, "group_status", status)
    monkeypatch.setattr(services, "set_group", set_group)
    assert native.post("/api/services/voice/toggle", headers={"X-Nova": "1"}).status_code == 200
    assert called == [("voice", True)]


@pytest.mark.skipif(os.name == "nt", reason="simulation de launchctl")
def test_bootstrap_rate_n_est_pas_allume(monkeypatch, tmp_path):
    monkeypatch.setattr(oskit, "IS_MAC", True)
    monkeypatch.setattr(oskit, "IS_WIN", False)
    monkeypatch.setattr(oskit, "_launch_agents", lambda: tmp_path)
    (tmp_path / "com.nova.voice.plist").write_text("", encoding="utf-8")

    async def run(*argv, **kw):
        if argv[1] == "print":
            return 113, "introuvable"
        if argv[1] == "bootstrap":
            return 5, "Bootstrap failed: 5: Input/output error"
        return 0, ""

    monkeypatch.setattr(oskit, "run", run)
    ok, detail = asyncio.run(oskit.service_set("voice", True))
    assert ok is False and "Bootstrap failed" in detail


# ---------------------------------------------------------------- applications (Windows)
@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(oskit, "IS_WIN", True)
    monkeypatch.setattr(oskit, "IS_LINUX", False)
    monkeypatch.setattr(oskit, "IS_MAC", False)
    monkeypatch.setattr(apps_memory.oskit, "total_ram_gb", lambda: 32.0)
    monkeypatch.setattr(apps_memory.oskit, "windows_used_ram_gb", lambda: 12.5)
    monkeypatch.setenv("USERNAME", "moi")
    monkeypatch.setattr(apps_memory.asyncio, "sleep", _no_sleep)
    state = {"alive": {10: 400.0, 11: 300.0, 12: 500.0, 13: 600.0, 14: 200.0, 15: 250.0}}
    images = {10: "explorer.exe", 11: "dwm.exe", 12: "node.exe", 13: "notepad.exe", 14: "helper.exe",
              15: "node.exe"}

    async def procs():
        return dict(state["alive"]), {p: ("moi", images[p]) for p in state["alive"]}

    async def cmdlines():
        return {12: f'node.exe "{apps_memory._REPO}livekit_app\\node_modules\\next"', 15: "node.exe C:\\autre\\app.js"}

    monkeypatch.setattr(oskit, "windows_processes", procs)
    monkeypatch.setattr(oskit, "windows_command_lines", cmdlines)
    return state


async def _no_sleep(_s):
    return None


def test_windows_protege_bureau_et_nova(windows):
    data = asyncio.run(apps_memory.usage(min_mb=0))
    apps = {a["name"]: a for a in data["apps"]}
    assert data["used_gb"] == 12.5
    assert apps["explorer"]["protected"] and apps["dwm"]["protected"]
    assert apps["Nova"]["protected"] and not apps["node"]["protected"]
    assert asyncio.run(apps_memory.quit_app("explorer"))["ok"] is False


def test_windows_taskkill_verifie_et_force_sans_fenetre(windows, monkeypatch):
    calls = []

    async def run(*argv, **kw):
        calls.append(argv)
        pid = int(argv[-1])
        if "/F" in argv:
            windows["alive"].pop(pid, None)
            return 0, ""
        if pid == 14:   # processus sans fenêtre : la demande polie est refusée
            return 128, "Ce processus ne peut être arrêté que de force (/F)."
        windows["alive"].pop(pid, None)
        return 0, ""

    monkeypatch.setattr(oskit, "run", run)
    assert asyncio.run(apps_memory.quit_app("notepad"))["ok"] is True
    assert all("/F" not in c for c in calls)
    assert asyncio.run(apps_memory.quit_app("helper"))["ok"] is True
    assert ("taskkill", "/F", "/PID", "14") in calls


def test_windows_application_qui_reste_ouverte(windows, monkeypatch):
    async def run(*argv, **kw):
        return 0, ""   # demande acceptée, mais fenêtre « Enregistrer ? » : le processus reste

    monkeypatch.setattr(oskit, "run", run)
    res = asyncio.run(apps_memory.quit_app("notepad"))
    assert res["ok"] is False and "pas fermé" in res["error"]
