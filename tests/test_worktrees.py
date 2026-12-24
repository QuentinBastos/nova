"""Copies de travail : le projet d'origine ne change qu'à la fusion, et aucun travail ne se perd."""

import asyncio
import os
import subprocess
from pathlib import Path

import pytest

from backend import worktrees
from backend.router import Mode
from backend.worktrees import WorktreeError

ENV = {**os.environ, "GIT_AUTHOR_NAME": "Essai", "GIT_AUTHOR_EMAIL": "essai@example.org",
       "GIT_COMMITTER_NAME": "Essai", "GIT_COMMITTER_EMAIL": "essai@example.org",
       "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}


def git(cwd, *args) -> str:
    return subprocess.run(["git", *args], cwd=cwd, env=ENV, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def projet(tmp_path, monkeypatch):
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    repo = tmp_path / "Mon projet"
    (repo / "app").mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    (repo / "app" / "a.txt").write_text("un\ndeux\ntrois\n")
    (repo / ".gitignore").write_text("*.env\nnode_modules/\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "départ")
    return repo


@pytest.fixture
def copie(projet, tmp_path):
    return worktrees.create(projet, tmp_path / "copies", "conv123")


def test_copie_a_part_sur_sa_branche(projet, copie):
    path = Path(copie["path"])
    assert copie["branch"] == "nova/mon-projet-conv123" and copie["from"] == "main"
    (path / "app" / "a.txt").write_text("changé\n")
    (path / "nouveau é.txt").write_text("neuf\n")
    assert git(projet, "status", "--porcelain") == "" and git(projet, "branch", "--show-current") == "main"
    assert worktrees.status(copie) == {"missing": False, "commits": 0, "uncommitted": 2, "behind": 0}
    assert worktrees.is_open(copie)


def test_sous_dossier_et_chemins_traduits(projet, tmp_path):
    wt = worktrees.create(projet / "app", tmp_path / "copies", "c1")
    assert wt["sub"] == "app" and worktrees.workdir(wt) == Path(wt["path"]) / "app"
    assert worktrees.translate(wt, str(projet / "app" / "a.txt")) == str(Path(wt["path"]) / "app" / "a.txt")
    assert worktrees.translate(wt, str(tmp_path)) == str(tmp_path)


def test_fusion_puis_menage(projet, copie):
    path = Path(copie["path"])
    (path / "app" / "a.txt").write_text("un\ndeux\ntrois\nquatre\n")
    (projet / "b.txt").write_text("avancée du projet\n")
    git(projet, "add", "-A")
    git(projet, "commit", "-qm", "autre")
    (projet / "brouillon.txt").write_text("pas commité\n")
    assert worktrees.status(copie)["behind"] == 1
    assert worktrees.merge(copie, "Ajoute quatre")["merged"]
    assert "quatre" in (projet / "app" / "a.txt").read_text() and (projet / "b.txt").exists()
    assert (projet / "brouillon.txt").read_text() == "pas commité\n"
    assert "Ajoute quatre" in git(projet, "log", "--format=%s")
    assert not path.exists() and git(projet, "branch", "--list", "nova/*") == ""


def test_conflit_rien_ne_change(projet, copie):
    path = Path(copie["path"])
    (path / "app" / "a.txt").write_text("version de la copie\n")
    (projet / "app" / "a.txt").write_text("version du projet\n")
    git(projet, "commit", "-qam", "projet")
    avant = git(projet, "rev-parse", "HEAD")
    with pytest.raises(WorktreeError) as exc:
        worktrees.merge(copie, "Copie")
    assert exc.value.files == ["app/a.txt"] and "Rien n'a été fusionné" in str(exc.value)
    assert git(projet, "rev-parse", "HEAD") == avant and git(projet, "status", "--porcelain") == ""
    assert (path / "app" / "a.txt").read_text() == "version de la copie\n" and worktrees.is_open(copie)


def test_projet_avec_le_meme_fichier_pas_commite(projet, copie):
    """git refuse d'écraser un fichier modifié à la main : la copie reste, rien n'est perdu."""
    (Path(copie["path"]) / "app" / "a.txt").write_text("copie\n")
    (projet / "app" / "a.txt").write_text("à la main\n")
    with pytest.raises(WorktreeError):
        worktrees.merge(copie, "Copie")
    assert (projet / "app" / "a.txt").read_text() == "à la main\n" and worktrees.is_open(copie)


def test_projet_passe_sur_une_autre_branche(projet, copie):
    git(projet, "switch", "-qc", "ailleurs")
    with pytest.raises(WorktreeError, match="n'est plus sur main"):
        worktrees.merge(copie, "x")


def test_verifications_du_projet_respectees(projet, copie):
    crochet = projet / ".git" / "hooks" / "pre-commit"
    crochet.parent.mkdir(exist_ok=True)
    crochet.write_text("#!/bin/sh\necho 'refus du projet' >&2\nexit 1\n")
    crochet.chmod(0o755)
    (Path(copie["path"]) / "x.txt").write_text("x")
    with pytest.raises(WorktreeError, match="refus du projet"):
        worktrees.merge(copie, "x")
    assert worktrees.is_open(copie)
    # Jeter reste possible : ce n'est pas un commit du projet.
    worktrees.discard(copie, "conv123")


def test_jeter_puis_reprendre(projet, copie):
    path = Path(copie["path"])
    (path / "app" / "a.txt").write_text("commité\n")
    git(path, "commit", "-qam", "étape")
    (path / "pas commité.txt").write_text("à garder\n")
    worktrees.discard(copie, "conv123")
    assert not path.exists() and git(projet, "branch", "--list", "nova/*") == ""
    worktrees.restore(copie, "conv123")
    assert (path / "app" / "a.txt").read_text() == "commité\n"
    assert (path / "pas commité.txt").read_text() == "à garder\n"
    assert worktrees.is_open(copie) and git(projet, "for-each-ref", "refs/nova") == ""


def test_dossier_efface_a_la_main(projet, copie):
    import shutil

    shutil.rmtree(copie["path"])
    assert not worktrees.is_open(copie) and worktrees.status(copie) == {"missing": True}
    worktrees.discard(copie, "conv123")
    assert git(projet, "branch", "--list", "nova/*") == ""


def test_fichiers_ignores_demandes_par_le_projet(projet, tmp_path):
    (projet / "reglages.env").write_text("A=1\n")
    (projet / "autre.env").write_text("B=2\n")
    (projet / "node_modules").mkdir()
    (projet / "node_modules" / "x.js").write_text("x")
    (projet / ".worktreeinclude").write_text("reglages.env\n")
    wt = worktrees.create(projet, tmp_path / "copies", "c2")
    path = Path(wt["path"])
    assert (path / "reglages.env").read_text() == "A=1\n" and wt["copied"] == 1 and wt["left_out"] == 1
    assert not (path / "autre.env").exists() and not (path / "node_modules").exists()


def test_refus_clairs(tmp_path, projet, copie, monkeypatch):
    ailleurs = tmp_path / "vide"
    ailleurs.mkdir()
    with pytest.raises(WorktreeError, match="pas un projet git"):
        worktrees.create(ailleurs, tmp_path / "copies", "c")
    git(ailleurs, "init", "-q", "-b", "main")
    with pytest.raises(WorktreeError, match="pas encore de commit"):
        worktrees.create(ailleurs, tmp_path / "copies", "c")
    with pytest.raises(WorktreeError, match="existe déjà"):
        worktrees.create(projet, tmp_path / "copies", "conv123")


def test_conflit_laisse_en_plan_dans_la_copie(projet, copie):
    """L'IA a commencé la fusion puis s'est arrêtée : les marques de conflit n'arrivent pas dans le projet."""
    path = Path(copie["path"])
    (path / "app" / "a.txt").write_text("copie\n")
    git(path, "commit", "-qam", "copie")
    (projet / "app" / "a.txt").write_text("projet\n")
    git(projet, "commit", "-qam", "projet")
    subprocess.run(["git", "merge", "main"], cwd=path, env=ENV, capture_output=True)
    assert "<<<<" in (path / "app" / "a.txt").read_text()
    with pytest.raises(WorktreeError, match="conflits à régler") as exc:
        worktrees.merge(copie, "x")
    assert exc.value.files == ["app/a.txt"] and (projet / "app" / "a.txt").read_text() == "projet\n"


def test_effacement_coupe_en_route(projet, copie, monkeypatch):
    """Nova s'arrête pendant le rangement : refaire « Fusionner » n'efface rien dans le projet."""
    (Path(copie["path"]) / "neuf.txt").write_text("neuf")

    def coupe(*_a):
        raise KeyboardInterrupt

    monkeypatch.setattr(worktrees, "_forget", coupe)
    with pytest.raises(KeyboardInterrupt):
        worktrees.merge(copie, "x")
    with pytest.raises(WorktreeError, match="n'existe plus"):
        worktrees.merge(copie, "x")
    assert (projet / "neuf.txt").exists() and (projet / "app" / "a.txt").exists()
    monkeypatch.undo()
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    worktrees.discard(copie, "conv123")   # l'écran peut passer à la suite
    assert git(projet, "branch", "--list", "nova/*") == ""


def test_ia_partie_sur_une_autre_branche(projet, copie):
    path = Path(copie["path"])
    (path / "travail.txt").write_text("à garder")
    git(path, "add", "-A")
    git(path, "commit", "-qm", "travail")
    git(path, "switch", "-qc", "essai", copie["base"])
    assert worktrees.status(copie)["commits"] == 1
    ref = worktrees.discard(copie, "conv123")
    assert "travail" in git(projet, "log", "--format=%s", ref).splitlines()


def test_depot_glisse_dans_la_copie(projet, copie):
    """git n'en garderait que le nom : ni fusion ni mise de côté, le dossier reste."""
    lib = Path(copie["path"]) / "lib"
    lib.mkdir()
    git(lib, "init", "-q")
    (lib / "x.txt").write_text("x")
    git(lib, "add", "-A")
    git(lib, "commit", "-qm", "x")
    for geste in (lambda: worktrees.merge(copie, "x"), lambda: worktrees.discard(copie, "conv123")):
        with pytest.raises(WorktreeError, match="autre dépôt git"):
            geste()
    assert (lib / "x.txt").exists()


def test_fichiers_ignores_gardes(projet, copie, monkeypatch):
    """git ne garde pas les fichiers qu'il ignore : « Reprendre » les remet, une fusion dit où ils sont."""
    path = Path(copie["path"])
    (path / "neuf.env").write_text("A=1")
    (path / "node_modules").mkdir()
    (path / "node_modules" / "x.js").write_text("x")
    (path / "code.py").write_text("code")
    worktrees.discard(copie, "conv123")
    worktrees.restore(copie, "conv123")
    assert (path / "neuf.env").read_text() == "A=1" and (path / "node_modules" / "x.js").exists()
    assert (path / "code.py").read_text() == "code" and worktrees.status(copie)["uncommitted"] == 0
    out = worktrees.merge(copie, "x")
    assert out["merged"] and out["ignored"] == ["neuf.env"] and (Path(out["aside"]) / "neuf.env").exists()
    assert not (projet / "neuf.env").exists()
    # Effacés après leur délai, et eux seuls.
    range_ = path.parent / worktrees.ASIDE
    assert len(list(range_.iterdir())) == 2
    worktrees.purge(path.parent)
    assert len(list(range_.iterdir())) == 2
    monkeypatch.setattr(worktrees, "KEPT_DAYS", -1)
    worktrees.purge(path.parent)
    assert not list(range_.iterdir())


def test_env_du_projet_jamais_remplace(projet, copie):
    """Ignoré par un .gitignore pas encore commité : la copie ne le sait pas."""
    (projet / ".gitignore").write_text("*.env\nnode_modules/\nsecret.txt\n")
    (projet / "secret.txt").write_text("le vrai")
    (Path(copie["path"]) / "secret.txt").write_text("un exemple")
    with pytest.raises(WorktreeError, match=r"hors de git : secret\.txt"):
        worktrees.merge(copie, "x")
    assert (projet / "secret.txt").read_text() == "le vrai" and worktrees.is_open(copie)


@pytest.mark.parametrize("vraie_fusion", [False, True])
def test_dossier_ignore_jamais_remplace_par_un_lien(projet, copie, vraie_fusion):
    """« node_modules/ » n'ignore que le dossier : un lien du même nom, posé par l'IA, effacerait le vrai."""
    (projet / "node_modules").mkdir()
    (projet / "node_modules" / "base.sqlite").write_text("précieux")
    (Path(copie["path"]) / "node_modules").symlink_to(projet / "node_modules")
    if vraie_fusion:
        (projet / "b.txt").write_text("b")
        git(projet, "add", "b.txt")
        git(projet, "commit", "-qm", "b")
    with pytest.raises(WorktreeError, match="hors de git : node_modules"):
        worktrees.merge(copie, "x")
    assert not (projet / "node_modules").is_symlink() and worktrees.is_open(copie)
    assert (projet / "node_modules" / "base.sqlite").read_text() == "précieux"


def test_fichier_ignore_jamais_remplace_par_un_dossier(projet, copie):
    (projet / "local.env").write_text("précieux")
    path = Path(copie["path"])
    (path / ".gitignore").write_text("node_modules/\n")
    (path / "local.env").mkdir()
    (path / "local.env" / "x").write_text("x")
    with pytest.raises(WorktreeError, match="hors de git"):
        worktrees.merge(copie, "x")
    assert (projet / "local.env").read_text() == "précieux"


def test_fichier_neuf_a_cote_d_un_ignore(projet, copie):
    (projet / "app" / "x.env").write_text("ignoré")
    (Path(copie["path"]) / "app" / "neuf.txt").write_text("neuf")
    assert worktrees.merge(copie, "x")["merged"] and (projet / "app" / "x.env").exists()


def test_mise_de_cote_automatique_de_git(projet, copie):
    """merge.autostash : git dirait « fusionné » en laissant le projet en conflit."""
    git(projet, "config", "merge.autostash", "true")
    (Path(copie["path"]) / "app" / "a.txt").write_text("copie\n")
    (projet / "app" / "a.txt").write_text("à la main\n")
    with pytest.raises(WorktreeError):
        worktrees.merge(copie, "x")
    assert (projet / "app" / "a.txt").read_text() == "à la main\n" and worktrees.is_open(copie)
    assert git(projet, "stash", "list") == ""


def test_projet_reclone(projet, copie):
    """git n'y connaît plus la copie : on peut passer à la suite, et son dossier reste."""
    (Path(copie["path"]) / "neuf.txt").write_text("seul exemplaire")
    ancien = projet.with_name("ancien")
    projet.rename(ancien)
    git(ancien.parent, "clone", "-q", str(ancien), str(projet))
    assert worktrees.status(copie) == {"missing": True}
    assert worktrees.discard(copie, "conv123") == ""
    assert (Path(copie["path"]) / "neuf.txt").read_text() == "seul exemplaire"


def test_secret_recopie_jamais_commite(projet, tmp_path):
    (projet / ".gitignore").write_text("secret.txt\n")   # pas commité
    (projet / "secret.txt").write_text("le vrai")
    (projet / ".worktreeinclude").write_text("secret.txt\n")
    wt = worktrees.create(projet, tmp_path / "copies", "c7")
    assert worktrees.status(wt)["uncommitted"] == 0 and wt["copied"] == 0
    assert not (Path(wt["path"]) / "secret.txt").exists()


def test_sous_module_travaille_dans_la_copie(projet, tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "protocol.file.allow")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "always")
    monkeypatch.setitem(ENV, "GIT_CONFIG_COUNT", "1")
    monkeypatch.setitem(ENV, "GIT_CONFIG_KEY_0", "protocol.file.allow")
    monkeypatch.setitem(ENV, "GIT_CONFIG_VALUE_0", "always")
    lib = tmp_path / "lib"
    lib.mkdir()
    git(lib, "init", "-q", "-b", "main")
    (lib / "l").write_text("un")
    git(lib, "add", "-A")
    git(lib, "commit", "-qm", "lib")
    git(projet, "submodule", "add", "-q", str(lib), "lib")
    git(projet, "commit", "-qm", "sous-module")
    wt = worktrees.create(projet, tmp_path / "copies", "c6")
    ici = Path(wt["path"]) / "lib"
    git(wt["path"], "submodule", "update", "--init", "-q")
    (ici / "l").write_text("deux")
    for commiter in (False, True):
        if commiter:
            git(ici, "commit", "-qam", "deux")
        for geste in (lambda: worktrees.merge(wt, "x"), lambda: worktrees.discard(wt, "c6")):
            with pytest.raises(WorktreeError, match="sous-module lib/"):
                geste()
    git(ici, "checkout", "-q", "--detach", "HEAD~1")
    git(ici, "for-each-ref")   # le commit « deux » n'est plus sur aucune branche : abandonné par l'IA elle-même
    (Path(wt["path"]) / "x.txt").write_text("x")
    assert worktrees.merge(wt, "x")["merged"]


def test_worktrees_de_l_utilisateur_intacts(projet, copie, tmp_path):
    """Son disque externe est débranché pendant la fusion : son propre worktree est encore là au retour."""
    sien = tmp_path / "disque" / "sien"
    git(projet, "worktree", "add", "-q", "--detach", str(sien))
    sien.rename(tmp_path / "débranché")
    worktrees.discard(copie, "conv123")
    (tmp_path / "débranché").rename(sien)
    assert git(sien, "status", "--porcelain") == ""


def test_jeter_coupe_en_route_puis_refait(projet, copie, monkeypatch):
    """Le travail pas encore commité était déjà mis à l'abri : le second essai ne l'écrase pas."""
    path = Path(copie["path"])
    (path / "app" / "a.txt").write_text("modifié, pas commité\n")

    def coupe(*_a):
        raise KeyboardInterrupt

    vrai = worktrees._forget
    monkeypatch.setattr(worktrees, "_forget", coupe)
    with pytest.raises(KeyboardInterrupt):
        worktrees.discard(copie, "conv123")
    monkeypatch.setattr(worktrees, "_forget", vrai)
    worktrees.discard(copie, "conv123")
    worktrees.restore(copie, "conv123")
    assert (path / "app" / "a.txt").read_text() == "modifié, pas commité\n"


def test_dossier_ignore_signale(projet, copie):
    (projet / ".git" / "info" / "exclude").write_text("prive/\n")
    path = Path(copie["path"])
    for nom in ("prive", "node_modules"):
        (path / nom).mkdir()
        (path / nom / "analyse.md").write_text("écrit par l'IA")
    (path / "code.py").write_text("code")
    assert worktrees.only_here(copie) == ["prive/"]
    out = worktrees.merge(copie, "x")
    assert out["ignored"] == ["prive/"] and (Path(out["aside"]) / "prive" / "analyse.md").exists()


def test_prise_laissee_par_un_serveur(projet, copie):
    import os as os_

    if not hasattr(os_, "mkfifo"):
        pytest.skip("pas de tube sur ce système")
    path = Path(copie["path"])
    os_.mkfifo(path / "serveur.env")
    (path / "neuf.env").write_text("A=1")
    worktrees.discard(copie, "conv123")
    worktrees.restore(copie, "conv123")
    assert (path / "neuf.env").read_text() == "A=1"


def test_reprise_ratee_puis_refaite(projet, copie):
    (Path(copie["path"]) / "x.txt").write_text("à garder")
    (Path(copie["path"]) / "neuf.env").write_text("ignoré, à garder")
    worktrees.discard(copie, "conv123")
    crochet = projet / ".git" / "hooks" / "post-checkout"
    crochet.parent.mkdir(exist_ok=True)
    crochet.write_text("#!/bin/sh\nexit 1\n")
    crochet.chmod(0o755)
    with pytest.raises(WorktreeError, match="Reprise impossible"):
        worktrees.restore(copie, "conv123")
    with pytest.raises(WorktreeError):
        worktrees.create(projet, Path(copie["path"]).parent, "c5")
    crochet.unlink()
    worktrees.restore(copie, "conv123")
    worktrees.create(projet, Path(copie["path"]).parent, "c5")
    assert (Path(copie["path"]) / "x.txt").read_text() == "à garder"
    assert (Path(copie["path"]) / "neuf.env").read_text() == "ignoré, à garder"


def test_projet_ecrit_par_un_lien_ou_une_autre_casse(projet, copie, tmp_path):
    lien = tmp_path / "raccourci"
    lien.symlink_to(projet)
    cible = Path(copie["path"]) / "app"
    assert worktrees.localize(copie, f"corrige {lien}/app/a.txt.") == f"corrige {cible / 'a.txt'}."
    assert worktrees.translate(copie, f"{lien}/app") == str(cible)
    assert worktrees.localize(copie, "voir https://ex.org/a et ~30 euros") == "voir https://ex.org/a et ~30 euros"
    assert worktrees.translate(copie, "~30 euros") == "~30 euros"
    casse = str(projet).replace("Mon projet", "MON PROJET")
    if os.name != "nt" and Path(casse).is_dir():
        assert worktrees.localize(copie, f"cat {casse}/a".replace(" P", "\\ P")) == f"cat {copie['path']}/a"


def test_casse_du_chemin_tape(projet, tmp_path):
    tape = projet.parent / "MON PROJET" / "app"
    if not tape.is_dir():
        pytest.skip("disque sensible à la casse")
    assert worktrees.create(tape, tmp_path / "copies", "c9")["sub"] == "app"


def test_projet_deplace_ou_copie_deja_retiree(projet, copie):
    git(projet, "worktree", "remove", "--force", copie["path"])
    git(projet, "branch", "-D", copie["branch"])
    assert worktrees.discard(copie, "conv123") == ""
    autre = worktrees.create(projet, Path(copie["path"]).parent, "c8")
    projet.rename(projet.with_name("ailleurs"))
    assert worktrees.status(autre)["missing"] and worktrees.discard(autre, "c8") == ""
    assert Path(autre["path"]).is_dir()


@pytest.mark.parametrize("texte, attendu", [
    ("lis {repo}/app/a.txt.", "lis {copie}/app/a.txt."),
    ("regarde {repo}.", "regarde {copie}."),
    ("comme dans {repo}.fr/index.html", "comme dans {repo}.fr/index.html"),
    ("/Volumes/Sauvegarde{repo}/a", "/Volumes/Sauvegarde{repo}/a"),
    ("cat {shell}/a.txt", "cat {copie}/a.txt"),
])
def test_chemins_dans_une_consigne(projet, copie, texte, attendu):
    if os.name == "nt" and "{shell}" in texte:
        pytest.skip("« \\ » n'échappe rien sous Windows")
    mots = {"repo": copie["repo"], "copie": copie["path"], "shell": copie["repo"].replace(" ", "\\ ")}
    assert worktrees.localize(copie, texte.format(**mots)) == attendu.format(**mots)


@pytest.mark.parametrize("texte, attendu", [
    (r"lis C:\dev\Mon projet\a.txt.", r"lis D:\copies\mon-projet\a.txt."),
    (r"lis c:/DEV/mon projet/a.txt", r"lis D:\copies\mon-projet/a.txt"),
    (r"voir C:\dev\Mon projet.fr\a", r"voir C:\dev\Mon projet.fr\a"),
    (r"voir https://ex.org/a et C:\autre\a", r"voir https://ex.org/a et C:\autre\a"),
])
def test_chemins_windows_dans_une_consigne(texte, attendu):
    """Essayé sur tous les systèmes : autre casse, barres dans l'autre sens, dossier voisin."""
    wt = {"repo": r"C:\dev\Mon projet", "path": r"D:\copies\mon-projet"}
    assert worktrees.localize(wt, texte, windows=True) == attendu
    assert worktrees.is_path(r"C:\dev\a") and worktrees.is_path("c:/dev") and not worktrees.is_path("C: une note")


# ---------------------------------------------------------------- dans une conversation de Nova
def test_copie_hors_du_dossier_protege():
    """Sinon Claude demanderait un accord à chaque lecture de sa propre copie."""
    from backend import agent
    from backend.config import settings

    ici = worktrees.root(settings.data_path.resolve()) / "appli-c1"
    assert agent._secret_path_in({"file_path": str(ici / "a.py")}, "Read", ici) is None
    assert agent._write_reason(ici / "a.py", ici) is None


@pytest.fixture
def nova(tmp_path, monkeypatch, projet):
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from backend import devices, main

    # Une copie va dans un dossier jetable, jamais dans les données de Nova.
    creer = worktrees.create
    monkeypatch.setattr(worktrees, "create", lambda projet_, _root, cle: creer(projet_, tmp_path / "donnees", cle))
    client = TestClient(main.app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420",
                        headers={"x-nova-token": devices.register("Studio de test", "browser")[0]})
    faits = SimpleNamespace(client=client, main=main, cids=[])

    def ouvrir(dossier=projet):
        r = client.post("/api/worktrees", json={"project": str(dossier)})
        if r.status_code == 200:
            faits.cids.append(r.json()["conversation_id"])
        return r
    faits.ouvrir = ouvrir
    faits.agir = lambda cid, action: client.post(f"/api/conversations/{cid}/worktree", json={"action": action})
    faits.meta = lambda cid: main.memory.get_meta(cid)
    yield faits
    for cid in faits.cids:
        main.memory.delete_conversation(cid)


def tour(nova, monkeypatch, cid, texte, mode, repond=None):
    """Un message dans la conversation ; rend ce que l'IA de code a reçu."""
    from backend.agent import Agent
    from mcp_servers import claude_delegate

    recu = {}

    async def run_claude(project, task, **k):
        recu.update(project=project, task=task, **k)
        if repond:
            repond(Path(project))
        return {"ok": True, "result": "Fait.", "session_id": "s-1"}

    async def codex(project, task, **k):
        recu.update(project=project, task=task, **k)
        return {"ok": True, "result": "Fait."}

    async def send(_ev):
        return None

    from mcp_servers import codex_delegate

    monkeypatch.setattr(claude_delegate, "run_claude", run_claude)
    monkeypatch.setattr(codex_delegate, "run_codex", codex)
    monkeypatch.setattr(Agent, "_ai_enabled", lambda _s, _p: True)
    asyncio.run(nova.main.agent.handle(texte, cid, mode, send))
    return recu


def test_conversation_dans_sa_copie(nova, projet, monkeypatch):
    cid = nova.ouvrir().json()["conversation_id"]
    copie = nova.meta(cid)["worktree"]["path"]
    recu = tour(nova, monkeypatch, cid, f"corrige {projet}/app/a.txt", Mode.CLAUDE,
                lambda p: (p / "app" / "a.txt").write_text("corrigé\n", encoding="utf-8"))
    # Le chemin du projet cité dans le message désigne le même fichier, dans la copie.
    assert recu["project"] == copie and recu["task"] == f"corrige {copie}/app/a.txt" and copie in recu["hint"]
    assert (projet / "app" / "a.txt").read_text().startswith("un")
    assert nova.main.memory.conversation_head(cid)["title"].startswith("corrige")
    info = nova.client.get(f"/api/conversations/{cid}/session?fresh=1").json()
    assert info["worktree"]["uncommitted"] == 1 and info["worktree"]["state"] == "open"
    assert [f["path"] for f in info["changes"]["files"]] == ["app/a.txt"]
    # Commité par l'IA : la modification se voit toujours, comptée depuis le départ de la copie.
    git(copie, "commit", "-qam", "corrige")
    info = nova.client.get(f"/api/conversations/{cid}/session?fresh=1").json()
    assert info["worktree"]["commits"] == 1 and [f["path"] for f in info["changes"]["files"]] == ["app/a.txt"]
    assert "corrigé" in nova.client.get(f"/api/conversations/{cid}/diff?file=app/a.txt").json()["diff"]

    r = nova.agir(cid, "merge")
    assert r.json()["merged"] and (projet / "app" / "a.txt").read_text(encoding="utf-8") == "corrigé\n"
    # La suite travaille dans le projet, avec une session neuve : celle d'avant vivait dans la copie.
    recu = tour(nova, monkeypatch, cid, "et maintenant ?", Mode.CLAUDE)
    assert recu["project"] == str(projet) and recu["session_id"] is None and "hint" not in recu


def test_codex_apprend_ou_il_est_une_seule_fois(nova, projet, monkeypatch):
    cid = nova.ouvrir().json()["conversation_id"]
    copie = nova.meta(cid)["worktree"]["path"]
    recu = tour(nova, monkeypatch, cid, "corrige", Mode.CODEX)
    assert recu["project"] == copie and recu["task"].endswith("corrige") and "copie git à part" in recu["task"]
    # Dossier déjà noté par un relais, mais aucune session reprise : il l'apprend quand même.
    nova.main.memory.set_meta(cid, codex_dir=copie)
    assert "copie git à part" in tour(nova, monkeypatch, cid, "encore", Mode.CODEX)["task"]
    nova.main.memory.set_meta(cid, codex_dir=copie, codex_session="s-2")
    assert tour(nova, monkeypatch, cid, "encore", Mode.CODEX)["task"] == "encore"


def test_modele_local_commande_dans_la_copie(nova, projet):
    from backend.agent import _in_copy

    wt = nova.meta(nova.ouvrir().json()["conversation_id"])["worktree"]
    copie = wt["path"]
    assert _in_copy(wt, "run_shell", {"command": "ls"}) == {"command": "ls", "cwd": copie}
    a = _in_copy(wt, "run_shell", {"command": f"cat {projet}/app/a.txt", "cwd": f"{projet}/app"})
    assert a == {"command": f"cat {copie}/app/a.txt", "cwd": str(Path(copie) / "app")}
    # Chemins dans des listes : l'original ne bouge pas non plus.
    assert _in_copy(wt, "files_trash", {"paths": [f"{projet}/x"], "n": 1}) == {"paths": [str(Path(copie) / "x")], "n": 1}
    assert _in_copy(wt, "files_move_batch", {"operations": [{"src": f"{projet}/a", "dst": f"{projet}/b"}]}) == {
        "operations": [{"src": str(Path(copie) / "a"), "dst": str(Path(copie) / "b")}]}
    # Un texte n'est pas un chemin, même s'il commence comme un chemin.
    for texte in (f"{projet}/a.py : à revoir\nhttps://ex.org/b/../c", "~~barré~~", "~30 euros"):
        assert _in_copy(wt, "note_append", {"markdown": texte, "query": texte}) == {"markdown": texte, "query": texte}
    assert _in_copy(wt, "delegate_to_claude_code", {"task": "va"})["project_path"] == copie


def test_copie_disparue_jamais_dans_le_projet(nova, projet, monkeypatch):
    import shutil

    cid = nova.ouvrir().json()["conversation_id"]
    shutil.rmtree(nova.meta(cid)["worktree"]["path"])
    assert tour(nova, monkeypatch, cid, "corrige", Mode.CLAUDE) == {}
    assert "n'existe plus" in nova.main.memory.last_assistant(cid)["content"]
    assert nova.agir(cid, "discard").json()["state"] == "discarded"
    assert tour(nova, monkeypatch, cid, "corrige", Mode.CLAUDE)["project"]


def test_conflit_dit_les_fichiers(nova, projet):
    cid = nova.ouvrir().json()["conversation_id"]
    (Path(nova.meta(cid)["worktree"]["path"]) / "app" / "a.txt").write_text("copie\n")
    (projet / "app" / "a.txt").write_text("projet\n")
    git(projet, "commit", "-qam", "projet")
    r = nova.agir(cid, "merge")
    assert r.status_code == 409 and r.json()["detail"]["files"] == ["app/a.txt"]
    assert nova.meta(cid)["worktree"]["state"] == "open"


def test_suppression_ne_perd_pas_le_travail(nova, projet, monkeypatch):
    cid = nova.ouvrir().json()["conversation_id"]
    path = Path(nova.meta(cid)["worktree"]["path"])
    (path / "x.txt").write_text("travail")
    assert nova.client.delete(f"/api/conversations/{cid}").status_code == 409 and (path / "x.txt").exists()
    assert nova.agir(cid, "discard").status_code == 200 and nova.agir(cid, "discard").status_code == 409
    assert nova.agir(cid, "restore").status_code == 200 and (path / "x.txt").read_text() == "travail"
    # Pendant que Nova y travaille : ni fusion, ni mise à la corbeille.
    monkeypatch.setitem(nova.main.agent.activity, cid, {"conversation_id": cid})
    assert nova.agir(cid, "merge").status_code == 409
    monkeypatch.delitem(nova.main.agent.activity, cid)
    ignore = nova.ouvrir().json()["conversation_id"]
    (Path(nova.meta(ignore)["worktree"]["path"]) / "neuf.env").write_text("que git ne garderait pas")
    assert nova.client.delete(f"/api/conversations/{ignore}").status_code == 409
    vide = nova.ouvrir().json()["conversation_id"]
    dossier = Path(nova.meta(vide)["worktree"]["path"])
    assert nova.client.delete(f"/api/conversations/{vide}").status_code == 200 and not dossier.exists()
    assert git(projet, "for-each-ref", "refs/nova") == ""


def test_limite_relais_et_autre_ia_apres_la_fusion(nova, projet, monkeypatch):
    cid = nova.ouvrir().json()["conversation_id"]
    copie = nova.meta(cid)["worktree"]["path"]
    nova.main.memory.set_meta(cid, claude_project=copie, limit={
        "provider": "claude", "project": copie, "task": f"corrige {copie}/app/a.txt", "at": 1.0})
    assert nova.agir(cid, "merge").status_code == 200
    limite = nova.meta(cid)["limit"]
    assert limite["project"] == str(projet) and limite["task"] == f"corrige {projet}/app/a.txt"
    # Une IA jamais utilisée ici part du projet aussi, pas de son dossier par défaut.
    assert tour(nova, monkeypatch, cid, "relis", Mode.CODEX)["project"] == str(projet)


def test_tache_gardee_sans_l_explication_de_la_copie(nova, projet, monkeypatch):
    """Limite atteinte dans une copie, jetée ensuite : la relance ne dit pas à Codex de ne rien écrire."""
    from mcp_servers import codex_delegate

    cid = nova.ouvrir().json()["conversation_id"]

    async def codex(*_a, **_k):
        return {"ok": False, "limit": {"provider": "codex", "message": "limite", "resets_at": None}}

    async def send(_ev):
        return None

    monkeypatch.setattr(codex_delegate, "run_codex", codex)
    monkeypatch.setattr(type(nova.main.agent), "_ai_enabled", lambda _s, _p: True)
    asyncio.run(nova.main.agent.handle("ajoute un test", cid, Mode.CODEX, send))
    assert nova.agir(cid, "discard").status_code == 200
    assert nova.meta(cid)["limit"]["task"] == "ajoute un test"


def test_jeter_annule_la_relance_prevue(nova):
    cid = nova.ouvrir().json()["conversation_id"]
    memoire, cle = nova.main.memory, nova.main._RESUME_KEY
    avant = memoire.kv_get(cle, [])
    autre = {"cid": "autre-conversation", "provider": "claude", "at": 9e9, "queued": 1.0}
    try:
        memoire.set_meta(cid, limit={"provider": "claude", "project": "/x", "task": "corrige", "at": 1.0})
        memoire.kv_set(cle, [{"cid": cid, "provider": "claude", "at": 5.0, "queued": 2.0}, autre])
        assert nova.agir(cid, "discard").status_code == 200
        assert nova.main._resume_at(cid) is None and nova.main._resume_queue() == [autre]
        assert nova.meta(cid)["limit"]["task"] == "corrige"   # la reprise à la main reste possible
    finally:
        memoire.kv_set(cle, avant)


def test_rien_ne_demarre_pendant_la_fusion(nova, monkeypatch):
    cid = nova.ouvrir().json()["conversation_id"]
    vus = {}

    def fusion(wt, _titre):
        vus["chat"] = nova.client.post("/api/chat", json={"text": "vas-y", "conversation_id": cid}).status_code
        vus["suppression"] = nova.client.delete(f"/api/conversations/{cid}").status_code
        vus["encore"] = nova.agir(cid, "discard").status_code
        vus["occupee"] = nova.main._busy()["tasks"]
        return {"merged": True}

    monkeypatch.setattr(worktrees, "merge", fusion)
    assert nova.agir(cid, "merge").status_code == 200
    assert (vus["chat"], vus["suppression"], vus["encore"]) == (409, 409, 409) and vus["occupee"] >= 1
    assert not nova.main._moving


def test_mode_prive_copie_disparue(nova, monkeypatch):
    """Le message privé marque sa conversation, même quand la copie n'est plus là."""
    import shutil

    cid = nova.ouvrir().json()["conversation_id"]
    shutil.rmtree(nova.meta(cid)["worktree"]["path"])

    async def rien(*_a, **_k):
        return None

    monkeypatch.setattr(nova.main.agent, "_run_private", rien)
    asyncio.run(nova.main.agent.handle("un secret", cid, Mode.PRIVE, rien))
    assert nova.meta(cid)["private"] is True


def test_deux_conversations_sur_la_meme_carte(monkeypatch):
    """La seconde attend son tour ; si un autre moteur est libre, elle n'attend pas plus qu'un premier mot."""
    from types import SimpleNamespace

    from backend import router as routeur
    from backend.config import settings
    from backend.llm import ChatChunk

    async def rien(*_a, **_k):
        return None

    s = settings.model_copy(deep=True)
    s.router.first_token_timeout_s = 0.05
    r = routeur.Router(s, rien)
    ordre = []

    async def stream_chat(engine, messages, _outils, **_k):
        ordre.append((engine.key, messages))
        await asyncio.sleep(0.3)
        ordre.append(("fin", messages))
        yield ChatChunk(content="ok", done=True)

    monkeypatch.setattr(routeur.llm, "stream_chat", stream_chat)
    pc, mac = r.desktop_engine(), r.mac_engine()

    async def demande(nom, moteurs):
        return [ev.kind async for ev in r.stream(SimpleNamespace(engines=moteurs), nom, None)]

    async def essai(moteurs):
        ordre.clear()
        un = asyncio.create_task(demande("un", [pc]))
        await asyncio.sleep(0.05)
        return await asyncio.gather(un, demande("deux", moteurs))

    _, deux = asyncio.run(essai([pc]))
    assert deux == ["waiting", "engine", "chunk"]
    assert ordre == [("desktop", "un"), ("fin", "un"), ("desktop", "deux"), ("fin", "deux")]
    r = routeur.Router(s, rien)
    _, deux = asyncio.run(essai([pc, mac]))
    assert deux == ["waiting", "fallback", "engine", "chunk"] and ("mac", "deux") in ordre[:3]
    assert not r._turn["desktop"].locked() and not r._turn["mac"].locked()


def test_projets_proposes_et_refus(nova, projet, tmp_path):
    # Une commande lancée sur la machine (modèle, page piégée) ne peut ni créer, ni fusionner, ni jeter.
    sans = {"x-nova-token": ""}
    cid = nova.ouvrir().json()["conversation_id"]
    assert nova.client.post("/api/worktrees", json={"project": str(projet)}, headers=sans).status_code == 403
    assert nova.client.post(f"/api/conversations/{cid}/worktree", json={"action": "merge"}, headers=sans).status_code == 403
    assert nova.ouvrir(tmp_path).status_code == 409   # pas un dépôt
    assert nova.ouvrir(tmp_path / "absent").status_code == 404
    nova.ouvrir()
    assert {"name": "Mon projet", "path": str(projet)}.items() <= nova.client.get("/api/projects").json()[0].items()
