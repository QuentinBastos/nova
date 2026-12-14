"""Audit des appareils et de l'appli native : essais du code d'appairage comptés par appareil derrière le relais,
code épuisé visible de l'écran qui l'affiche, abonnements écrits d'un coup, abonnement FCM rattaché à l'installation
quand l'appairage est coupé, nombre d'appareils abonnés."""

import base64
import os
import stat

import pytest
from starlette.testclient import TestClient

from backend import devices, push
from backend.config import settings
from backend.main import _pair_client, app


def _paired() -> dict[str, str]:
    """En-têtes d'un appareil appairé : codes, clés, appareils et configuration lui sont réservés."""
    token, _ = devices.register("Studio de test", "browser")
    return {"X-Nova": "1", "Authorization": f"Bearer {token}"}

PROXY = ("127.0.0.1", 50000)


@pytest.fixture
def native():
    return TestClient(app, client=PROXY, base_url="http://127.0.0.1:8420")


def _new_code(native) -> dict:
    r = native.post("/api/pair/code", headers=_paired())
    assert r.status_code == 200
    return r.json()


def _wrong(code: str) -> str:
    return f"{(int(code) + 1) % 1_000_000:06d}"


class _Conn:
    def __init__(self, peer: str, xff: str = ""):
        self.client = type("C", (), {"host": peer})()
        self.headers = {"x-forwarded-for": xff} if xff else {}


def test_client_du_code_derriere_le_relais():
    # Relais local (Next, tailscale serve) : le premier relais de X-Forwarded-For, l'adresse de l'appareil.
    assert _pair_client(_Conn("127.0.0.1", "100.64.1.2, 127.0.0.1")) == "100.64.1.2"
    assert _pair_client(_Conn("127.0.0.1", "127.0.0.1")) == "127.0.0.1"
    assert _pair_client(_Conn("127.0.0.1")) == "127.0.0.1"
    # Client joint en direct : son en-tête n'est pas cru, il ne change pas d'identité à chaque essai.
    assert _pair_client(_Conn("100.64.1.9", "1.2.3.4")) == "100.64.1.9"


def test_cinq_erreurs_d_un_appareil_ne_bloquent_pas_les_autres(native):
    code = _new_code(native)["code"]
    attaquant = {"x-forwarded-for": "100.64.1.2"}
    for _ in range(devices.CODE_MAX_TRIES):
        r = native.post("/api/pair/claim", json={"code": _wrong(code)}, headers=attaquant)
        assert r.status_code == 403
    # L'appareil fautif est bloqué, même avec le bon code…
    assert native.post("/api/pair/claim", json={"code": code}, headers=attaquant).status_code == 403
    # … mais un autre appareil, derrière le même relais (127.0.0.1), s'appaire encore.
    r = native.post("/api/pair/claim", json={"code": code, "label": "Téléphone"},
                    headers={"x-forwarded-for": "100.64.1.3"})
    assert r.status_code == 200


def test_etat_du_code_pour_l_ecran_qui_l_affiche(native, monkeypatch):
    monkeypatch.setattr(devices, "CODE_MAX_TRIES_TOTAL", 3)
    first = _new_code(native)
    assert native.get(f"/api/pair/code/{first['id']}").json() == {"state": "active"}
    for i in range(3):
        devices.claim(_wrong(first["code"]), "x", f"appareil-{i}")
    assert native.get(f"/api/pair/code/{first['id']}").json() == {"state": "exhausted"}
    assert devices.claim(first["code"], "x", "encore") is None
    # Nouveau code : l'ancien n'est plus suivi ; utilisé, il le dit.
    second = _new_code(native)
    assert devices.code_state(first["id"]) == "gone"
    assert devices.claim(second["code"], "Téléphone", "tel") is not None
    assert devices.code_state(second["id"]) == "used"
    third = devices.new_code()
    devices._code["expires"] = 0
    assert devices.code_state(third["id"]) == "expired"
    assert devices.code_state("inconnu") == "gone"


def test_abonnements_ecrits_a_cote_puis_renommes(monkeypatch, data_dir):
    path = data_dir / "subs-atomique.json"
    monkeypatch.setattr(push, "_subs_path", lambda: path)
    push._save([{"endpoint": "https://push.example/1", "keys": {}}])
    assert push._load() == [{"endpoint": "https://push.example/1", "keys": {}}]
    if os.name != "nt":   # Windows n'a pas les droits Unix
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert not path.with_suffix(".tmp").exists()


def _key() -> str:
    return base64.b64encode(os.urandom(32)).decode()


def test_fcm_sans_appairage_remplace_la_releve(monkeypatch, data_dir):
    """Appairage coupé : l'abonnement FCM porte app-<installation>, comme la relève. L'appli qui passe de l'un à
    l'autre n'a qu'un abonnement : pas de notification en double."""
    monkeypatch.setattr(push, "_subs_path", lambda: data_dir / "subs-fcm-libre.json")
    monkeypatch.setattr(push, "_outbox_path", lambda: data_dir / "outbox-fcm-libre.json")
    monkeypatch.setattr(settings.security, "device_pairing", False)
    monkeypatch.setattr(push.fcm, "status", lambda: {"configured": True, "project_id": "nova-test"})
    client = TestClient(app, client=PROXY, base_url="http://127.0.0.1:8420")
    install = "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0"
    assert client.post("/api/push/native", json={"mode": "poll", "install": install}).status_code == 200
    r = client.post("/api/push/native", json={"mode": "fcm", "token": "jeton", "key": _key(), "install": install})
    assert r.status_code == 200
    assert [(s["endpoint"], s["device_id"]) for s in push._load()] == [("fcm:jeton", f"app-{install}")]
    assert client.post("/api/push/native", json={"mode": "poll", "install": install}).status_code == 200
    assert [s["endpoint"] for s in push._load()] == [f"poll:app-{install}"]
    assert push.active_count() == 1


def test_abonnement_app_garde_quand_l_appairage_revient(monkeypatch, data_dir):
    """Abonnement FCM ou relève pris appairage coupé (app-<installation>) : gardé en filet quand l'appairage est
    remis, comme un abonnement sans device_id ; celui d'un appareil retiré, lui, ne reçoit plus rien."""
    monkeypatch.setattr(push, "_subs_path", lambda: data_dir / "subs-app-filet.json")
    push._save([{"endpoint": "fcm:jeton", "device_id": "app-0f1e2d3c-4b5a", "keys": {}},
                {"endpoint": "https://push.example/ancien", "keys": {}},
                {"endpoint": "https://push.example/retire", "device_id": "abcdef012345", "keys": {}}])
    monkeypatch.setattr(settings.security, "device_pairing", True)
    kept = [s["endpoint"] for s in push._paired(push._load())]
    assert kept == ["fcm:jeton", "https://push.example/ancien"]
    assert push.active_count() == 0   # aucun appareil appairé connu derrière ces filets


def test_nombre_d_appareils_sans_anciens_ni_retires(monkeypatch, data_dir):
    monkeypatch.setattr(push, "_subs_path", lambda: data_dir / "subs-compte.json")
    monkeypatch.setattr(settings.security, "device_pairing", True)
    _, device = devices.register("Téléphone", "browser")
    push._save([
        {"endpoint": "https://push.example/a", "keys": {}, "device_id": device["id"]},
        {"endpoint": "https://push.example/ancien", "keys": {}},                 # d'avant le rattachement
        {"endpoint": "https://push.example/retire", "keys": {}, "device_id": "retire"},
    ])
    assert push.active_count() == 1
    assert len(push.devices()) == 3     # la liste de secours (python -m backend.devices push) les garde tous
    monkeypatch.setattr(settings.security, "device_pairing", False)
    assert push.active_count() == 2     # appairage coupé : aucun abonnement n'a d'appareil, tous comptent


def test_textes_de_nettoyage():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    assert "Entretien" not in (root / "backend" / "native.py").read_text(encoding="utf-8")
    assert "Entretien" not in (root / "scripts" / "build_native.sh").read_text(encoding="utf-8")
    html = (root / "native_app" / "src" / "index.html").read_text(encoding="utf-8")
    assert '<input id="address" type="text" inputmode="url"' in html and 'id="home-hint"' in html
