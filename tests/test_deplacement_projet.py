"""Déplacer un fichier de projet se valide : l'IA locale a déjà sorti un fichier de code de son dossier pour le lire,
sans le remettre. Ranger ses téléchargements reste libre."""

from pathlib import Path

import pytest

from mcp_servers import files_tools  # noqa: F401 - enregistre ses outils
from mcp_servers.registry import REGISTRY

SPEC = REGISTRY["files_move_batch"]


@pytest.fixture
def maison(tmp_path, monkeypatch):
    home = tmp_path / "maison"
    for d in ("Telechargements", "Dev/appli/.git", "Dev/appli/src", "Range"):
        (home / d).mkdir(parents=True)
    (home / "Dev/appli/src/main.py").write_text("x", encoding="utf-8")
    (home / "Telechargements/a.pdf").write_text("x", encoding="utf-8")
    monkeypatch.setattr(Path, "home", classmethod(lambda _c: home))
    return home


def raison(src, dst, mode="auto", permis=(), **args):
    return SPEC.confirmation_reason({"operations": [{"src": str(src), "dst": str(dst)}], **args}, {
        "permission_mode": mode, "confirm_critical_external": True, "session_allowed_tools": set(permis)})


def test_fichier_de_projet_valide(maison):
    main = maison / "Dev/appli/src/main.py"
    assert raison(main, maison / "Range/tmp_main.py") == f"Déplacer des fichiers du projet « appli » ({main})"
    assert raison(main, main.with_name("autre.py"))   # renommer dans le projet le casse tout autant


@pytest.mark.parametrize("dossier", ["Dev/appli", "Dev", "Dev/appli/src"])
def test_dossier_qui_est_ou_contient_un_projet(maison, dossier):
    assert "« appli »" in raison(maison / dossier, maison / "Range/x")


def test_rangement_ordinaire_libre(maison):
    assert raison(maison / "Telechargements/a.pdf", maison / "Range") is None
    assert raison(maison / "Telechargements/a.pdf", maison / "Dev/appli/src") is None   # y ajouter ne casse rien
    assert raison(maison / "Dev/appli/src/main.py", maison / "Range", dry_run=True) is None
    assert raison(maison / "Dev/appli/absent.py", maison / "Range") is None


def test_dossier_personnel_suivi_par_git(maison):
    """Réglages gardés dans un dépôt à la racine du dossier personnel : ranger ses fichiers reste libre."""
    (maison / ".git").mkdir()
    assert raison(maison / "Telechargements/a.pdf", maison / "Range") is None
    assert raison(maison / "Dev/appli/src/main.py", maison / "Range")


def test_copie_de_travail_et_lien(maison):
    copie = maison / "copies/appli-1"
    copie.mkdir(parents=True)
    (copie / ".git").write_text("gitdir: ailleurs", encoding="utf-8")   # worktree : .git est un fichier
    (copie / "a.py").write_text("x", encoding="utf-8")
    assert "« appli-1 »" in raison(copie / "a.py", maison / "Range")


def test_modes_et_toujours(maison):
    src = maison / "Dev/appli/src/main.py"
    assert raison(src, maison / "Range", mode="ask")
    assert raison(src, maison / "Range", mode="unrestricted") is None
    assert raison(src, maison / "Range", permis={"files_move_batch:projet"}) is None   # « Toujours », pour les projets
    assert raison(src, maison / "Range", permis={"files_move_batch"})   # donné pour un rangement ordinaire : non
    assert SPEC.session_key(raison(src, maison / "Range")) == "files_move_batch:projet"
    assert SPEC.session_key("Écraser un fichier existant") == SPEC.session_key(None) == "files_move_batch"


def test_ecrasement_annonce_d_abord(maison):
    """La perte définitive passe avant : elle n'est jamais couverte par « Toujours »."""
    (maison / "Range/main.py").write_text("y", encoding="utf-8")
    pourquoi = raison(maison / "Dev/appli/src/main.py", maison / "Range", permis={"files_move_batch"})
    assert pourquoi.startswith("Écraser")


def test_lot_melange_dit_tout(maison):
    (maison / "Range/a.pdf").write_text("y", encoding="utf-8")
    ctx = {"permission_mode": "auto", "session_allowed_tools": set()}
    ops = [{"src": str(maison / "Telechargements/a.pdf"), "dst": str(maison / "Range")},
           {"src": str(maison / "Dev/appli/src/main.py"), "dst": str(maison / "Range")}]
    pourquoi = SPEC.confirmation_reason({"operations": ops}, ctx)
    assert pourquoi.startswith("Écraser") and "du projet « appli »" in pourquoi
    double = [{"src": str(maison / "Dev/appli/src/main.py"), "dst": str(maison / "Range/x")},
              {"src": str(maison / "Telechargements/a.pdf"), "dst": str(maison / "Range/x")}]
    pourquoi = SPEC.confirmation_reason({"operations": double}, ctx)
    assert pourquoi.startswith("Déplacer des fichiers du projet") and "au même endroit" in pourquoi


def test_dossier_interdit(maison, monkeypatch):
    """Source illisible : l'erreur est rendue au modèle par l'outil, la réponse ne tombe pas."""
    vrai = Path.exists

    def exists(self, **k):
        if "prive" in self.parts:
            raise PermissionError(13, "interdit")
        return vrai(self, **k)
    monkeypatch.setattr(Path, "exists", exists)
    assert raison("/prive/x", maison / "Range") is None
