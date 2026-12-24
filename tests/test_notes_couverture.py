"""Couverture d'une page de notes : image à la page (hors de son texte), changée, repositionnée, retirée, rendue."""

import pytest
from fastapi.testclient import TestClient

from backend import notes

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 60
JPEG = b"\xff\xd8\xff\xe0" + b"1" * 60


@pytest.fixture
def native():
    from backend.main import app

    return TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")


@pytest.fixture
def page():
    meta = notes.create("Voyage", source="texte", markdown="Du texte.")
    yield meta["id"]
    for step in (notes.delete, notes.purge):
        try:
            step(meta["id"])
        except notes.NoteNotFound:
            pass


def _envoyer(native, nid, data, name="photo.png"):
    return native.post(f"/api/notes/{nid}/cover", files={"file": (name, data)}, headers={"X-Nova": "1"})


def _images(nid):
    return sorted(p.name for p in (notes._dir(nid) / "images").glob("couverture-*"))


def test_couverture_a_la_page_pas_dans_son_texte(native, page):
    r = _envoyer(native, page, PNG)
    assert r.status_code == 200, r.text
    name = r.json()["cover"]
    d = native.get(f"/api/notes/{page}").json()
    assert d["cover"] == name and d["cover_y"] == 50
    assert d["markdown"].strip() == "Du texte." and d["photos"] == []
    img = native.get(f"/api/notes/{page}/files/{name}")
    assert img.status_code == 200 and img.content == PNG


def test_changee_puis_rendue(native, page):
    un = _envoyer(native, page, PNG).json()["cover"]
    native.patch(f"/api/notes/{page}", json={"cover_y": 20})
    deux = _envoyer(native, page, JPEG, "autre.jpg").json()
    assert deux["cover"] != un and deux["cover"].endswith(".jpg") and deux["cover_y"] == 50
    # « Annuler » : l'image d'avant est encore là.
    r = native.patch(f"/api/notes/{page}", json={"cover": un, "cover_y": 20})
    assert r.status_code == 200 and notes.read(page)["cover"] == un and notes.read(page)["cover_y"] == 20
    # Seules la couverture et celle d'avant restent sur le disque.
    _envoyer(native, page, PNG)
    trois = _envoyer(native, page, PNG).json()["cover"]
    assert len(_images(page)) == 2 and trois in _images(page)


def test_retiree_puis_rendue(native, page):
    name = _envoyer(native, page, PNG).json()["cover"]
    assert native.patch(f"/api/notes/{page}", json={"cover": ""}).status_code == 200
    assert notes.read(page)["cover"] == ""
    assert native.patch(f"/api/notes/{page}", json={"cover": name}).status_code == 200
    assert notes.read(page)["cover"] == name


def test_refus(native, page):
    assert _envoyer(native, page, b"<svg onload=alert(1)>", "image.png").status_code == 400
    assert _envoyer(native, page, b"").status_code == 400
    assert _images(page) == [] and not notes.read(page).get("cover")
    # Jamais un autre fichier que la couverture d'une page, ni une image qui n'existe pas.
    notes.add_photo(page, PNG, None)
    for name in ("../note.json", "001.png", "couverture-00000000.png", "couverture-zz.png"):
        assert native.patch(f"/api/notes/{page}", json={"cover": name, "title": "Autre"}).status_code == 400, name
    assert notes.read(page)["title"] == "Voyage"      # tout ou rien
    assert native.patch(f"/api/notes/{page}", json={"cover_y": 101}).status_code == 422
    assert native.get(f"/api/notes/{page}/files/couverture-00000000.png").status_code == 404


def test_copie_de_la_page_avec_sa_couverture(native, page):
    name = _envoyer(native, page, PNG).json()["cover"]
    copie = notes.duplicate(page)
    try:
        assert copie["cover"] == name and notes.file_path(copie["id"], name).read_bytes() == PNG
    finally:
        notes.delete(copie["id"])
        notes.purge(copie["id"])
