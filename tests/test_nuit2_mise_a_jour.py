"""Mise à jour de bout en bout sur un dépôt jetable : vrai scripts/update.sh, vrai git, faux « origin » (dépôt nu
dans tmp_path), build simulé (uv, npx et le Python du dépôt remplacés par des scripts qui notent leur appel).

Jamais le vrai dépôt ni les vrais services : HOME pointe vers un dossier temporaire dont ~/.local/bin (en tête du
PATH d'update.sh) contient de faux launchctl, systemctl et nohup qui notent seulement leur appel ; Nova.app n'existe
pas dans ce HOME. Les données (NOVA_DATA_DIR) sont dans tmp_path.

Scénarios : mise à jour normale, dépôt injoignable, import Python cassé, build de l'interface cassé, fichier non
suivi dans le chemin, modifications locales, commits locaux, retour arrière (et son échec), dépôt verrouillé pendant
le retour arrière, vérification (updater.check) et « dernière vérification ratée », bouton de Réglages
(POST /api/update) qui lance vraiment update.sh sur le dépôt jetable.

Quatre bugs trouvés ainsi sont corrigés et verrouillés ici : retour arrière non vérifié (dépôt verrouillé), relance
d'un backend cassé après un double échec, sortie brute de git (en anglais) dans l'erreur de vérification, et
avertissement de git mêlé aux valeurs lues.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from backend import updater

ROOT = Path(__file__).resolve().parents[1]

pytestmark = [
    pytest.mark.skipif(not shutil.which("git") or not shutil.which("bash"), reason="git et bash requis"),
    pytest.mark.skipif(os.name == "nt", reason="scripts/update.sh : macOS et Linux seulement"),
]

GIT_ID = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
          "GIT_CONFIG_NOSYSTEM": "1"}

# Faux outils. CALLS : dossier où chacun note son appel.
FAKE_LOG = '#!/bin/bash\necho "{name} $*" >> "$CALLS/{name}.log"\nexit 0\n'
FAKE_UV = '#!/bin/bash\necho "uv $*" >> "$CALLS/uv.log"\n[[ -f BREAK_UV || -f ../BREAK_UV ]] && exit 2\nexit 0\n'
FAKE_NPX = ('#!/bin/bash\necho "npx $*" >> "$CALLS/npx.log"\n'
            '[[ "$*" == *build* && -f BREAK_BUILD ]] && { echo "Type error" >&2; exit 1; }\n'
            # Build qui casse une fois en laissant le dépôt verrouillé (autre git en route : éditeur, terminal).
            'if [[ "$*" == *build* && -f "$CALLS/fail_once_lock" ]]; then rm "$CALLS/fail_once_lock"; '
            'touch ../.git/index.lock; exit 1; fi\n'
            '[[ "$*" == *build* && -f "$CALLS/slow" ]] && sleep 3\n'
            "exit 0\n")
# Python du dépôt : « import faster_whisper » échoue (pas de voix), « import backend.main » échoue si BREAK_IMPORT.
FAKE_PY = ('#!/bin/bash\necho "python $*" >> "$CALLS/python.log"\n'
           '[[ "$*" == *faster_whisper* ]] && exit 1\n'
           '[[ "$*" == *backend.main* && -f BREAK_IMPORT ]] && { echo "ImportError: casse" >&2; exit 1; }\n'
           "exit 0\n")


def _exe(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


class Install:
    """Un « origin » (dépôt nu), un poste de développement qui y pousse, et l'installation de Nova (clone)."""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.home, self.data, self.calls = tmp / "home", tmp / "data", tmp / "calls"
        self.calls.mkdir()
        self.origin, self.dev, self.repo = tmp / "origin.git", tmp / "dev", tmp / "install"
        self.env = {**os.environ, **GIT_ID, "HOME": str(self.home), "NOVA_DATA_DIR": str(self.data),
                    "CALLS": str(self.calls)}
        self.env.pop("NOVA_UPDATE_NO_RESTART", None)
        for name in ("launchctl", "systemctl", "nohup"):
            _exe(self.home / ".local" / "bin" / name, FAKE_LOG.format(name=name))
        _exe(self.home / ".local" / "bin" / "uv", FAKE_UV)
        _exe(self.home / ".local" / "bin" / "npx", FAKE_NPX)

        self.git("init", "-q", "--bare", "-b", "main", str(self.origin), cwd=tmp)
        self.git("clone", "-q", str(self.origin), str(self.dev), cwd=tmp)
        (self.dev / "scripts").mkdir()
        shutil.copy(ROOT / "scripts" / "update.sh", self.dev / "scripts" / "update.sh")
        (self.dev / "livekit_app").mkdir()
        (self.dev / "livekit_app" / "package.json").write_text("{}\n", encoding="utf-8")
        (self.dev / "backend").mkdir()
        (self.dev / "backend" / "main.py").write_text("V = 1\n", encoding="utf-8")
        self.git("add", ".", cwd=self.dev)
        self.git("commit", "-qm", "v1", cwd=self.dev)
        self.git("push", "-q", "origin", "main", cwd=self.dev)
        self.git("clone", "-q", str(self.origin), str(self.repo), cwd=tmp)
        _exe(self.repo / ".venv" / "bin" / "python", FAKE_PY)
        with (self.repo / ".git" / "info" / "exclude").open("a", encoding="utf-8") as f:
            f.write(".venv/\n")

    def git(self, *args: str, cwd: Path | None = None) -> str:
        return subprocess.run(["git", *args], cwd=cwd or self.repo, env=self.env, check=True, capture_output=True,
                              text=True).stdout.strip()

    def head(self) -> str:
        return self.git("rev-parse", "--short", "HEAD")

    def push(self, message: str, files: dict[str, str | None]) -> str:
        """Nouveau commit sur origin. Valeur None : fichier supprimé."""
        for rel, text in files.items():
            p = self.dev / rel
            if text is None:
                self.git("rm", "-q", rel, cwd=self.dev)
                continue
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
            self.git("add", rel, cwd=self.dev)
        self.git("commit", "-qm", message, cwd=self.dev)
        self.git("push", "-q", "origin", "main", cwd=self.dev)
        return self.git("rev-parse", "--short", "HEAD", cwd=self.dev)

    def update(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["bash", "scripts/update.sh", *args], cwd=self.repo, env=self.env,
                              capture_output=True, text=True, timeout=120)

    def status(self) -> dict:
        return json.loads((self.data / "update-status.json").read_text(encoding="utf-8"))

    def previous(self) -> dict | None:
        p = self.data / "update-previous.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None

    def calls_of(self, name: str) -> list[str]:
        p = self.calls / f"{name}.log"
        return p.read_text(encoding="utf-8").splitlines() if p.exists() else []

    def restarted(self) -> bool:
        return bool(self.calls_of("launchctl") or self.calls_of("systemctl"))


@pytest.fixture
def inst(tmp_path) -> Install:
    return Install(tmp_path)


def _french(message: str) -> None:
    """Message montré tel quel dans le Studio : français, sans sortie brute de git, sans tiret long."""
    assert "—" not in message
    for raw in ("fatal:", "error:", "Already up to date", "Aborting"):
        assert raw not in message


# ---------------------------------------------------------------- update.sh
def test_mise_a_jour_normale_puis_services_relances(inst):
    v1 = inst.head()
    v2 = inst.push("v2", {"backend/main.py": "V = 2\n"})
    r = inst.update()
    assert r.returncode == 0, inst.status()
    st = inst.status()
    assert inst.head() == v2 and st["state"] == "ok" and st["from"] == v1 and st["to"] == v2
    assert f"de {v1} à {v2}" in st["message"]
    _french(st["message"])
    assert inst.previous()["from"] == v1 and inst.previous()["to"] == v2
    # Build complet : dépendances Python (sans la voix), interface, import du backend.
    assert any("sync --frozen" in c and "voice" not in c for c in inst.calls_of("uv"))
    assert any("install --frozen-lockfile" in c for c in inst.calls_of("npx"))
    assert any(c.endswith(" build") for c in inst.calls_of("npx"))
    assert any("import backend.main" in c for c in inst.calls_of("python"))
    assert inst.restarted()
    # Deuxième passage : rien de nouveau, aucun build ni redémarrage.
    for log in inst.calls.glob("*.log"):
        log.unlink()
    assert inst.update().returncode == 0
    assert inst.status()["message"].startswith("Déjà à jour") and not inst.calls_of("npx") and not inst.restarted()


def test_depot_injoignable_rien_ne_change(inst):
    v1 = inst.head()
    inst.push("v2", {"backend/main.py": "V = 2\n"})
    inst.git("remote", "set-url", "origin", str(inst.tmp / "absent.git"))
    r = inst.update()
    st = inst.status()
    assert r.returncode == 1 and inst.head() == v1
    assert st["state"] == "failed" and st["message"].startswith("Dépôt injoignable")
    _french(st["message"])
    assert not inst.calls_of("uv") and not inst.restarted() and inst.previous() is None


@pytest.mark.parametrize("breaker", ["BREAK_IMPORT", "livekit_app/BREAK_BUILD", "BREAK_UV"])
def test_build_casse_retour_a_l_ancienne_version(inst, breaker):
    """Import Python cassé, build de l'interface cassé, uv.lock incohérent : retour à la version d'avant, rebâtie,
    et la version précédente connue (update-previous.json) n'est pas touchée."""
    inst.push("v2", {"backend/main.py": "V = 2\n"})
    assert inst.update().returncode == 0
    v2, prev = inst.head(), inst.previous()
    v3 = inst.push("v3 cassée", {breaker: "x\n"})
    r = inst.update()
    st = inst.status()
    assert r.returncode == 1 and inst.head() == v2, st
    assert not (inst.repo / breaker).exists()
    assert st["state"] == "rolled_back" and f"vers {v3} a échoué" in st["message"] and f"restée en {v2}" in st["message"]
    _french(st["message"])
    assert inst.previous() == prev
    assert inst.git("status", "--porcelain", "--untracked-files=no") == ""


def test_fichier_non_suivi_dans_le_chemin(inst):
    v1 = inst.head()
    inst.push("v2", {"docs/nouveau.md": "officiel\n"})
    (inst.repo / "docs").mkdir()
    (inst.repo / "docs" / "nouveau.md").write_text("à moi\n", encoding="utf-8")
    r = inst.update()
    st = inst.status()
    assert r.returncode == 1 and inst.head() == v1 and st["state"] == "failed"
    assert "git merge a échoué" in st["message"]
    assert (inst.repo / "docs" / "nouveau.md").read_text(encoding="utf-8") == "à moi\n"
    _french(st["message"])


def test_modifications_locales_et_commits_locaux(inst):
    v1 = inst.head()
    inst.push("v2", {"backend/main.py": "V = 2\n"})
    (inst.repo / "backend" / "main.py").write_text("V = 'local'\n", encoding="utf-8")
    assert inst.update().returncode == 1
    assert "Modifications locales" in inst.status()["message"] and inst.head() == v1
    inst.git("checkout", "-q", "backend/main.py")
    inst.git("commit", "-q", "--allow-empty", "-m", "local")
    local = inst.head()
    assert inst.update().returncode == 1
    assert "divergé" in inst.status()["message"] and inst.head() == local


def test_retour_arriere_puis_echec_du_retour(inst):
    v1 = inst.head()
    v2 = inst.push("v2", {"backend/main.py": "V = 2\n"})
    assert inst.update().returncode == 0
    # Retour dont le build casse (v1 ne se construit plus) : Nova reste en v2, retour encore possible.
    shutil.copy(inst.home / ".local" / "bin" / "npx", inst.tmp / "npx.ok")
    _exe(inst.home / ".local" / "bin" / "npx", FAKE_NPX.replace(
        "exit 0\n", '[[ "$*" == *build* ]] && ! grep -q "V = 2" ../backend/main.py && exit 1\nexit 0\n', 1))
    r = inst.update("--rollback")
    st = inst.status()
    assert r.returncode == 1 and inst.head() == v2 and st["state"] == "rolled_back"
    assert f"Le retour à {v1} a échoué" in st["message"] and inst.previous()["from"] == v1
    shutil.copy(inst.tmp / "npx.ok", inst.home / ".local" / "bin" / "npx")
    assert inst.update("--rollback").returncode == 0
    assert inst.head() == v1 and inst.previous() is None and "revenue" in inst.status()["message"]


def test_update_sh_remplace_pendant_sa_propre_execution(inst):
    """La nouvelle version change update.sh lui-même : bash continue l'ancien (git écrit un nouveau fichier)."""
    script = (inst.dev / "scripts" / "update.sh").read_text(encoding="utf-8")
    lines = script.split("\n")
    lines.insert(12, "# " + "x" * 4000 + '\necho "NOUVEAU SCRIPT"')
    v2 = inst.push("update.sh change", {"scripts/update.sh": "\n".join(lines)})
    assert inst.update().returncode == 0 and inst.head() == v2 and inst.status()["state"] == "ok"
    assert "NOUVEAU SCRIPT" not in (inst.data / "logs" / "update.log").read_text(encoding="utf-8")


def test_depot_verrouille_pendant_le_retour_arriere_ne_ment_pas(inst):
    """Le build casse et, au même moment, un autre git (éditeur, terminal) tient .git/index.lock : le retour
    arrière (git reset --hard) échoue. update.sh ne doit ni annoncer « Nova est restée en <ancienne> » alors que le
    dépôt est sur la nouvelle version, ni la reconstruire : il le dit (« failed »)."""
    v1 = inst.head()
    inst.push("v2", {"backend/main.py": "V = 2\n"})
    (inst.calls / "fail_once_lock").touch()
    inst.update()
    assert not (inst.calls / "fail_once_lock").exists(), "le build verrouillé n'a pas eu lieu : test sans objet"
    st = inst.status()
    (inst.repo / ".git" / "index.lock").unlink(missing_ok=True)
    if st["state"] == "rolled_back":
        assert inst.head() == v1, f"annoncé « restée en {v1} », mais HEAD = {inst.head()} : {st['message']}"
    else:
        assert st["state"] == "failed"


def test_double_echec_ne_relance_pas_un_backend_casse(inst):
    inst.push("v2", {"backend/main.py": "V = 2\n"})
    (inst.repo / "BREAK_IMPORT").touch()   # non suivi : casse les deux builds (nouvelle version, puis l'ancienne)
    with (inst.repo / ".git" / "info" / "exclude").open("a", encoding="utf-8") as f:
        f.write("BREAK_IMPORT\n")
    inst.update()
    assert inst.status()["state"] == "failed"
    assert not any("com.nova.agent" in c or "nova-agent" in c
                   for c in inst.calls_of("launchctl") + inst.calls_of("systemctl"))


# ---------------------------------------------------------------- updater.check (Réglages > Entretien, boucle horaire)
@pytest.fixture
def checked(inst, monkeypatch):
    monkeypatch.setattr(updater, "ROOT", inst.repo)
    monkeypatch.setattr(updater, "SCRIPT", inst.repo / "scripts" / "update.sh")
    monkeypatch.setattr(updater, "_last", {})
    monkeypatch.setattr(updater, "_failure", {})
    return inst


def test_verification_nouveautes_puis_echec_puis_reprise(checked):
    inst = checked
    inst.push("v2 : ajout", {"backend/main.py": "V = 2\n"})
    info = asyncio.run(updater.check())
    assert info["behind"] == 1 and info["ahead"] == 0 and not info["dirty"] and updater.can_update(info)
    assert info["commits"][0].endswith("v2 : ajout") and updater.cached()["checked_at"] == info["checked_at"]

    inst.git("remote", "set-url", "origin", str(inst.tmp / "absent.git"))
    bad = asyncio.run(updater.check())
    assert bad["error"].startswith("Dépôt injoignable") and not updater.can_update(bad)
    cached = updater.cached()
    # Dernière réussite gardée, et l'échec qui l'a suivie à côté (« Dernière vérification ratée »).
    assert cached["behind"] == 1 and cached["check_error"] == bad["error"] and cached["check_error_at"]

    inst.git("remote", "set-url", "origin", str(inst.origin))
    asyncio.run(updater.check())
    assert "check_error" not in updater.cached()


def test_verification_ratee_sans_reussite_avant(checked):
    """Réseau coupé depuis le démarrage : l'échec est quand même gardé pour Entretien (cached), sans checked_at.
    (Le Studio, MaintenanceSection.tsx, n'affiche pourtant cached que s'il a un checked_at : voir le rapport.)"""
    checked.git("remote", "set-url", "origin", str(checked.tmp / "absent.git"))
    asyncio.run(updater.check())
    cached = updater.cached()
    assert cached["check_error"].startswith("Dépôt injoignable") and "checked_at" not in cached


def test_erreur_de_verification_en_francais(checked):
    checked.git("remote", "set-url", "origin", str(checked.tmp / "absent.git"))
    _french(asyncio.run(updater.check())["error"])


def test_avertissement_de_git_ne_casse_pas_la_verification(checked, monkeypatch, tmp_path):
    real = shutil.which("git")
    _exe(tmp_path / "wrap" / "git", f'#!/bin/bash\necho "warning: avertissement de test" >&2\nexec "{real}" "$@"\n')
    checked.push("v2", {"backend/main.py": "V = 2\n"})
    monkeypatch.setenv("PATH", f"{tmp_path / 'wrap'}{os.pathsep}{os.environ['PATH']}")
    info = asyncio.run(updater.check())
    assert info.get("behind") == 1 and info.get("current") == checked.head()


def test_previous_suit_update_sh(checked):
    inst = checked
    v1 = inst.head()
    inst.push("v2", {"backend/main.py": "V = 2\n"})
    assert inst.update().returncode == 0
    from backend.config import settings

    dest = settings.data_path / "update-previous.json"
    shutil.copy(inst.data / "update-previous.json", dest)
    try:
        assert updater.previous()["from"] == v1
        inst.git("commit", "-q", "--allow-empty", "-m", "local")
        assert updater.previous() is None   # Nova a changé depuis : plus de retour proposé
    finally:
        dest.unlink(missing_ok=True)


# ---------------------------------------------------------------- bouton « Mettre à jour » (POST /api/update)
def test_bouton_lance_vraiment_update_sh_sur_le_depot_jetable(checked, monkeypatch, data_dir):
    """De bout en bout côté backend : la route lance update.sh (détaché) sur le dépôt jetable, Nova refuse le
    travail nouveau tant qu'il tourne, puis l'état « ok » et la version précédente sont lus par l'API."""
    from starlette.testclient import TestClient

    from backend import openai_api
    from backend.main import app

    inst = checked
    v1 = inst.head()
    v2 = inst.push("v2", {"backend/main.py": "V = 2\n"})
    # HOME du faux poste : update.sh (lancé avec l'environnement du backend) n'atteint que les faux launchctl,
    # systemctl et nohup. Pas de redémarrage du tout, par prudence.
    monkeypatch.setenv("HOME", str(inst.home))
    monkeypatch.setenv("CALLS", str(inst.calls))
    monkeypatch.setenv("NOVA_UPDATE_NO_RESTART", "1")
    monkeypatch.setattr(updater.native, "build_status", lambda: {"state": "none"})
    monkeypatch.setattr(openai_api, "_voice_seen", 0.0)
    (inst.calls / "slow").touch()
    for name in ("update-status.json", "update-pending.json", "update-previous.json"):
        (data_dir / name).unlink(missing_ok=True)
    client = TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    try:
        r = client.post("/api/update", json={"mode": "now"}, headers={"X-Nova": "1"})
        assert r.status_code == 200, r.text
        assert updater.blocking() and client.get("/api/update/status").json()["state"] == "running"
        # Deuxième clic (autre appareil) : refusé, un seul update.sh.
        again = client.post("/api/update", json={"mode": "now"}, headers={"X-Nova": "1"})
        assert again.status_code == 409 and "déjà en cours" in again.json()["detail"]
        deadline = time.time() + 60
        while time.time() < deadline and client.get("/api/update/status").json()["state"] == "running":
            time.sleep(0.3)
        st = client.get("/api/update/status").json()
        assert st["state"] == "ok" and st["to"] == v2 and inst.head() == v2, st
        assert not updater.blocking()
        info = client.get("/api/update?cached=1").json()
        assert info["previous"]["from"] == v1 and info["previous"]["to"] == v2
        assert not inst.restarted()
    finally:
        for name in ("update-status.json", "update-pending.json", "update-previous.json"):
            (data_dir / name).unlink(missing_ok=True)
