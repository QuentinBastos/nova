"""Code qui copie, déplace ou protège des données : sauvegarde de nuit, déplacement de fichiers, chemins de la
mémoire. Tout se passe dans des dossiers temporaires (tmp_path et dossiers de conftest)."""

import asyncio
import json
import sqlite3

import pytest

from backend import maintenance
from backend.config import settings
from mcp_servers.registry import REGISTRY, call, parse_args


# ---------------------------------------------------------------- sauvegarde
@pytest.fixture
def sauvegarde(tmp_path, monkeypatch):
    """Données et sauvegardes isolées : une base en WAL comme nova.sqlite3, un fichier d'appareils."""
    data = tmp_path / "donnees"
    data.mkdir()
    monkeypatch.setattr(type(settings), "data_path", property(lambda self: data))
    monkeypatch.setattr(maintenance, "_DATABASES", ("essai.sqlite3",))
    monkeypatch.setattr(maintenance, "_FILES", ("devices.json",))
    monkeypatch.setattr(maintenance, "LOCAL_CONFIG_PATH", tmp_path / "absent.yaml")
    return data


def _base_wal(path, marqueur):
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE IF NOT EXISTS t (v TEXT)")
    db.execute("DELETE FROM t")
    db.execute("INSERT INTO t VALUES (?)", (marqueur,))
    db.commit()
    return db   # laissée ouverte : les écritures restent dans le -wal, comme pendant que Nova tourne


def test_sauvegarde_lisible_seule_et_complete(sauvegarde):
    db = _base_wal(sauvegarde / "essai.sqlite3", "avant")
    (sauvegarde / "devices.json").write_text('{"devices": []}', encoding="utf-8")
    try:
        result = maintenance.backup_now()
    finally:
        db.close()
    copie = maintenance.backups_dir() / result["day"]
    assert set(result["files"]) == {"essai.sqlite3", "devices.json"}
    # La copie se suffit à elle-même : aucun -wal à côté, et elle contient ce qui n'était encore que dans le WAL.
    assert not (copie / "essai.sqlite3-wal").exists()
    with sqlite3.connect(copie / "essai.sqlite3") as lue:
        assert lue.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert lue.execute("SELECT v FROM t").fetchall() == [("avant",)]
    assert (copie / "devices.json").read_text(encoding="utf-8") == '{"devices": []}'


def test_restauration_du_readme(sauvegarde, tmp_path):
    """README, Entretien : supprimer -wal et -shm avant de recopier, sinon SQLite rejoue l'état d'après."""
    db = _base_wal(sauvegarde / "essai.sqlite3", "avant")
    result = maintenance.backup_now()
    db.execute("UPDATE t SET v = 'apres'")
    db.commit()
    # Arrêt brutal (le SIGTERM relevé par uvicorn) : le -wal reste sur le disque. Une copie de dossier le simule
    # (sans le -shm, verrouillé sous Windows tant que la base est ouverte : SQLite le refait depuis le -wal).
    arret = tmp_path / "arret"
    arret.mkdir()
    for nom in ("essai.sqlite3", "essai.sqlite3-wal"):
        (arret / nom).write_bytes((sauvegarde / nom).read_bytes())
    db.close()
    assert (arret / "essai.sqlite3-wal").exists()
    copie = maintenance.backups_dir() / result["day"] / "essai.sqlite3"
    for nom in ("essai.sqlite3-wal", "essai.sqlite3-shm"):
        (arret / nom).unlink(missing_ok=True)
    (arret / "essai.sqlite3").write_bytes(copie.read_bytes())
    with sqlite3.connect(arret / "essai.sqlite3") as lue:
        assert lue.execute("SELECT v FROM t").fetchall() == [("avant",)]


def test_rotation_garde_sept_jours(sauvegarde):
    racine = maintenance.backups_dir()
    for jour in range(1, 10):
        (racine / f"2020-01-0{jour}").mkdir(parents=True)
    (racine / "notes").mkdir()                       # un dossier qui n'est pas une date n'est jamais effacé
    result = maintenance.backup_now()
    jours = sorted(p.name for p in racine.iterdir() if p.name[0].isdigit())
    assert len(jours) == maintenance.KEEP and result["day"] in jours
    assert "2020-01-01" not in jours and "2020-01-09" in jours
    assert (racine / "notes").is_dir()


# ---------------------------------------------------------------- mémoire
def test_memoire_refuse_les_chemins_qui_sortent(tmp_path, monkeypatch):
    externe = tmp_path / "externe"
    (externe / "a").mkdir(parents=True)
    monkeypatch.setattr(settings, "memory_mounts", {"ext": str(externe)})
    for rel in ("../x", "a/../../x", "ext/../../x", "ext/a/../../.."):
        with pytest.raises(ValueError):
            settings.resolve_memory(rel)
    chemin, lecture_seule = settings.resolve_memory("ext/a")
    assert chemin == (externe / "a").resolve() and lecture_seule is True
    chemin, lecture_seule = settings.resolve_memory("/etc/passwd")   # absolu : reste sous la mémoire
    assert chemin.is_relative_to(settings.memory_path.resolve()) and lecture_seule is False


# ---------------------------------------------------------------- déplacement de fichiers
def _deplacer(ops, dry_run=False):
    """Même chemin que l'agent local : arguments validés par parse_args, puis registry.call."""
    spec = REGISTRY["files_move_batch"]
    args = parse_args(spec, {"operations": ops, "dry_run": dry_run})
    return spec, args, json.loads(asyncio.run(call("files_move_batch", args)))


@pytest.fixture
def dossiers(tmp_path):
    import mcp_servers.files_tools  # noqa: F401 - enregistre les outils de fichiers

    (tmp_path / "dl").mkdir()
    (tmp_path / "tri").mkdir()
    (tmp_path / "dl" / "a.txt").write_text("nouveau", encoding="utf-8")
    return tmp_path


def test_deplacement_et_apercu(dossiers):
    from mcp_servers.files_tools import MoveOp, files_move_batch

    src, dst = dossiers / "dl" / "a.txt", dossiers / "tri"
    apercu = files_move_batch([MoveOp(src=str(src), dst=str(dst))], dry_run=True)
    assert apercu["ok"] and apercu["moved"][0]["dst"] == str(dst / "a.txt")
    assert src.exists() and not (dst / "a.txt").exists()          # aperçu : rien ne bouge
    fait = files_move_batch([MoveOp(src=str(src), dst=str(dst))])
    assert fait["ok"] and not src.exists()
    assert (dst / "a.txt").read_text(encoding="utf-8") == "nouveau"


@pytest.mark.xfail(strict=False, reason="files_tools.py (lot A2) : parse_args rend des dict, files_move_batch "
                   "lit op.src ; à retirer une fois corrigé")
def test_deplacement_par_l_agent(dossiers):
    src, dst = dossiers / "dl" / "a.txt", dossiers / "tri"
    _, _, fait = _deplacer([{"src": str(src), "dst": str(dst)}])
    assert fait.get("ok") is True, fait
    assert not src.exists() and (dst / "a.txt").read_text(encoding="utf-8") == "nouveau"


@pytest.mark.xfail(strict=False, reason="files_tools.py (lot A2) : _confirm_overwrite_moves ne regarde pas "
                   "dst/src.name ; à retirer une fois corrigé")
def test_ecraser_dans_un_dossier_demande_confirmation(dossiers):
    """Trier ~/Downloads vers un dossier qui contient déjà un fichier du même nom : il faut demander."""
    (dossiers / "tri" / "a.txt").write_text("ANCIEN", encoding="utf-8")
    spec = REGISTRY["files_move_batch"]
    args = parse_args(spec, {"operations": [{"src": str(dossiers / "dl" / "a.txt"), "dst": str(dossiers / "tri")}]})
    assert spec.confirmation_reason(args, {"permission_mode": "auto"})


def test_nom_libre_sans_confirmation(dossiers):
    spec = REGISTRY["files_move_batch"]
    args = parse_args(spec, {"operations": [{"src": str(dossiers / "dl" / "a.txt"),
                                             "dst": str(dossiers / "tri" / "b.txt")}]})
    assert spec.confirmation_reason(args, {"permission_mode": "auto"}) is None
    (dossiers / "tri" / "b.txt").write_text("ANCIEN", encoding="utf-8")   # fichier cible existant : on demande
    assert spec.confirmation_reason(args, {"permission_mode": "auto"})
