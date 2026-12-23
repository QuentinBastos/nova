"""Notes : pages écrites en Markdown (sous-pages, favoris, liens, corbeille), enregistrement par morceaux, photos,
transcription, rédaction par l'IA, sauvegarde."""

import asyncio
import os

import pytest
from fastapi.testclient import TestClient

from backend import devices, maintenance, notes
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
    _wipe(meta["id"])


def _wipe(nid):
    """Efface pour de bon (page, sous-pages, corbeille) : rien ne reste d'un test à l'autre."""
    try:
        notes._update(nid, step="done")
        notes.delete(nid)
    except (notes.NoteNotFound, ValueError):
        pass
    try:
        notes.purge(nid)
    except notes.NoteNotFound:
        pass


@pytest.fixture
def page():
    made: list[str] = []

    def make(title="Page", **kw):
        meta = notes.create(title, source="texte", **kw)
        made.append(meta["id"])
        return meta

    yield make
    for nid in reversed(made):
        _wipe(nid)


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
    assert [p.read_bytes() for p, _n, _l in notes._assemble(nid)] == [b"AAABBBCCC"]


def test_morceau_manquant_ne_bloque_pas(note):
    nid = note["id"]
    notes.add_chunk(nid, 0, b"AAA")
    notes.add_chunk(nid, 2, b"CCC")
    # Format inconnu : rien à recoller proprement, la suite est mise bout à bout (comme avant).
    assert [(p.read_bytes(), n) for p, n, _l in notes._assemble(nid)] == [(b"AAACCC", 2)]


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


def _process(nid):
    """Comme la file : la note est d'abord « en attente », puis traitée."""
    notes._update(nid, step="queued")
    asyncio.run(notes.process(nid))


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
    _process(nid)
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
    _process(nid)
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
    _process(nid)
    meta = notes.read(nid)
    assert meta["step"] == "error" and "PC en veille" in meta["error"]
    # Relance de la seule rédaction : la transcription reste.
    monkeypatch.setattr(notes, "_write_locally", lambda p: asyncio.sleep(0, "# Enfin"))

    async def boom(_nid):
        raise AssertionError("pas de nouvelle transcription")

    monkeypatch.setattr(notes, "transcribe", boom)
    notes.retry(nid, "writing")
    notes.queue().get_nowait()
    _process(nid)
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
        assert native.delete(f"/api/notes/{nid}").json() == {"trashed": 1}
    assert not (notes.root() / nid).exists() and (notes.trash_root() / nid).exists()
    assert native.delete(f"/api/notes/trash/{nid}").json() == {"purged": 1}
    assert not (notes.trash_root() / nid).exists() and not (notes.audio_root() / nid).exists()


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
    _process(nid)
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


# ---------------------------------------------------------------- pages écrites (façon Notion)
def test_page_ecrite_prete_tout_de_suite(page):
    p = page("Idées de vacances", markdown="- Lisbonne\n- [ ] réserver")
    assert p["step"] == "done" and p["source"] == "texte" and p["parent"] is None
    assert not (notes.audio_root() / p["id"]).exists()
    # Le titre est en tête du fichier (trouvé par la recherche de Nova), pas dans le corps montré au Studio.
    assert (notes.root() / p["id"] / "note.md").read_text(encoding="utf-8").startswith("# Idées de vacances\n\n- Lisbonne")
    assert notes.detail(p["id"])["markdown"] == "- Lisbonne\n- [ ] réserver"
    notes.save_markdown(p["id"], "Texte modifié")
    notes.rename(p["id"], "Vacances 2027", None)
    assert (notes.root() / p["id"] / "note.md").read_text(encoding="utf-8") == "# Vacances 2027\n\nTexte modifié"
    assert notes.detail(p["id"])["markdown"] == "Texte modifié"
    row = next(n for n in notes.listing() if n["id"] == p["id"])
    assert row["excerpt"] == "Texte modifié" and row["source"] == "texte"
    with pytest.raises(ValueError):
        notes.finish(p["id"])
    with pytest.raises(ValueError):
        notes.retry(p["id"], "writing")


def test_page_sans_titre(page):
    assert page("")["title"] == "Sans titre"


def test_sous_pages_sans_boucle(page):
    a = page("Cours")
    b = page("Chapitre 1", parent=a["id"])
    c = page("Exercices", parent=b["id"])
    assert b["parent"] == a["id"]
    with pytest.raises(ValueError):
        notes.set_props(a["id"], parent=c["id"], move=True)       # dans sa propre sous-page
    with pytest.raises(ValueError):
        notes.set_props(a["id"], parent=a["id"], move=True)
    with pytest.raises(ValueError, match="parente"):
        page("Orpheline", parent="20990101-0000-x-000000")
    assert notes.set_props(c["id"], parent=None, move=True)["parent"] is None
    assert notes.set_props(c["id"], parent=a["id"], move=True)["parent"] == a["id"]
    meta = notes.set_props(c["id"], favorite=True, icon="📘")
    assert meta["favorite"] and meta["icon"] == "📘"


def test_corbeille_avec_sous_pages_et_restauration(page):
    a = page("Projet")
    b = page("Réunion 1", parent=a["id"])
    c = page("Annexe", parent=b["id"])
    assert notes.delete(a["id"]) == 3
    ids = {n["id"] for n in notes.listing()}
    assert not ids & {a["id"], b["id"], c["id"]}
    trash = notes.trash_listing()
    row = next(t for t in trash if t["id"] == a["id"])
    assert row["subpages"] == 2 and not any(t["id"] == b["id"] for t in trash)   # une ligne par suppression
    with pytest.raises(notes.NoteNotFound):
        notes.detail(b["id"])
    notes.restore(a["id"])
    assert notes.read(c["id"])["parent"] == b["id"] and notes.read(a["id"]).get("trashed") is None
    # Sous-page supprimée seule puis parente supprimée pour de bon : elle revient à la racine.
    notes.delete(c["id"])
    notes.delete(b["id"])
    notes.purge(b["id"])
    assert notes.restore(c["id"])["parent"] is None


def test_corbeille_videe_apres_30_jours(page):
    a = page("Vieille page")
    notes.delete(a["id"])
    meta_path = notes.trash_root() / a["id"] / "note.json"
    import json
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["trashed"] -= 31 * 86400
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    assert not any(t["id"] == a["id"] for t in notes.trash_listing())
    assert not (notes.trash_root() / a["id"]).exists()


def test_recherche_plein_texte_sans_accents(page, note):
    a = page("Recette", markdown="Faire revenir les oignons, puis ajouter la crème fraîche.\n\nCuisson 20 minutes.")
    (notes.root() / note["id"] / "transcription.md").write_text("# T\n\n**[00:10]** La mitochondrie produit l'énergie.",
                                                                encoding="utf-8")
    hits = {h["id"]: h["snippet"] for h in notes.search("CREME fraiche")}
    assert a["id"] in hits and "crème fraîche" in hits[a["id"]]
    assert note["id"] in {h["id"] for h in notes.search("mitochondrie")}
    assert a["id"] in {h["id"] for h in notes.search("recette")}            # le titre compte aussi
    assert notes.search("   ") == []
    b = page("Liens", markdown="Voir [la recette](?view=notes&note=20261215-0101-x-abcdef) pour ce soir.")
    snip = next(h["snippet"] for h in notes.search("ce soir") if h["id"] == b["id"])
    assert "la recette pour ce soir" in snip and "view=notes" not in snip
    assert not notes.search("introuvable-xyz")


def test_liens_entre_pages_et_retroliens(page):
    a = page("Sommaire")
    b = page("Détail", markdown=f"Voir [Sommaire](?view=notes&note={a['id']})")
    assert notes.detail(a["id"])["backlinks"] == [{"id": b["id"], "title": "Détail", "icon": ""}]
    assert notes.detail(b["id"])["backlinks"] == []


def test_dupliquer(page):
    a = page("Modèle de réunion", markdown="## Ordre du jour\n- ")
    notes.add_photo(a["id"], PNG, None)
    notes.set_props(a["id"], favorite=True)
    copy = notes.duplicate(a["id"])
    again = notes.duplicate(a["id"])   # dupliquée deux fois : pas deux pages au même titre
    try:
        assert again["title"] == "Modèle de réunion (copie 2)"
        third = notes.duplicate(copy["id"])   # copie d'une copie : numérotée, pas « (copie) (copie) »
        assert third["title"] == "Modèle de réunion (copie 3)"
        _wipe(third["id"])
        assert copy["title"] == "Modèle de réunion (copie)" and not copy["favorite"]
        assert notes.detail(copy["id"])["markdown"] == "## Ordre du jour\n- "
        assert (notes.root() / copy["id"] / "images" / "001.png").is_file()
    finally:
        _wipe(copy["id"])
        _wipe(again["id"])


def test_api_pages(native, page):
    r = native.post("/api/notes", json={"title": "Journal", "source": "texte", "markdown": "Bonjour", "icon": "📓"})
    assert r.status_code == 200
    nid = r.json()["id"]
    try:
        child = native.post("/api/notes", json={"title": "Lundi", "source": "texte", "parent": nid}).json()
        assert child["parent"] == nid
        assert native.post("/api/notes", json={"source": "texte", "parent": "../x"}).status_code == 400
        r = native.patch(f"/api/notes/{nid}", json={"favorite": True})
        assert r.json()["favorite"] and r.json()["parent"] is None
        # « parent » absent : la page ne bouge pas ; présent et nul : à la racine.
        assert native.patch(f"/api/notes/{child['id']}", json={"icon": "🌤"}).json()["parent"] == nid
        assert native.patch(f"/api/notes/{child['id']}", json={"parent": None}).json()["parent"] is None
        assert native.patch(f"/api/notes/{nid}", json={"parent": nid}).status_code == 400
        assert any(h["id"] == nid for h in native.get("/api/notes/search?q=bonjour").json()["hits"])
        dup = native.post(f"/api/notes/{nid}/duplicate", headers={"X-Nova": "1"}).json()
        _wipe(dup["id"])
        native.patch(f"/api/notes/{child['id']}", json={"parent": nid})
        assert native.delete(f"/api/notes/{nid}").json() == {"trashed": 2}
        trash = native.get("/api/notes/trash").json()
        assert trash["days"] == 30 and any(t["id"] == nid and t["subpages"] == 1 for t in trash["pages"])
        r = native.post(f"/api/notes/trash/{nid}/restore", headers={"X-Nova": "1"})
        assert r.status_code == 200 and native.get(f"/api/notes/{child['id']}").json()["parent"] == nid
        assert native.post("/api/notes/trash/20990101-0000-x-000000/restore",
                           headers={"X-Nova": "1"}).status_code == 404
    finally:
        _wipe(nid)
        _wipe(child["id"])


@pytest.mark.skipif(not NODE, reason="Node requis")
def test_editeur_markdown(tmp_path):
    """Listes qui continuent, sortie de liste, cases à cocher, commandes « / », liens de pages, import."""
    import json
    import subprocess
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "livekit_app/components/studio/notes"
    for name in ("mdEdit.ts", "actions.ts"):
        (tmp_path / name).write_text((src / name).read_text(encoding="utf-8"), encoding="utf-8")
    script = """
import * as m from './mdEdit.ts';
import { noteActions } from './actions.ts';
const out: Record<string, unknown> = {};
const end = (v: string) => [v, v.length, v.length] as const;
out.task = m.continueList(...end('- [x] fait'));
out.num = m.continueList(...end('3. trois'));
out.exit = m.continueList(...end('- [ ] a\\n- [ ] '));
out.outdent = m.continueList(...end('- a\\n  - '));
out.plain = m.continueList(...end('texte'));
out.indent = m.indentLines('- a\\n- b', 0, 7, false).value;
out.bold = m.toggleWrap('un mot ici', 4, 4, '**').value;
out.unbold = m.toggleWrap('un **mot** ici', 6, 6, '**').value;
out.toggle = m.toggleTask('- [ ] a\\n```\\n- [ ] code\\n```\\n- [x] b', 1);
out.count = m.taskCount('- [ ] a\\n- [x] b\\n```\\n- [x] c\\n```');
out.slash = m.slashQuery('ab /tab', 7);
out.url = m.slashQuery('http://x', 8);
out.link = m.linkQuery('voir [[Som', 10);
out.cmd = m.filterCommands('cocher').map((c) => c.key);
out.block = m.replaceRange('ab /ta', 3, 6, '# ¦', true);
out.afterList = m.replaceRange('- a\\n', 4, 4, '![x](images/001.png)¦', true).value;
out.listAfterList = m.replaceRange('- a\\n', 4, 4, '- [ ] ¦', true).value;
out.id = m.noteIdFromHref('http://h/?view=notes&note=20261215-1010-a-abc123');
out.imported = m.splitImported('\\uFEFF# Mon titre\\r\\n\\r\\nCorps', 'x.md');
const P = '/backend/api/notes/X/files/';
out.file = [
  m.editorToFile('```js\\n* x\\n```\\n* y', P),
  m.editorToFile('- a\\n  ```\\n  * glob\\n  ```\\n* b', P),
  m.editorToFile('```html\\n<br />\\n\\n```', P),
  m.editorToFile('a\\n\\n<br />\\n\\nb', P),
  m.editorToFile('![i](' + P + '001.png) [A](?view=notes\\\\&note=1)', P),
  m.editorToFile('a\\n\\n<br />', P),
];
out.actions = noteActions('- [ ] appeler Léa\\n- [x] fait\\n- idée');
console.log(JSON.stringify(out));
"""
    (tmp_path / "essai.mts").write_text(script, encoding="utf-8")
    p = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    if p.returncode and "strip-types" in p.stderr:
        pytest.skip("Node trop ancien")
    assert p.returncode == 0, p.stderr
    r = json.loads(p.stdout)
    assert r["task"]["value"] == "- [x] fait\n- [ ] "
    assert r["num"]["value"] == "3. trois\n4. "
    assert r["exit"]["value"] == "- [ ] a\n\n"          # ligne vide : le paragraphe suivant sort de la liste
    assert r["outdent"]["value"] == "- a\n- "
    assert r["plain"] is None
    assert r["indent"] == "  - a\n  - b"
    assert r["bold"] == "un **mot** ici" and r["unbold"] == "un mot ici"
    assert r["toggle"].endswith("- [ ] b") and "- [ ] code" in r["toggle"]
    assert r["count"] == {"done": 1, "total": 2}
    assert r["slash"] == {"from": 3, "query": "tab"} and r["url"] is None
    assert r["link"] == {"from": 5, "query": "Som"}
    assert r["cmd"] == ["todo"]
    assert r["block"]["value"] == "ab\n# "
    assert r["afterList"] == "- a\n\n![x](images/001.png)" and r["listAfterList"] == "- a\n- [ ] "
    assert r["id"] == "20261215-1010-a-abc123"
    assert r["imported"] == {"title": "Mon titre", "body": "Corps"}
    assert r["actions"] == ["appeler Léa"]
    # Texte de l'éditeur visuel réécrit pour le fichier : puces « - », sauf dans le code (même en tête ou en retrait).
    assert r["file"][0] == "```js\n* x\n```\n- y"
    assert r["file"][1] == "- a\n  ```\n  * glob\n  ```\n- b"
    assert r["file"][2] == "```html\n<br />\n\n```"
    assert "<br />" not in r["file"][3]
    assert r["file"][4] == "![i](images/001.png) [A](?view=notes&note=1)"
    assert r["file"][5] == "a\n\n"                       # ligne vide en fin de page : sans « <br /> »


# ---------------------------------------------------------------- robustesse de la file et des écritures
def test_note_supprimee_en_attente_n_arrete_pas_la_file(note, monkeypatch):
    """Une note mise à la corbeille avant son tour est sautée ; la suivante est traitée quand même."""
    gone = notes.create("Partie", "")
    nxt = note["id"]
    notes.add_chunk(gone["id"], 0, b"A")
    notes.finish(gone["id"])
    notes.delete(gone["id"])
    async def run():
        task = asyncio.create_task(notes.worker_forever())
        notes._update(nxt, step="queued")
        notes._enqueue(nxt)
        await asyncio.sleep(0.05)
        task.cancel()

    monkeypatch.setattr(notes, "transcribe", _segments_ok(nxt))

    async def claude(prompt):
        return "# Ok"

    monkeypatch.setattr(notes, "_write_with_claude", claude)
    notes._queue = None
    notes._waiting.clear()
    notes._enqueue(gone["id"])
    asyncio.run(run())
    assert notes.read(nxt)["step"] == "done"
    _wipe(gone["id"])


def test_note_traitee_une_seule_fois(note, monkeypatch):
    nid = note["id"]
    calls = []

    async def fake(n):
        calls.append(n)
        return [(0.0, 1.0, "x")]

    async def claude(prompt):
        return "# Ok"

    monkeypatch.setattr(notes, "transcribe", fake)
    monkeypatch.setattr(notes, "_write_with_claude", claude)
    _process(nid)
    asyncio.run(notes.process(nid))      # deuxième entrée dans la file (restaurée entre-temps, par exemple)
    assert calls == [nid]


def test_ecritures_en_parallele_sans_perte(page):
    """Titre, corps, favori et images en même temps (enregistrement au fil de la frappe) : rien ne se perd."""
    from concurrent.futures import ThreadPoolExecutor

    p = page("Départ")
    nid = p["id"]
    with ThreadPoolExecutor(8) as pool:
        jobs = [pool.submit(notes.save_markdown, nid, f"texte {i}") for i in range(30)]
        jobs += [pool.submit(notes.rename, nid, f"Titre {i}", None) for i in range(10)]
        jobs += [pool.submit(notes.set_props, nid, favorite=bool(i % 2)) for i in range(10)]
        jobs += [pool.submit(notes.add_photo, nid, PNG, None) for _ in range(6)]
        for j in jobs:
            j.result()
    meta = notes.read(nid)
    assert len(meta["photos"]) == 6 and len({ph["file"] for ph in meta["photos"]}) == 6
    md = (notes.root() / nid / "note.md").read_text(encoding="utf-8")
    assert md.startswith(f"# {meta['title']}\n\ntexte ")
    assert not list((notes.root() / nid).glob("*.tmp")) and not list((notes.root() / nid).glob(".*.tmp"))


def test_reprise_au_demarrage_remet_en_file(note):
    nid = note["id"]
    notes._update(nid, step="transcribing")
    notes._queue = None
    notes._waiting.clear()
    assert notes.resume_pending() >= 1
    assert notes.read(nid)["step"] == "queued"
    notes._queue = None
    notes._waiting.clear()


def test_etat_des_notes_hors_de_la_recherche(note, tmp_path):
    from backend import memory

    store = memory.MemoryStore(tmp_path / "m.sqlite3", settings.memory_path, "http://127.0.0.1:9", "x")
    found = store._scan()
    assert not any(k.endswith("note.json") and k.startswith("Prises de notes/") for k in found)


def test_conflit_entre_deux_appareils(page, native):
    p = page("Partagée", markdown="v0")
    nid = p["id"]
    rev = native.get(f"/api/notes/{nid}").json().get("rev", 0)
    r = native.patch(f"/api/notes/{nid}", json={"markdown": "téléphone", "base_rev": rev})
    assert r.status_code == 200 and r.json()["rev"] == rev + 1
    # Le Mac avait ouvert la version d'avant : son envoi est refusé, rien n'est écrasé.
    r = native.patch(f"/api/notes/{nid}", json={"markdown": "Mac", "base_rev": rev})
    assert r.status_code == 409
    assert notes.detail(nid)["markdown"] == "téléphone"
    # « Garder ma version » : envoi sans version, il passe.
    assert native.patch(f"/api/notes/{nid}", json={"markdown": "Mac"}).status_code == 200
    assert notes.detail(nid)["markdown"] == "Mac"


def test_sous_page_restauree_avant_sa_parente_y_retourne(page):
    a = page("Projet")
    b = page("Réunion 1", parent=a["id"])
    notes.delete(b["id"])
    notes.delete(a["id"])
    assert notes.restore(b["id"])["parent"] is None          # parente encore à la corbeille : à la racine
    notes.restore(a["id"])
    assert notes.read(b["id"])["parent"] == a["id"]           # la parente revenue reprend sa sous-page
    # Rangée à la main entre-temps : elle reste où on l'a mise.
    c = page("Annexe", parent=a["id"])
    notes.delete(c["id"])
    notes.delete(a["id"])
    notes.restore(c["id"])
    notes.set_props(c["id"], parent=None, move=True)
    notes.restore(a["id"])
    assert notes.read(c["id"])["parent"] is None
    # Remise à la corbeille avant le retour de sa parente : elle la retrouve à sa propre restauration.
    d = page("Notes", parent=a["id"])
    notes.delete(d["id"])
    notes.delete(a["id"])
    notes.restore(d["id"])
    notes.delete(d["id"])
    notes.restore(a["id"])
    assert notes.restore(d["id"])["parent"] == a["id"]


def test_retour_sous_la_parente_sans_boucle(page):
    """Relecture : P > A > B ; B puis A supprimées ; B restaurée (racine) ; P rangée sous B ; A restaurée (sous P).
    Remettre B sous A ferait B → A → P → B : B reste à la racine, et l'arbre reste visible."""
    p = page("P")
    a = page("A", parent=p["id"])
    b = page("B", parent=a["id"])
    notes.delete(b["id"])
    notes.delete(a["id"])
    notes.restore(b["id"])
    notes.set_props(p["id"], parent=b["id"], move=True)
    notes.restore(a["id"])
    assert notes.read(b["id"])["parent"] is None
    assert notes.read(a["id"])["parent"] == p["id"] and notes.read(p["id"])["parent"] == b["id"]
    racines = {n["id"] for n in notes.listing() if not n.get("parent")}
    assert b["id"] in racines


def test_copie_d_une_page_en_attente_ne_suit_pas_sa_parente(page):
    a = page("A")
    b = page("B", parent=a["id"])
    notes.delete(b["id"])
    notes.delete(a["id"])
    notes.restore(b["id"])
    copie = notes.duplicate(b["id"])
    try:
        notes.restore(a["id"])
        assert notes.read(b["id"])["parent"] == a["id"] and notes.read(copie["id"])["parent"] is None
    finally:
        _wipe(copie["id"])   # pas créée par la fixture : elle resterait pour les tests suivants
