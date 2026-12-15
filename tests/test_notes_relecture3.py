"""Notes, troisième relecture : icônes faites de plusieurs points de code (👩‍💻, 🇫🇷, 👍🏽, 1️⃣), photos au-delà de
999, page créée par l'IA sous le verrou des écritures du backend, corbeille restaurable depuis le Studio, titres sans
caractère de contrôle, page ouverte gardée dans l'adresse."""

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import notes
from mcp_servers import work_tools

ROOT = Path(__file__).resolve().parents[1]
JPEG = b"\xff\xd8\xff\xe0" + b"0" * 100
NODE = shutil.which("node")
EMOJIS = ["👩‍💻", "🇫🇷", "👍🏽", "1️⃣", "👨‍👩‍👧‍👦", "🏴󠁧󠁢󠁳󠁣󠁴󠁿", "❤️", "👩🏻‍❤️‍💋‍👨🏼"]


def _fn(tool):
    return getattr(tool, "fn", tool)


@pytest.fixture
def native():
    from backend.main import app

    return TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")


def _wipe(nid):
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


# ---------------------------------------------------------------- icônes


@pytest.mark.parametrize("emoji", EMOJIS)
def test_emoji_entier_un_seul_caractere(emoji):
    assert notes.graphemes(emoji) == [emoji]
    assert notes._clean_icon(emoji) == emoji


def test_decoupe_entre_deux_emojis():
    assert notes.graphemes("🇫🇷🇩🇪") == ["🇫🇷", "🇩🇪"]
    assert notes.graphemes("éa") == ["é", "a"]
    # 10 × 👩‍💻 (3 points de code chacun) : 10 tiennent en 32 points de code, jamais un morceau d'emoji.
    long = "👩‍💻" * 12
    clipped = notes._clean_icon(long)
    assert clipped == "👩‍💻" * 10 and len(clipped) <= notes.ICON_MAX
    # Coupe juste avant la limite : l'emoji suivant serait coupé, il part en entier.
    assert notes._clean_icon("a" * 30 + "👩‍💻") == "a" * 30
    assert notes._clean_icon(" 📝\x00\n") == "📝"


@pytest.mark.parametrize("emoji", EMOJIS)
def test_icone_gardee_entiere_par_l_api(native, page, emoji):
    r = native.post("/api/notes", json={"title": "Icône", "source": "texte", "icon": emoji})
    assert r.status_code == 200
    nid = r.json()["id"]
    try:
        assert r.json()["icon"] == emoji
        r = native.patch(f"/api/notes/{nid}", json={"icon": "📝" + emoji})
        assert r.status_code == 200 and r.json()["icon"] == "📝" + emoji
        assert notes.titles()[nid]["icon"] == "📝" + emoji
    finally:
        _wipe(nid)


def test_icone_longue_coupee_sans_casser(native, page):
    p = page("Longue")
    r = native.patch(f"/api/notes/{p['id']}", json={"icon": "🇫🇷" * 20})   # 40 points de code
    assert r.status_code == 200
    assert r.json()["icon"] == "🇫🇷" * 16


@pytest.mark.skipif(not NODE, reason="Node requis")
def test_icone_coupee_par_le_studio(tmp_path):
    src = ROOT / "livekit_app/components/studio/notes/mdEdit.ts"
    (tmp_path / "mdEdit.ts").write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    cases = [*EMOJIS, "👩‍💻" * 12, "a" * 30 + "👩‍💻", " 📝\u0000\n", "🇫🇷" * 20]
    (tmp_path / "essai.mts").write_text(
        "import { clipIcon, validNoteId } from './mdEdit.ts';\n"
        f"const cases = {json.dumps(cases)};\n"
        "console.log(JSON.stringify({icons: cases.map((c) => clipIcon(c)),"
        " ids: [validNoteId('20261215-1200-anglais-abc123'), validNoteId('../x'), validNoteId(3)]}));",
        encoding="utf-8")
    p = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    if p.returncode and "strip-types" in p.stderr:
        pytest.skip("Node trop ancien")
    assert p.returncode == 0, p.stderr
    out = json.loads(p.stdout)
    # Même résultat que le backend : un emoji n'est jamais coupé, ni d'un côté ni de l'autre.
    assert out["icons"] == [notes._clean_icon(c) for c in cases]
    assert out["icons"][: len(EMOJIS)] == EMOJIS
    assert out["ids"] == ["20261215-1200-anglais-abc123", None, None]


# ---------------------------------------------------------------- photos au-delà de 999


@pytest.fixture
def recording():
    meta = notes.create("Cours très illustré", "Arts")
    yield meta
    _wipe(meta["id"])


def test_photo_1000_et_suivantes(native, recording):
    nid = recording["id"]
    images = notes.root() / nid / "images"
    # 999 photos déjà prises (anciens noms à 3 chiffres) : fichiers et liste simulés pour aller vite.
    old = [{"file": f"{n:03d}.jpg", "at": float(n)} for n in range(1, 1000)]
    for p in (old[0], old[-1]):
        (images / p["file"]).write_bytes(JPEG)
    notes._update(nid, photos=old)
    meta = notes.add_photo(nid, JPEG, 1000.0)
    assert meta["photos"][-1]["file"] == "1000.jpg"
    meta = notes.add_photo(nid, JPEG, 1001.0)
    assert meta["photos"][-1]["file"] == "1001.jpg"
    # Servies au Studio, anciennes comme nouvelles.
    for name in ("001.jpg", "999.jpg", "1000.jpg", "1001.jpg"):
        assert native.get(f"/api/notes/{nid}/files/{name}").status_code == 200, name
    # Rangées dans l'ordre des numéros (« 1000 » après « 999 »), pas dans l'ordre alphabétique.
    names = ["1000.jpg", "999.jpg", "001.jpg", "1001.jpg"]
    assert sorted(names, key=notes.photo_number) == ["001.jpg", "999.jpg", "1000.jpg", "1001.jpg"]
    assert [p["file"] for p in meta["photos"]] == sorted((p["file"] for p in meta["photos"]), key=notes.photo_number)


def test_photo_numero_suivant_le_plus_grand(recording):
    """Liste trouée (photo retirée à la main) : le numéro suivant ne réécrit jamais une photo existante."""
    nid = recording["id"]
    notes._update(nid, photos=[{"file": "001.jpg", "at": 0.0}, {"file": "005.jpg", "at": 1.0}])
    assert notes.add_photo(nid, JPEG, 2.0)["photos"][-1]["file"] == "006.jpg"


@pytest.mark.parametrize("bad", ["1.jpg", "12.jpg", "123456.jpg", "1000.exe", "../1000.jpg", "1000.jpg\n"])
def test_noms_de_photo_refuses(recording, bad):
    with pytest.raises(notes.NoteNotFound):
        notes.file_path(recording["id"], bad)


def test_studio_affiche_les_photos_a_4_chiffres():
    for f in ("NotesView.tsx", "RichEditor.tsx"):
        src = (ROOT / "livekit_app/components/studio/notes" / f).read_text(encoding="utf-8")
        assert "\\d{3,5}\\." in src and "\\d{3}\\." not in src, f


# ---------------------------------------------------------------- note_create sous le verrou du backend


class _Resp:
    def __init__(self, body: bytes):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False

    def close(self):
        pass


def test_note_create_hors_backend_passe_par_le_backend(native, page, monkeypatch):
    """Serveur MCP lancé par Claude Code (autre processus) : la page est créée par le backend, sous son verrou."""
    import urllib.request

    parent = page("Cours")
    sent = []

    def via_backend(req, timeout=0):
        sent.append((req.full_url, json.loads(req.data)))
        r = native.post("/api/notes", json=json.loads(req.data))
        assert r.status_code == 200
        return _Resp(r.content)

    monkeypatch.setattr(urllib.request, "urlopen", via_backend)
    monkeypatch.delitem(sys.modules, "backend.main", raising=False)
    made = _fn(work_tools.note_create)(title="Anglais", markdown="- apple", parent="Cours")
    try:
        assert sent and sent[0][0].endswith("/api/notes")
        assert sent[0][1] == {"title": "Anglais", "markdown": "- apple", "parent": parent["id"], "source": "texte"}
        assert made["parent"] == parent["id"] and notes.read(made["id"])["title"] == "Anglais"
        assert notes.detail(made["id"])["markdown"] == "- apple"
    finally:
        _wipe(made["id"])


def test_note_create_backend_coupe_ou_lent(page, monkeypatch):
    import urllib.error
    import urllib.request

    before = {m["id"] for m in notes.listing()}

    def slow(*_a, **_k):
        raise urllib.error.URLError(TimeoutError("timed out"))

    monkeypatch.setattr(urllib.request, "urlopen", slow)
    with pytest.raises(ValueError, match="incertaine"):
        work_tools._create_via_backend("Lente", "", None)
    assert {m["id"] for m in notes.listing()} == before   # rien créé ici (le backend l'a peut-être fait)

    def refused(*_a, **_k):
        raise urllib.error.URLError(ConnectionRefusedError(61, "refused"))

    monkeypatch.setattr(urllib.request, "urlopen", refused)
    meta = work_tools._create_via_backend("Hors ligne", "texte", None)   # Nova coupé : création directe
    try:
        assert notes.detail(meta["id"])["markdown"] == "texte"
    finally:
        _wipe(meta["id"])


def test_note_create_erreur_du_backend_lisible(monkeypatch):
    import io
    import urllib.error
    import urllib.request

    def bad(req, timeout=0):
        raise urllib.error.HTTPError(req.full_url, 400, "Bad", {},
                                     io.BytesIO(b'{"detail": "Page parente introuvable"}'))

    monkeypatch.setattr(urllib.request, "urlopen", bad)
    with pytest.raises(ValueError, match="Page parente introuvable"):
        work_tools._create_via_backend("X", "", "20990101-0000-x-000000")


def test_note_create_dans_le_backend_garde_le_verrou(page, monkeypatch):
    """Dans le backend : création directe (notes.create tient le verrou), aucun appel réseau."""
    import threading
    import urllib.request

    import backend.main  # noqa: F401

    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("réseau")))
    monkeypatch.setattr(work_tools, "_notes_changed", lambda: None)
    done = threading.Event()
    out = {}

    def run():
        out["meta"] = _fn(work_tools.note_create)(title="Pendant", markdown="")
        done.set()

    with notes._mutex:
        t = threading.Thread(target=run)
        t.start()
        assert not done.wait(0.3)   # attend que le Studio ait fini d'écrire
    t.join(5)
    assert done.is_set()
    _wipe(out["meta"]["id"])


# ---------------------------------------------------------------- corbeille


def test_corbeille_liste_restaure_et_efface(native, page):
    p = page("À jeter")
    sub = page("Sous-page", parent=p["id"])
    assert native.delete(f"/api/notes/{p['id']}").status_code == 200
    r = native.get("/api/notes/trash")
    assert r.status_code == 200 and r.json()["days"] == notes.TRASH_DAYS
    row = next(x for x in r.json()["pages"] if x["id"] == p["id"])
    assert row["title"] == "À jeter" and row["subpages"] == 1 and time.time() - row["trashed"] < 60
    assert not any(x["id"] == sub["id"] for x in r.json()["pages"])   # revient avec sa parente
    assert native.post(f"/api/notes/trash/{p['id']}/restore", headers={"X-Nova": "1"}).status_code == 200
    assert notes.read(sub["id"])["parent"] == p["id"]
    assert native.delete(f"/api/notes/{p['id']}").status_code == 200
    assert native.delete(f"/api/notes/trash/{p['id']}").json() == {"purged": 2}
    assert native.post(f"/api/notes/trash/{p['id']}/restore", headers={"X-Nova": "1"}).status_code == 404


def test_corbeille_studio_confirme_avant_effacement():
    src = (ROOT / "livekit_app/components/studio/notes/NotesView.tsx").read_text(encoding="utf-8")
    trash = src[src.index("function TrashDialog"):src.index("function PageSheet")]
    assert "Restaurer" in trash and "Supprimer définitivement" in trash and "daysLeft(" in trash
    # Le bouton de la ligne ne fait qu'ouvrir la confirmation ; l'effacement part de la confirmation.
    assert "onClick={() => setPurging(p)}" in trash
    assert trash.index("method: 'DELETE'") > trash.index("{purging && (")


# ---------------------------------------------------------------- titres


@pytest.mark.parametrize("raw,clean", [
    ("Cours\x00 de\x1b[31m maths", "Cours de[31m maths"),
    ("Ligne\nsuivante\ttab", "Ligne suivante tab"),
    ("Sans​espace‮à l'envers", "Sansespaceà l'envers"),
    ("\x00\x01", ""),
])
def test_titre_sans_caractere_de_controle(native, page, raw, clean):
    assert notes._clean_title(raw) == clean
    p = page("Titre")
    r = native.patch(f"/api/notes/{p['id']}", json={"title": raw})
    if clean:
        assert r.status_code == 200 and notes.read(p["id"])["title"] == clean
        assert notes.detail(p["id"])["title"] == clean
    else:
        assert r.status_code == 400   # rien de visible : titre vide refusé
    made = notes.create(raw, source="texte")
    try:
        assert made["title"] == (clean or "Sans titre")
    finally:
        _wipe(made["id"])


# ---------------------------------------------------------------- page ouverte dans l'adresse


def test_page_ouverte_dans_l_adresse():
    nv = (ROOT / "livekit_app/components/studio/notes/NotesView.tsx").read_text(encoding="utf-8")
    studio = (ROOT / "livekit_app/components/studio/NovaStudio.tsx").read_text(encoding="utf-8")
    # Ouvrir une page pousse une entrée d'historique avec son adresse ; le retour arrière la suit.
    assert "window.history.pushState(next, '', url)" in nv and "pageHref(openId)" in nv
    assert "addEventListener('popstate'" in nv
    # Rechargement : l'adresse de la page reste, et la vue relit la page depuis l'historique.
    assert "noteIdFromHref(window.location.href)" in studio
    assert "validNoteId(st.note)" in nv
    # Page supprimée ou inconnue : l'accueil des notes, sans entrée d'historique en plus.
    assert "setOpenId(null, 'replace')" in nv and "onMissing" in nv
    # La vue passe d'abord sur Notes, puis la page s'inscrit dans son entrée d'historique.
    assert studio.index("setView('notes');\n        requestNoteOpen(note);") > 0
