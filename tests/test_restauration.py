"""Restauration d'une sauvegarde (Réglages > Entretien) : copie de l'état actuel d'abord, chaque partie remise
(todo, conversations par la connexion ouverte du backend, notes avec leur corbeille), appareils et clés jamais
touchés, demandes invalides refusées. Tout se passe dans des dossiers temporaires."""

import sqlite3
from contextlib import closing
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from backend import maintenance, notes, work
from backend.config import settings
from backend.memory import MemoryStore


@pytest.fixture
def donnees(tmp_path, monkeypatch):
    data = tmp_path / "donnees"
    data.mkdir()
    mem = tmp_path / "memoire"
    mem.mkdir()
    monkeypatch.setattr(type(settings), "data_path", property(lambda self: data))
    monkeypatch.setattr(settings, "memory_dir", str(mem))
    monkeypatch.setattr(maintenance, "LOCAL_CONFIG_PATH", tmp_path / "absent.yaml")
    return data


def _todos() -> list[str]:
    with closing(work._db()) as con:
        return [r["title"] for r in con.execute("SELECT title FROM todo ORDER BY id")]


def _add_todo(title: str) -> None:
    with closing(work._db()) as con, con:
        con.execute("INSERT INTO todo (title, created_at, updated_at) VALUES (?, 0, 0)", (title,))


def _note(name: str, text: str) -> None:
    d = notes.root() / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "note.md").write_text(text, encoding="utf-8")


def _old_backup(store: MemoryStore, day: str = "2020-01-01") -> None:
    """Sauvegarde du jour, renommée en `day` : un vrai contenu, d'un autre jour que celui de la copie de sécurité."""
    made = maintenance.backup_now(store)
    (maintenance.backups_dir() / made["day"]).rename(maintenance.backups_dir() / day)


def test_restauration_complete_et_copie_de_securite(donnees):
    store = MemoryStore(donnees / "nova.sqlite3", settings.memory_path, "http://127.0.0.1:1", "x")
    try:
        # État de la sauvegarde
        _add_todo("ancienne tâche")
        cid = store.create_conversation("Ancienne conversation")
        _note("ancienne", "vieux texte")
        (notes.trash_root() / "jetee").mkdir(parents=True)
        (notes.trash_root() / "jetee" / "note.md").write_text("à la corbeille", encoding="utf-8")
        (donnees / "devices.json").write_text('{"ancien": 1}', encoding="utf-8")
        (donnees / "vapid_private.pem").write_text("ancienne clé", encoding="utf-8")
        (donnees / "cloud.env").write_text("K=ancienne", encoding="utf-8")
        _old_backup(store)

        # État actuel, différent
        _add_todo("nouvelle tâche")
        store.create_conversation("Nouvelle conversation")
        _note("nouvelle", "texte récent")
        import shutil
        shutil.rmtree(notes.trash_root())
        (donnees / "devices.json").write_text('{"actuel": 1}', encoding="utf-8")
        (donnees / "vapid_private.pem").write_text("clé actuelle", encoding="utf-8")
        (donnees / "cloud.env").write_text("K=actuelle", encoding="utf-8")
        store.kv_set("backup_day", "aujourd'hui")
        store._matrix = "index d'avant"   # la matrice doit être relâchée
        version = store._index_version()

        out = maintenance.restore("2020-01-01", ["todo", "conversations", "notes"], store)

        today = datetime.now().strftime("%Y-%m-%d")
        # Copie de sécurité à part : la sauvegarde du jour n'est jamais remplacée par une restauration.
        assert out["safety_day"].startswith(f"{today}-avant-restauration-")
        assert out["restored"] == ["todo", "conversations", "notes"]
        # Copie de sécurité : l'état d'avant la restauration
        safety = maintenance.backups_dir() / out["safety_day"]
        with closing(sqlite3.connect(safety / "tasks.db")) as con:
            assert {r[0] for r in con.execute("SELECT title FROM todo")} == {"ancienne tâche", "nouvelle tâche"}
        assert (safety / "Prises de notes" / "nouvelle" / "note.md").is_file()

        # Todo et conversations restaurées, la base reste ouverte et utilisable
        assert _todos() == ["ancienne tâche"]
        titles = [c["title"] for c in store._q("SELECT title FROM conversations")]
        assert titles == ["Ancienne conversation"]
        assert store._q("SELECT id FROM conversations")[0]["id"] == cid
        store.create_conversation("Après restauration")
        assert store._matrix is None and store._index_version() > (version or 0)
        assert store.kv_get("backup_day") == "aujourd'hui"
        assert store._q("PRAGMA journal_mode")[0][0] == "wal"

        # Notes et corbeille remises, rien de mis de côté qui traîne
        assert (notes.root() / "ancienne" / "note.md").read_text(encoding="utf-8") == "vieux texte"
        assert not (notes.root() / "nouvelle").exists()
        assert (notes.trash_root() / "jetee" / "note.md").read_text(encoding="utf-8") == "à la corbeille"
        assert not [p for p in notes.root().parent.iterdir() if "avant-restauration" in p.name]
        assert not [p for p in notes.trash_root().parent.iterdir() if "avant-restauration" in p.name]

        # Appareils, clés et réglages jamais touchés
        assert (donnees / "devices.json").read_text(encoding="utf-8") == '{"actuel": 1}'
        assert (donnees / "vapid_private.pem").read_text(encoding="utf-8") == "clé actuelle"
        assert (donnees / "cloud.env").read_text(encoding="utf-8") == "K=actuelle"
        assert not (maintenance.backups_dir() / ".restauration.tmp").exists()
    finally:
        store.close()


def test_une_seule_partie(donnees):
    store = MemoryStore(donnees / "nova.sqlite3", settings.memory_path, "http://127.0.0.1:1", "x")
    try:
        _add_todo("ancienne")
        store.create_conversation("Ancienne")
        _note("ancienne", "vieux")
        _old_backup(store)
        _add_todo("nouvelle")
        store.create_conversation("Nouvelle")
        _note("nouvelle", "récent")

        maintenance.restore("2020-01-01", ["todo"], store)
        assert _todos() == ["ancienne"]
        assert len(store._q("SELECT id FROM conversations")) == 2
        assert (notes.root() / "nouvelle").is_dir()

        maintenance.restore("2020-01-01", ["notes"], store)
        assert (notes.root() / "ancienne").is_dir() and not (notes.root() / "nouvelle").exists()
        assert len(store._q("SELECT id FROM conversations")) == 2
    finally:
        store.close()


def test_deux_restaurations_dans_la_meme_seconde_gardent_deux_copies(donnees, monkeypatch):
    """Relecture de la nuit : la copie de sécurité était nommée à la seconde ; une seconde restauration dans la même
    seconde (ou dans l'heure répétée du passage à l'heure d'hiver) écrasait la première, et l'état d'origine."""
    from datetime import datetime as real

    class Figee(real):
        @classmethod
        def now(cls, tz=None):
            return real(2026, 10, 25, 2, 30, 0)

    store = MemoryStore(donnees / "nova.sqlite3", settings.memory_path, "http://127.0.0.1:1", "x")
    try:
        _add_todo("ancienne")
        _old_backup(store)
        _add_todo("origine")
        monkeypatch.setattr(maintenance, "datetime", Figee)
        first = maintenance.restore("2020-01-01", ["todo"], store)
        second = maintenance.restore("2020-01-01", ["todo"], store)
        assert first["safety_day"] != second["safety_day"]
        # Même format que les autres : reconnue comme copie de sécurité, et restaurable.
        assert {b["day"]: b["safety"] for b in maintenance.backups()}.get(second["safety_day"]) is True
        maintenance.restore(second["safety_day"], ["todo"], store)
        with closing(sqlite3.connect(maintenance.backups_dir() / first["safety_day"] / "tasks.db")) as con:
            assert "origine" in {r[0] for r in con.execute("SELECT title FROM todo")}
    finally:
        store.close()


def test_restaurer_la_sauvegarde_du_jour_meme(donnees):
    """La copie de sécurité remplace la sauvegarde du jour : celle qu'on restaure est lue avant."""
    _add_todo("du matin")
    day = maintenance.backup_now()["day"]
    _add_todo("de l'après-midi")
    out = maintenance.restore(day, ["todo"])
    assert _todos() == ["du matin"]
    with closing(sqlite3.connect(maintenance.backups_dir() / out["safety_day"] / "tasks.db")) as con:
        assert len(list(con.execute("SELECT id FROM todo"))) == 2


def test_echec_des_notes_remet_tout_en_place(donnees, monkeypatch):
    _note("ancienne", "vieux")
    _old_backup(None)
    _note("nouvelle", "récent")

    def boom(*a, **k):
        raise OSError("disque plein")

    monkeypatch.setattr(maintenance.shutil, "copytree", boom)
    # Copie à part ratée avant la copie de sécurité : rien n'est touché.
    with pytest.raises(OSError):
        maintenance.restore("2020-01-01", ["notes"])
    assert (notes.root() / "nouvelle").is_dir()
    monkeypatch.undo()


def test_echec_pendant_la_mise_en_place_des_notes(donnees, monkeypatch):
    _note("ancienne", "vieux")
    _old_backup(None)
    _note("nouvelle", "récent")
    real = maintenance.shutil.copytree
    calls = []

    def flaky(src, dst, *a, **k):
        calls.append(dst)
        if str(dst) == str(notes.root()):
            raise OSError("disque plein")
        return real(src, dst, *a, **k)

    monkeypatch.setattr(maintenance.shutil, "copytree", flaky)
    with pytest.raises(RuntimeError, match="sauvegarde du"):
        maintenance.restore("2020-01-01", ["notes"])
    assert (notes.root() / "nouvelle" / "note.md").read_text(encoding="utf-8") == "récent"
    assert not [p for p in notes.root().parent.iterdir() if "avant-restauration" in p.name]


@pytest.mark.parametrize("day", ["2020-1-1", "../2020-01-01", "2020-01-01/..", "", "2020-01-01x"])
def test_jour_invalide(donnees, day):
    with pytest.raises(maintenance.RestoreError) as e:
        maintenance.restore(day, ["todo"])
    assert e.value.status == 400


def test_jour_absent_partie_inconnue_ou_vide(donnees):
    with pytest.raises(maintenance.RestoreError) as e:
        maintenance.restore("2020-01-01", ["todo"])
    assert e.value.status == 404 and "Aucune sauvegarde" in str(e.value)
    (maintenance.backups_dir() / "2020-01-01").mkdir(parents=True)
    for parts in ([], ["devices"], ["todo", "config"], "todo", [1]):
        with pytest.raises(maintenance.RestoreError) as e:
            maintenance.restore("2020-01-01", parts)
        assert e.value.status == 400
    # Partie absente de cette sauvegarde
    with pytest.raises(maintenance.RestoreError) as e:
        maintenance.restore("2020-01-01", ["conversations"])
    assert e.value.status == 404
    with pytest.raises(maintenance.RestoreError) as e:
        maintenance.restore("2020-01-01", ["notes"])
    assert e.value.status == 404
    # Rien n'a été sauvegardé pour une demande refusée
    assert [p.name for p in maintenance.backups_dir().iterdir()] == ["2020-01-01"]


def test_route_reservee_aux_appareils_appaires():
    from backend.main import app

    c = TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    r = c.post("/api/backups/2020-01-01/restore", json={"parts": ["todo"]}, headers={"X-Nova": "1"})
    assert r.status_code == 403


def test_route_erreurs_en_francais(donnees):
    from backend import devices
    from backend.main import app

    token, _ = devices.register("Studio de test", "browser")
    h = {"X-Nova": "1", "Authorization": f"Bearer {token}"}
    c = TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    r = c.post("/api/backups/2020-13-45x/restore", json={"parts": ["todo"]}, headers=h)
    assert r.status_code == 400 and "invalide" in r.json()["detail"]
    r = c.post("/api/backups/2020-01-01/restore", json={"parts": ["todo"]}, headers=h)
    assert r.status_code == 404 and "Aucune sauvegarde" in r.json()["detail"]
    (maintenance.backups_dir() / "2020-01-01").mkdir(parents=True)
    r = c.post("/api/backups/2020-01-01/restore", json={"parts": ["devices"]}, headers=h)
    assert r.status_code == 400 and "inconnue" in r.json()["detail"]


def test_route_bloque_l_indexation_puis_reindexe(donnees, monkeypatch):
    """Conversations ou notes : la restauration se fait index verrouillé (une indexation en cours n'écrit pas
    après coup des morceaux d'avant), puis l'index est refait, même après un échec. Todo seule : rien de tout ça."""
    from backend import devices
    from backend import main as m

    seen: list[tuple[str, bool]] = []

    def fake_restore(day, parts, memory):
        seen.append(("restore", memory._index_lock.locked()))
        if parts == ["notes"]:
            raise RuntimeError("disque plein")
        return {"day": day, "restored": list(parts)}

    async def done() -> dict:
        return {}

    def fake_reindex():   # noté à l'appel : la tâche lancée peut ne pas tourner avant la fin de la requête
        seen.append(("reindex", False))
        return done()

    monkeypatch.setattr(m.maintenance, "restore", fake_restore)
    monkeypatch.setattr(m.memory, "reindex", fake_reindex)
    token, _ = devices.register("Studio de test", "browser")
    h = {"X-Nova": "1", "Authorization": f"Bearer {token}"}
    c = TestClient(m.app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    assert c.post("/api/backups/2020-01-01/restore", json={"parts": ["conversations"]}, headers=h).status_code == 200
    assert c.post("/api/backups/2020-01-01/restore", json={"parts": ["notes"]}, headers=h).status_code == 500
    assert c.post("/api/backups/2020-01-01/restore", json={"parts": ["todo"]}, headers=h).status_code == 200
    assert seen == [("restore", True), ("reindex", False), ("restore", True), ("reindex", False),
                    ("restore", False)]


def test_sauvegarde_pendant_une_restauration_attend_sa_fin(donnees, monkeypatch):
    """Sauvegarde de nuit (ou bouton « Sauvegarder ») lancée pendant qu'une restauration remplace les données : elle
    attend la fin, au lieu de copier un mélange (todo déjà restaurée, notes pas encore)."""
    import threading

    store = MemoryStore(donnees / "nova.sqlite3", settings.memory_path, "http://127.0.0.1:1", "x")
    try:
        _add_todo("ancienne")
        _old_backup(store)
        _add_todo("nouvelle")
        en_cours, reprendre = threading.Event(), threading.Event()
        real = maintenance._restore_parts

        def lente(*a, **k):
            en_cours.set()
            assert reprendre.wait(10)
            return real(*a, **k)
        monkeypatch.setattr(maintenance, "_restore_parts", lente)
        t = threading.Thread(target=maintenance.restore, args=("2020-01-01", ["todo"], store))
        t.start()
        assert en_cours.wait(10)
        fini: list[str] = []
        b = threading.Thread(target=lambda: fini.append(maintenance.backup_now()["day"]))
        b.start()
        b.join(0.5)
        assert fini == []                         # la sauvegarde attend la fin de la restauration
        reprendre.set()
        t.join(10)
        b.join(10)
        assert len(fini) == 1
        with closing(sqlite3.connect(maintenance.backups_dir() / fini[0] / "tasks.db")) as con:
            assert [r[0] for r in con.execute("SELECT title FROM todo ORDER BY id")] == ["ancienne"]
    finally:
        store.close()


def test_audio_sans_note_efface_quand_plus_rien_ne_peut_la_ramener(donnees):
    """Audio d'enregistrement (jamais dans les sauvegardes) d'une note disparue par une restauration : gardé tant
    qu'une sauvegarde peut ramener la note (défaire la restauration), effacé ensuite."""
    store = MemoryStore(donnees / "nova.sqlite3", settings.memory_path, "http://127.0.0.1:1", "x")
    try:
        for name in ("vivante", "corbeille", "sauvee", "perdue"):
            (notes.audio_root() / name).mkdir(parents=True)
            (notes.audio_root() / name / "chunk-00000.part").write_bytes(b"x")
        _note("vivante", "ici")
        (notes.trash_root() / "corbeille").mkdir(parents=True)
        old = maintenance.backups_dir() / "2020-01-01" / "Prises de notes" / "sauvee"
        old.mkdir(parents=True)
        maintenance.backup_now()
        assert sorted(p.name for p in notes.audio_root().iterdir()) == ["corbeille", "sauvee", "vivante"]
    finally:
        store.close()


def test_audio_garde_si_le_dossier_des_notes_manque(donnees):
    (notes.audio_root() / "cours").mkdir(parents=True)
    assert not notes.root().exists()
    maintenance._drop_orphan_audio()
    assert (notes.audio_root() / "cours").is_dir()
