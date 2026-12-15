"""Prise de notes : enregistrement par morceaux, photos, transcription, rédaction par l'IA, Notion, sauvegarde."""

import asyncio
import os

import pytest
from fastapi.testclient import TestClient

from backend import devices, maintenance, notes, notion
from backend.config import settings

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 100
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 100


@pytest.fixture
def native():
    from backend.main import app

    return TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")


@pytest.fixture
def note():
    meta = notes.create("Cours de biologie : la photosynthèse", "Biologie")
    yield meta
    try:
        notes.delete(meta["id"])
    except (notes.NoteNotFound, ValueError):
        pass


def test_creation_et_liste(note):
    assert note["step"] == "recording" and note["subject"] == "Biologie"
    assert (notes.root() / note["id"] / "images").is_dir()
    assert any(n["id"] == note["id"] for n in notes.listing())
    assert notes.detail(note["id"])["markdown"] == ""


@pytest.mark.parametrize("bad", ["../etc", "x", "20261215-0100-a-zzzzzz", "", "20261215-0100-a-abc123/../.."])
def test_identifiant_invalide(bad):
    with pytest.raises(notes.NoteNotFound):
        notes.read(bad)


def test_morceaux_dans_l_ordre_et_sans_doublon(note):
    nid = note["id"]
    notes.add_chunk(nid, 2, b"CCC")
    notes.add_chunk(nid, 0, b"AAA")
    notes.add_chunk(nid, 0, b"XXX")            # renvoi après une réponse perdue : le premier reste
    meta = notes.add_chunk(nid, 1, b"BBB")
    assert meta["chunks"] == 3
    assert notes._assemble(nid).read_bytes() == b"AAABBBCCC"


def test_morceau_manquant_ne_bloque_pas(note):
    nid = note["id"]
    notes.add_chunk(nid, 0, b"AAA")
    notes.add_chunk(nid, 2, b"CCC")
    assert notes._assemble(nid).read_bytes() == b"AAACCC"


@pytest.mark.parametrize("seq,data", [(-1, b"x"), (notes.MAX_CHUNKS, b"x"), (0, b"")])
def test_morceau_refuse(note, seq, data):
    with pytest.raises(ValueError):
        notes.add_chunk(note["id"], seq, data)


def test_photos(note):
    nid = note["id"]
    notes.add_photo(nid, JPEG, 65.4)
    meta = notes.add_photo(nid, PNG, None)
    assert meta["photos"] == [{"file": "001.jpg", "at": 65.4}, {"file": "002.png", "at": None}]
    assert notes.file_path(nid, "001.jpg").read_bytes() == JPEG
    with pytest.raises(ValueError):
        notes.add_photo(nid, b"<svg onload=alert(1)>", 1)
    for bad in ("../note.json", "001.svg", "note.md"):
        with pytest.raises(notes.NoteNotFound):
            notes.file_path(nid, bad)


def test_fin_sans_audio_refusee(note):
    with pytest.raises(ValueError):
        notes.finish(note["id"])


def test_transcription_lisible_et_relue():
    segs = [(0.0, 4.0, " Bonjour à tous."), (4.2, 9.0, "Aujourd'hui la photosynthèse."),
            (14.0, 18.0, "Après une pause."), (75.0, 80.0, "Plus d'une minute après.")]
    md = notes.segments_to_markdown("Cours", segs)
    assert "**[00:00]** Bonjour à tous. Aujourd'hui la photosynthèse." in md
    assert "**[00:14]** Après une pause." in md and "**[01:15]**" in md
    back = notes._segments_from_markdown(md)
    assert [round(s) for s, _e, _t in back] == [0, 14, 75]


def test_consigne_avec_photos(note):
    nid = note["id"]
    notes.add_photo(nid, JPEG, 5)
    prompt = notes.build_prompt(notes.read(nid), [(0.0, 4.0, "Voici le schéma du chloroplaste."),
                                                  (60.0, 64.0, "Autre chose.")])
    assert "la photosynthèse" in prompt and "matière : Biologie" in prompt
    assert "![Photo 1](images/001.jpg)" in prompt and "schéma du chloroplaste" in prompt
    assert "[00:00] Voici le schéma" in prompt


def _segments_ok(_nid):
    async def fake(nid):
        (notes.root() / nid / "transcription.md").write_text(
            notes.segments_to_markdown("x", [(0.0, 2.0, "Bonjour")]), encoding="utf-8")
        return [(0.0, 2.0, "Bonjour")]
    return fake


def test_traitement_complet_photo_jamais_perdue(note, monkeypatch):
    nid = note["id"]
    notes.add_photo(nid, JPEG, 1)
    monkeypatch.setattr(notes, "transcribe", _segments_ok(nid))

    async def claude(prompt):
        return "```markdown\n# Notes\n\nTexte sans la photo.\n```"

    monkeypatch.setattr(notes, "_write_with_claude", claude)
    asyncio.run(notes.process(nid))
    meta = notes.read(nid)
    assert meta["step"] == "done" and meta["writer"] == "claude"
    md = notes.detail(nid)["markdown"]
    assert md.startswith("# Notes") and "```" not in md
    assert "## Photos" in md and "(images/001.jpg)" in md


def test_repli_sur_l_ia_locale(note, monkeypatch):
    nid = note["id"]
    monkeypatch.setattr(notes, "transcribe", _segments_ok(nid))

    async def claude(prompt):
        raise RuntimeError("limite d'utilisation")

    async def local(prompt):
        return "# Notes locales"

    monkeypatch.setattr(notes, "_write_with_claude", claude)
    monkeypatch.setattr(notes, "_write_locally", local)
    monkeypatch.setattr(settings.notes, "writer", "auto")
    asyncio.run(notes.process(nid))
    assert notes.read(nid)["writer"] == "local"


def test_ecrit_local_seulement_jamais_claude(note, monkeypatch):
    nid = note["id"]
    monkeypatch.setattr(notes, "transcribe", _segments_ok(nid))

    async def claude(prompt):
        raise AssertionError("le cloud ne doit pas être appelé")

    async def local(prompt):
        raise RuntimeError("PC en veille")

    monkeypatch.setattr(notes, "_write_with_claude", claude)
    monkeypatch.setattr(notes, "_write_locally", local)
    monkeypatch.setattr(settings.notes, "writer", "local")
    asyncio.run(notes.process(nid))
    meta = notes.read(nid)
    assert meta["step"] == "error" and "PC en veille" in meta["error"]
    # Relance de la seule rédaction : la transcription reste.
    monkeypatch.setattr(notes, "_write_locally", lambda p: asyncio.sleep(0, "# Enfin"))

    async def boom(_nid):
        raise AssertionError("pas de nouvelle transcription")

    monkeypatch.setattr(notes, "transcribe", boom)
    notes.retry(nid, "writing")
    notes.queue().get_nowait()
    asyncio.run(notes.process(nid))
    assert notes.read(nid)["step"] == "done" and notes.detail(nid)["markdown"].startswith("# Enfin")


def test_suppression_pendant_le_traitement_refusee(note):
    notes._update(note["id"], step="transcribing")
    with pytest.raises(ValueError):
        notes.delete(note["id"])
    notes._update(note["id"], step="error")


# ---------------------------------------------------------------- API
def _auth():
    token, _ = devices.register("Studio de test", "browser")
    return {"X-Nova": "1", "Authorization": f"Bearer {token}"}


def test_api_enregistrement(native, monkeypatch):
    r = native.post("/api/notes", json={"title": "Réunion", "subject": ""})
    nid = r.json()["id"]
    try:
        # Corps brut sans X-Nova : refusé (une page web piégée ne pousse pas d'audio).
        assert native.post(f"/api/notes/{nid}/audio?seq=0", content=b"AAA").status_code == 403
        assert native.post(f"/api/notes/{nid}/audio?seq=0", content=b"AAA",
                           headers={"X-Nova": "1"}).json() == {"chunks": 1}
        r = native.post(f"/api/notes/{nid}/photo?at=12.5", files={"file": ("t.jpg", JPEG, "image/jpeg")},
                        headers={"X-Nova": "1"})
        assert r.status_code == 200 and r.json()["photos"][0]["at"] == 12.5
        assert native.get(f"/api/notes/{nid}/files/001.jpg").content == JPEG
        assert native.get(f"/api/notes/{nid}/files/..%2Fnote.json").status_code == 404
        r = native.post(f"/api/notes/{nid}/finish", headers={"X-Nova": "1"})
        assert r.status_code == 200 and r.json()["step"] == "queued"
        assert native.post(f"/api/notes/{nid}/audio?seq=1", content=b"B",
                           headers={"X-Nova": "1"}).status_code == 400   # enregistrement terminé
        r = native.patch(f"/api/notes/{nid}", json={"title": "Réunion d'équipe", "markdown": "# Mes notes"})
        assert r.status_code == 200 and r.json()["title"] == "Réunion d'équipe"
        assert native.get(f"/api/notes/{nid}").json()["markdown"] == "# Mes notes"
        assert native.get("/api/notes/20990101-0000-x-000000").status_code == 404
    finally:
        notes._update(nid, step="done")
        assert native.delete(f"/api/notes/{nid}").json() == {"ok": True}
    assert not (notes.root() / nid).exists() and not (notes.audio_root() / nid).exists()


def test_api_notion_reserve_aux_appareils_appaires(native):
    body = {"token": "ntn_" + "a" * 40, "parent": "https://www.notion.so/Cours-0123456789abcdef0123456789abcdef"}
    assert native.post("/api/notion", json=body).status_code == 403
    r = native.post("/api/notion", json=body, headers=_auth())
    assert r.status_code == 200 and r.json()["configured"]
    assert oct((settings.data_path / "notion.json").stat().st_mode & 0o777) == "0o600" or os.name == "nt"
    assert native.get("/api/notes").json()["notion"]["configured"]
    native.post("/api/notion", json={"token": "", "parent": ""}, headers=_auth())


# ---------------------------------------------------------------- Notion
def test_identifiant_de_page():
    assert notion.parse_page_id("https://www.notion.so/moi/Cours-0123456789abcdef0123456789ABCDEF?pvs=4") \
        == "0123456789abcdef0123456789abcdef"
    assert notion.parse_page_id("01234567-89ab-cdef-0123-456789abcdef") == "0123456789abcdef0123456789abcdef"
    assert notion.parse_page_id("pas un lien") == ""
    with pytest.raises(ValueError):
        notion.save("mauvais", None)


def test_markdown_vers_blocs_notion():
    md = ("# Titre\n\nUn **mot clé** et `code` et [un lien](https://example.com).\n\n## Partie\n- point\n"
          "1. étape\n> citation\n\n![Photo 1](images/001.jpg)\n\n```python\nx = 1\n```\n---\n| a | b |\n| 1 | 2 |\n")
    blocks = notion.markdown_blocks(md)
    kinds = [b.get("type", "image-locale") for b in blocks]
    assert kinds == ["heading_1", "paragraph", "heading_2", "bulleted_list_item", "numbered_list_item", "quote",
                     "image-locale", "code", "divider", "code"]
    para = blocks[1]["paragraph"]["rich_text"]
    assert any(p.get("annotations") == {"bold": True} and p["text"]["content"] == "mot clé" for p in para)
    assert any(p["text"].get("link") == {"url": "https://example.com"} for p in para)
    assert blocks[6] == {"_local": "images/001.jpg", "caption": "Photo 1"}
    long = notion.rich_text("x" * 5000)
    assert len(long) == 3 and all(len(p["text"]["content"]) <= 2000 for p in long)


# ---------------------------------------------------------------- sauvegarde
def test_sauvegarde_des_notes_avec_liens(note, tmp_path, monkeypatch):
    nid = note["id"]
    notes.add_photo(nid, JPEG, 1)
    monkeypatch.setattr(maintenance, "backups_dir", lambda: tmp_path / "backups")
    (tmp_path / "backups").mkdir()
    first = tmp_path / "backups" / "2026-12-14"
    first.mkdir()
    n = maintenance._copy_notes(tmp_path / "backups", "2026-12-14", first)
    assert n >= 2 and (first / "Prises de notes" / nid / "images" / "001.jpg").read_bytes() == JPEG
    second = tmp_path / "backups" / ".2026-12-15.tmp"
    second.mkdir()
    maintenance._copy_notes(tmp_path / "backups", "2026-12-15", second)
    a = (first / "Prises de notes" / nid / "images" / "001.jpg").stat()
    b = (second / "Prises de notes" / nid / "images" / "001.jpg").stat()
    assert a.st_ino == b.st_ino or os.name == "nt"   # même fichier : pas de place en plus


def test_envoi_vers_notion_avec_photo(note, monkeypatch):
    """Page créée sous la page choisie, photo envoyée par l'API de fichiers, blocs par lots de 90."""
    import httpx

    nid = note["id"]
    notes.add_photo(nid, JPEG, 3)
    md = "# Titre\n\nIntro\n\n![Photo 1](images/001.jpg)\n\n![Hors du dossier](../../etc/passwd)\n" + \
         "".join(f"- point {i}\n" for i in range(150))
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        assert request.headers["Authorization"] == "Bearer ntn_" + "b" * 40
        if request.url.path == "/v1/file_uploads":
            return httpx.Response(200, json={"id": "up1"})
        if request.url.path == "/v1/file_uploads/up1/send":
            assert b"filename=\"001.jpg\"" in request.content
            return httpx.Response(200, json={"id": "up1", "status": "uploaded"})
        if request.url.path == "/v1/pages":
            body = __import__("json").loads(request.content)
            assert body["parent"] == {"page_id": "0123456789abcdef0123456789abcdef"}
            assert body["properties"]["title"]["title"][0]["text"]["content"] == "Cours"
            kinds = [c["type"] for c in body["children"]]
            assert kinds[:2] == ["paragraph", "image"] and len(kinds) == 90   # le # Titre n'est pas répété
            assert body["children"][1]["image"]["file_upload"] == {"id": "up1"}
            return httpx.Response(200, json={"id": "page1", "url": "https://www.notion.so/page1"})
        if request.url.path == "/v1/blocks/page1/children":
            return httpx.Response(200, json={})
        return httpx.Response(404, json={"message": "inconnu"})

    real = httpx.AsyncClient
    monkeypatch.setattr(notion.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(notion, "config", lambda: {"token": "ntn_" + "b" * 40,
                                                   "parent": "0123456789abcdef0123456789abcdef"})
    url = asyncio.run(notion.export("Cours", md, notes.root() / nid))
    assert url == "https://www.notion.so/page1"
    assert ("PATCH", "/v1/blocks/page1/children") in calls     # 152 blocs : un second lot
    assert sum(1 for c in calls if c[1] == "/v1/file_uploads") == 1   # le chemin hors du dossier est ignoré


def test_notion_jeton_refuse_message_clair(monkeypatch, tmp_path):
    import httpx

    real = httpx.AsyncClient
    monkeypatch.setattr(notion.httpx, "AsyncClient", lambda **kw: real(
        transport=httpx.MockTransport(lambda r: httpx.Response(401, json={"message": "API token is invalid."})),
        **kw))
    monkeypatch.setattr(notion, "config", lambda: {"token": "ntn_" + "c" * 40,
                                                   "parent": "0123456789abcdef0123456789abcdef"})
    with pytest.raises(RuntimeError, match="Jeton Notion refusé"):
        asyncio.run(notion.export("x", "texte", tmp_path))


def test_alerte_quand_la_note_est_prete(note, monkeypatch):
    nid = note["id"]
    monkeypatch.setattr(notes, "transcribe", _segments_ok(nid))

    async def claude(prompt):
        return "# Ok"

    got: list = []

    async def ready(*args):
        got.append(args)

    monkeypatch.setattr(notes, "_write_with_claude", claude)
    monkeypatch.setattr(notes, "_on_ready", ready)
    asyncio.run(notes.process(nid))
    assert got == [(nid, note["title"], True, "")]


NODE = __import__("shutil").which("node")


@pytest.mark.skipif(not NODE, reason="Node requis")
def test_actions_de_la_note_pour_la_todo(tmp_path):
    import json
    import subprocess
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "livekit_app/components/studio/notes/actions.ts"
    (tmp_path / "actions.ts").write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    md = ("# Réunion\n\n## Décisions\n- On abandonne le partage vidéo\n\n## Actions\n"
          "- **Léa** prépare la page et envoie le brouillon **vendredi**.\n- À faire : appeler Marie demain\n"
          "- Responsables :\n\n## À retenir et à faire\n1. ⚠️ Relire le **chapitre 4**\n"
          "- Léa prépare la page et envoie le brouillon vendredi.\n\n## Questions pour réviser\n1. Pourquoi ?\n")
    (tmp_path / "essai.mts").write_text(
        "import { noteActions } from './actions.ts';\nconsole.log(JSON.stringify(noteActions(" + json.dumps(md) + ")));",
        encoding="utf-8")
    p = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    if p.returncode and "strip-types" in p.stderr:
        pytest.skip("Node trop ancien")
    assert p.returncode == 0, p.stderr
    # Une section « Actions » existe : elle seule (pas les rappels de « À retenir »).
    assert json.loads(p.stdout) == ["Léa prépare la page et envoie le brouillon vendredi.",
                                    "appeler Marie demain"]
    (tmp_path / "essai2.mts").write_text(
        "import { noteActions } from './actions.ts';\nconsole.log(JSON.stringify(noteActions("
        + json.dumps("# Cours\n\n## À retenir et à faire\n1. ⚠️ Relire le **chapitre 4**\n- Exercices 12 et 13\n")
        + ")));", encoding="utf-8")
    p = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai2.mts")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert json.loads(p.stdout) == ["Relire le chapitre 4", "Exercices 12 et 13"]   # cours : « À retenir »


def test_apercu_sans_markdown(note):
    (notes.root() / note["id"] / "note.md").write_text(
        "# Titre\n\nLa **Révolution** commence en `1789`, voir [le cours](https://x.fr).\n", encoding="utf-8")
    row = next(n for n in notes.listing() if n["id"] == note["id"])
    assert row["excerpt"] == "La Révolution commence en 1789, voir le cours."
