"""Relecture par agents (tests en profondeur sur une copie isolée) : chaque correction a son test ici."""

import asyncio
import json
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from backend import mcp_hub, notes, sharing, work
from backend.config import settings

WORK_UI = Path(__file__).resolve().parent.parent / "livekit_app" / "components" / "studio" / "work"
NODE = shutil.which("node")


def _client() -> TestClient:
    from backend.main import app

    return TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420", headers={"X-Nova": "1"})


def _node(tmp_path, files, script):
    for f in files:
        shutil.copy(WORK_UI / f, tmp_path / f)
    (tmp_path / "essai.mts").write_text(script, encoding="utf-8")
    p = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60,
                       env={"TZ": "Europe/Paris", "PATH": "/usr/bin:/bin"})
    if p.returncode and "strip-types" in p.stderr:
        pytest.skip("Node trop ancien pour --experimental-strip-types")
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout.strip().splitlines()[-1])


# ---------------------------------------------------------------- notes
def test_apercu_d_une_page_pleine_de_crochets_reste_rapide():
    """Une ligne de « [ » sans fin : la recherche des liens prenait un temps au carré de la longueur et
    bloquait tout le backend (34 s pour 150 000 caractères)."""
    start = time.monotonic()
    assert notes._excerpt("[" * 200_000 + "\n" + "(" * 200_000) .startswith("[")
    assert time.monotonic() - start < 1
    assert notes._excerpt("Voir [la doc](https://exemple.fr) et **ça**") == "Voir la doc et ça"


def test_photo_a_un_instant_infini_sans_instant():
    meta = notes.create("Cours")
    png = b"\x89PNG\r\n\x1a\n" + b"\0" * 64
    try:
        out = notes.add_photo(meta["id"], png, float("inf"))
        assert out["photos"][-1]["at"] is None
    except ValueError as exc:   # image refusée par une version plus stricte : le cas ne se pose plus
        assert "Image" in str(exc)
    finally:
        notes.delete(meta["id"])


def test_deux_imports_du_meme_enregistrement(monkeypatch):
    meta = notes.create("Réunion")
    notes._importing.add(meta["id"])
    try:
        with pytest.raises(ValueError, match="déjà terminé"):
            notes.import_audio(meta["id"], b"abc", "a.m4a")
    finally:
        notes._importing.discard(meta["id"])
        notes.delete(meta["id"])


def test_caractere_unicode_isole_refuse_sans_500():
    body = '{"title": "x \\ud800", "source": "texte"}'
    r = _client().post("/api/notes", content=body, headers={"content-type": "application/json"})
    assert r.status_code in (400, 422), r.text


# ---------------------------------------------------------------- todos
def test_identifiants_trop_grands_pour_sqlite():
    big = 99999999999999999999
    assert _client().patch(f"/api/todos/{big}", json={"title": "x"}).status_code == 404
    assert _client().delete(f"/api/todos/{big}").status_code == 404
    r = _client().post("/api/todos", json={"title": "t", "ticket": big})
    assert r.status_code == 400 and "ticket" in r.json()["detail"].lower()


@pytest.mark.skipif(not NODE, reason="Node requis")
def test_dans_1h_suivi_d_un_nombre(tmp_path):
    out = _node(tmp_path, ["when.ts"], """
import { parseWhen } from './when.ts';
const now = new Date(2026, 11, 15, 16, 0);
const r = (t) => { const w = parseWhen(t, now); return w ? [w.remindAt, w.match] : null; };
console.log(JSON.stringify({
  baguettes: r('Acheter dans 1h 2 baguettes'), h30: r('Appeler dans 1h30'), espace: r('Appeler dans 1 h 30'),
  unite: r('Appeler dans 1h 5 min'),
}));
""")
    assert out["baguettes"] == ["2026-12-15T17:00", "dans 1h"]
    assert out["h30"] == ["2026-12-15T17:30", "dans 1h30"]
    assert out["espace"] == ["2026-12-15T17:30", "dans 1 h 30"]
    assert out["unite"] == ["2026-12-15T17:05", "dans 1h 5 min"]


@pytest.mark.skipif(not NODE, reason="Node requis")
def test_ordre_des_taches_total(tmp_path):
    """Avec et sans instant dans la même heure : le même ordre quel que soit l'ordre d'arrivée."""
    out = _node(tmp_path, ["rules.ts"], """
import { compareTodoWhen } from './rules.ts';
const A = { id: 'A', due: '', remind_at: '2026-10-25T02:45', remind_ts: Date.UTC(2026, 9, 25, 0, 45) / 1000 };
const B = { id: 'B', due: '', remind_at: '2026-10-25T02:15', remind_ts: Date.UTC(2026, 9, 25, 1, 15) / 1000 };
const C = { id: 'C', due: '', remind_at: '2026-10-25T02:30', remind_ts: null };
const D = { id: 'D', due: '2026-10-25', remind_at: '' };
const perms = [[A, B, C, D], [C, A, B, D], [B, C, D, A], [D, C, B, A]];
console.log(JSON.stringify(perms.map((p) => [...p].sort(compareTodoWhen).map((x) => x.id).join(''))));
""")
    assert len(set(out)) == 1 and out[0].index("A") < out[0].index("B") and out[0][0] == "D"


# ---------------------------------------------------------------- tickets
@pytest.mark.skipif(not NODE, reason="Node requis")
def test_description_garde_le_detail_des_etapes(tmp_path):
    body = "Intro\n\n## Étapes\n- [ ] a\n  détail de a\n- [x] b\n\nFin"
    out = _node(tmp_path, ["rules.ts"], f"""
import {{ splitTicketBody, withDescription }} from './rules.ts';
const body = {json.dumps(body)};
console.log(JSON.stringify({{ split: splitTicketBody(body), edited: withDescription(body, 'Neuf') }}));
""")
    assert out["split"]["description"] == "Intro\n\nFin"
    assert out["split"]["plan"] == "## Étapes\n- [ ] a\n  détail de a\n- [x] b"
    assert out["edited"] == "Neuf\n\n## Étapes\n- [ ] a\n  détail de a\n- [x] b"
    assert work.parse_steps(out["edited"]) == work.parse_steps(body)


@pytest.mark.skipif(not NODE, reason="Node requis")
def test_blocs_de_code_comme_commonmark(tmp_path):
    body = ("```\n```python\n- [ ] dans le code\n```\n- [ ] vraie\n"
            "````md\n```\n- [ ] citée\n```\n````\n- [x] seconde")
    assert [s["text"] for s in work.parse_steps(body)] == ["vraie", "seconde"]
    out = _node(tmp_path, ["rules.ts"], f"""
import {{ splitTicketBody }} from './rules.ts';
console.log(JSON.stringify(splitTicketBody({json.dumps(body)})));
""")
    assert "- [ ] dans le code" in out["description"] and "- [ ] citée" in out["description"]
    assert out["plan"].splitlines()[0] == "- [ ] vraie"


def test_chiffres_unicode_refuses_en_francais(monkeypatch):
    with pytest.raises(ValueError, match="illisible"):
        work.parse_ref("#²")

    async def issue(n, comments=False):
        return {"body": "- [ ] a"}

    monkeypatch.setattr(work, "_issue", issue)
    with pytest.raises(ValueError) as exc:
        asyncio.run(work.ticket_step(1, "²"))
    assert "invalid literal" not in str(exc.value)


def test_codes_http_des_tickets(monkeypatch):
    async def down(*_a, **_k):
        raise RuntimeError("gh : délai dépassé (GitHub ne répond pas)")

    async def missing(*_a, **_k):
        raise RuntimeError("GraphQL: Could not resolve to an issue (repository.issue)")

    monkeypatch.setattr(type(settings.work), "enabled", property(lambda self: True), raising=False)
    monkeypatch.setattr(work, "_ensure_status_labels", lambda: asyncio.sleep(0))
    monkeypatch.setattr(work, "_graphql", down)
    monkeypatch.setattr(work, "_run_gh", down)
    assert _client().get("/api/tickets/5").status_code == 502
    assert _client().patch("/api/tickets/5", json={"comment": "x"}).status_code == 502
    monkeypatch.setattr(work, "_graphql", missing)
    monkeypatch.setattr(work, "_run_gh", missing)
    assert _client().get("/api/tickets/999").status_code == 404
    assert _client().patch("/api/tickets/999", json={"comment": "x"}).status_code == 404


def test_migration_ne_deplace_que_les_anciens_dossiers(monkeypatch, tmp_path):
    root = settings.data_path / "work-files"
    other = root / "ticket-co__app"
    old = root / "ticket-12"
    other.mkdir(parents=True, exist_ok=True)
    old.mkdir(parents=True, exist_ok=True)
    try:
        monkeypatch.setattr(work, "REPO", "moi/nova")
        monkeypatch.setattr(work, "_migrated", set())
        work._migrate_files()
        assert other.exists() and not old.exists()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_fichier_cache_joint_visible():
    d = settings.data_path / "essai-cache"
    d.mkdir(parents=True, exist_ok=True)
    try:
        assert work._free_name(d, ".env").name == "env"
        assert work._free_name(d, "...").name == "fichier"
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_boucle_verifiee_sur_un_tableau_relu(monkeypatch):
    calls = []
    monkeypatch.setattr(work, "invalidate_board", lambda: calls.append("relu"))

    async def nodes(_n):
        return []

    monkeypatch.setattr(work, "_board_nodes", nodes)
    asyncio.run(work._refuse_cycle(1, 2))
    assert calls == ["relu"]


# ---------------------------------------------------------------- chat, MCP, envois
def test_message_de_chat_demesure_refuse():
    r = _client().post("/api/chat", json={"text": "é" * 200_001, "mode": "prive"})
    assert r.status_code == 422


def test_mcp_yaml_champ_mal_type(monkeypatch, tmp_path):
    cfg = tmp_path / "mcp.yaml"
    cfg.write_text("servers:\n  a:\n    command: /bin/true\n    targets: [claude]\n    env: oops\n", encoding="utf-8")
    monkeypatch.setattr(mcp_hub, "CONFIG_FILE", cfg)
    with pytest.raises(ValueError, match="env"):
        mcp_hub.load_servers({})


def test_envoi_sans_taille_annoncee_coupe(monkeypatch):
    monkeypatch.setattr(sharing, "MAX_BYTES", 1024)

    def chunks():
        yield (b'--b\r\nContent-Disposition: form-data; name="file"; filename="a.bin"\r\n'
               b"Content-Type: application/octet-stream\r\n\r\n")
        for _ in range(1400):   # 1,4 Mo : au-delà de la limite et de sa marge d'1 Mo
            yield b"x" * 1024
        yield b"\r\n--b--\r\n"

    r = _client().post("/api/share/files", content=chunks(),
                       headers={"content-type": "multipart/form-data; boundary=b"})
    assert r.status_code == 413
    assert r.json()["detail"] == "Fichier trop gros"   # coupé en lisant (_BodyLimit), pas après par la route
