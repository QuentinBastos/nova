"""Mise à jour de Nova Studio : manifeste, tickets à usage unique, téléchargement, construction (backend/native.py,
scripts/build_native.sh). Aucune vraie construction : le script est lancé seulement sur son chemin « déjà construite »."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from backend import native
from backend.main import app

ROOT = Path(__file__).resolve().parents[1]
BROWSER = {"x-nova-ui": "1"}   # requête relayée par l'interface : jamais un client natif de la machine


@pytest.fixture
def built(data_dir):
    """Un APK « construit » et son manifeste, dans le dossier de données des tests."""
    out = data_dir / "native"
    out.mkdir(parents=True, exist_ok=True)
    apk = b"faux apk" * 100
    (out / "nova-studio-android.apk").write_bytes(apk)
    entry = {"build": "b1", "version": "0.1.0", "version_code": 42, "file": "nova-studio-android.apk",
             "size": len(apk), "sha256": hashlib.sha256(apk).hexdigest(), "at": 1}
    (out / "manifest.json").write_text(json.dumps({"build": "b1", "platforms": {"android": entry}}), encoding="utf-8")
    native._tickets.clear()
    yield apk
    shutil.rmtree(out, ignore_errors=True)
    native._tickets.clear()


def test_manifeste_ne_propose_que_les_fichiers_presents(built, data_dir):
    m = native.manifest()
    assert m["platforms"]["android"]["sha256"] == hashlib.sha256(built).hexdigest()
    (data_dir / "native" / "nova-studio-android.apk").write_bytes(b"tronque")   # taille différente
    assert native.manifest()["platforms"] == {}


def test_nom_de_fichier_du_manifeste_jamais_un_chemin(built, data_dir):
    m = json.loads((data_dir / "native" / "manifest.json").read_text(encoding="utf-8"))
    m["platforms"]["android"]["file"] = "../manifest.json"
    (data_dir / "native" / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    assert native.files() == {}
    with pytest.raises(LookupError):
        native.new_ticket("../manifest.json")


def test_ticket_usage_unique(built):
    with pytest.raises(LookupError):
        native.new_ticket("autre.apk")
    t = native.new_ticket("nova-studio-android.apk")["ticket"]
    assert not native.ticket_valid("autre.apk", t)
    assert native.use_ticket("nova-studio-android.apk", t).read_bytes() == built
    with pytest.raises(LookupError):
        native.use_ticket("nova-studio-android.apk", t)


def test_ticket_expire(built, monkeypatch):
    t = native.new_ticket("nova-studio-android.apk")["ticket"]
    later = time.time() + native.TICKET_TTL_S + 1
    monkeypatch.setattr(native.time, "time", lambda: later)
    assert not native.ticket_valid("nova-studio-android.apk", t)


def test_telechargement_par_ticket_sans_appareil(built):
    """L'appli télécharge sans le cookie de l'appareil : le ticket ouvre ce seul fichier, une seule fois."""
    client = TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    assert client.get("/api/native/download/nova-studio-android.apk", headers=BROWSER).status_code == 401
    native_local = client.post("/api/native/ticket", json={"file": "nova-studio-android.apk"})
    assert native_local.status_code == 200
    t = native_local.json()["ticket"]
    assert client.get("/api/native", headers=BROWSER).status_code == 401   # le ticket n'ouvre rien d'autre
    r = client.get(f"/api/native/download/nova-studio-android.apk?ticket={t}", headers=BROWSER)
    assert r.status_code == 200 and r.content == built
    assert r.headers["content-type"] == "application/vnd.android.package-archive"
    again = client.get(f"/api/native/download/nova-studio-android.apk?ticket={t}", headers=BROWSER)
    assert again.status_code == 401


def test_ticket_d_un_autre_fichier_refuse(built):
    client = TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    t = client.post("/api/native/ticket", json={"file": "nova-studio-android.apk"}).json()["ticket"]
    assert client.get(f"/api/native/download/manifest.json?ticket={t}", headers=BROWSER).status_code == 401
    assert client.post("/api/native/ticket", json={"file": "manifest.json"}).status_code == 404


def test_construction_lancee_une_fois(monkeypatch, data_dir):
    monkeypatch.setattr(native, "supported", lambda: (True, ""))
    launched = []
    monkeypatch.setattr(native.subprocess, "Popen", lambda argv, **k: launched.append(argv))
    status = data_dir / "native" / "build-status.json"
    try:
        assert native.start_build()["ok"] and launched[-1][-1].endswith("build_native.sh")
        with pytest.raises(RuntimeError, match="déjà en cours"):
            native.start_build()
        # Une construction « en cours » depuis plus d'une heure est abandonnée (machine éteinte).
        status.write_text(json.dumps({"state": "running", "at": time.time() - 7200}), encoding="utf-8")
        assert native.build_status()["state"] == "failed"
        assert native.start_build(force=True)["ok"] and launched[-1][-1] == "--force"
    finally:
        status.unlink(missing_ok=True)


@pytest.mark.skipif(not shutil.which("git") or sys.platform != "darwin", reason="construction sous macOS seulement")
def test_build_native_saute_une_version_deja_construite(tmp_path):
    """Sources inchangées depuis la dernière construction : rien n'est reconstruit, l'état le dit."""
    home = tmp_path / "home"
    (home / "Applications" / "Nova Studio.app").mkdir(parents=True)   # appli Mac installée (factice)
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "NOVA_DATA_DIR": str(tmp_path / "data"), "HOME": str(home),
           "ANDROID_HOME": str(tmp_path / "pas-de-sdk")}
    repo = tmp_path / "repo"
    (repo / "native_app" / "src-tauri").mkdir(parents=True)
    (repo / "scripts").mkdir()
    shutil.copy(ROOT / "scripts" / "build_native.sh", repo / "scripts" / "build_native.sh")
    (repo / "native_app" / "src-tauri" / "tauri.conf.json").write_text('{"version": "0.2.0"}', encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, env=env, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, env=env, check=True)
    subprocess.run(["git", "commit", "-qm", "v"], cwd=repo, env=env, check=True)
    tree = subprocess.run(["git", "rev-parse", "HEAD:native_app"], cwd=repo, env=env, capture_output=True,
                          text=True).stdout.strip()
    out = tmp_path / "data" / "native"
    out.mkdir(parents=True)
    (out / "manifest.json").write_text(json.dumps({"build": tree, "platforms": {"macos": {"build": tree}}}),
                                       encoding="utf-8")
    r = subprocess.run(["bash", "scripts/build_native.sh"], cwd=repo, env=env, capture_output=True, timeout=60)
    assert r.returncode == 0
    status = json.loads((out / "build-status.json").read_text(encoding="utf-8"))
    assert status["state"] == "ok" and "déjà construite" in status["message"]
    assert not (out / ".lock").exists()
    # Verrou laissé par une construction tuée (processus disparu) : repris, pas bloquant.
    (out / ".lock").mkdir()
    (out / ".lock" / "pid").write_text("999999", encoding="utf-8")
    assert subprocess.run(["bash", "scripts/build_native.sh"], cwd=repo, env=env, timeout=60).returncode == 0
    assert "déjà construite" in json.loads((out / "build-status.json").read_text(encoding="utf-8"))["message"]
    assert not (out / ".lock").exists()
    # Ni outils Android ni appli Mac installée : rien à construire, sans erreur.
    shutil.rmtree(home / "Applications")
    assert subprocess.run(["bash", "scripts/build_native.sh"], cwd=repo, env=env, timeout=60).returncode == 0
    assert "Rien à construire" in json.loads((out / "build-status.json").read_text(encoding="utf-8"))["message"]
    # Modifications non commitées dans l'appli : pas de construction sans --force.
    (repo / "native_app" / "src-tauri" / "tauri.conf.json").write_text('{"version": "0.3.0"}', encoding="utf-8")
    assert subprocess.run(["bash", "scripts/build_native.sh"], cwd=repo, env=env, timeout=60).returncode == 1
    assert "non commitées" in json.loads((out / "build-status.json").read_text(encoding="utf-8"))["message"]


def test_mise_a_jour_refusee_pendant_la_construction(monkeypatch):
    """Changer native_app/ en pleine construction mélangerait deux versions dans l'appli publiée."""
    from backend import updater

    monkeypatch.setattr(updater, "supported", lambda: (True, ""))
    monkeypatch.setattr(updater, "running", lambda: False)
    monkeypatch.setattr(updater, "dirty", lambda: False)
    monkeypatch.setattr(native, "build_status", lambda: {"state": "running"})
    monkeypatch.setattr(updater.subprocess, "Popen", lambda *a, **k: pytest.fail("mise à jour lancée"))
    with pytest.raises(RuntimeError, match="reconstruire"):
        updater.launch("update")


def test_sante_donne_la_version_de_nova_sans_appairage():
    """Page « Diagnostic » de Nova Studio : version de Nova par la route ouverte /api/health, même sans jeton."""
    from backend import updater

    phone = TestClient(app, client=("100.64.1.2", 50000), base_url="http://127.0.0.1:8420")
    body = phone.get("/api/health", headers=BROWSER).json()
    assert body["ok"] is True
    assert body["version"] == updater.version()
    if (ROOT / ".git").exists():
        head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True,
                              text=True).stdout.strip()
        assert body["version"] == head


def test_appareil_dit_la_version_de_son_appli(data_dir):
    from backend import devices

    token, device = devices.register("Téléphone de test")
    try:
        client = TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
        phone = {**BROWSER, "Authorization": f"Bearer {token}", "X-Nova": "1"}
        seen = {"platform": "android", "version": "0.1.1", "version_code": 100300}
        assert client.post("/api/native/seen", json=seen, headers=BROWSER).status_code == 401
        assert client.post("/api/native/seen", json=seen, headers=phone).json() == {"ok": True}
        listed = client.get("/api/devices", headers=phone).json()["devices"]
        assert [d["app"] for d in listed if d["id"] == device["id"]] == [seen]
        # Même version à l'ouverture suivante : rien n'est réécrit.
        before = devices._store().stat().st_mtime_ns
        assert client.post("/api/native/seen", json=seen, headers=phone).json() == {"ok": True}
        assert devices._store().stat().st_mtime_ns == before
        for bad in ({"platform": "autre"}, {"version": "<b>"}, {"version_code": -1}):
            assert client.post("/api/native/seen", json=seen | bad, headers=phone).status_code == 422
    finally:
        devices.revoke(device["id"])
