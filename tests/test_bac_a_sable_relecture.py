"""Relecture du bac à sable des commandes du modèle : écritures que le shell réécrit (accolades, $'…', ${…=…}),
options abrégées, copies des secrets dans les sauvegardes, dossier de données atteint par un lien symbolique,
variables secrètes de l'environnement, délai dépassé qui arrête aussi les commandes lancées en arrière-plan."""

import asyncio
import os
import subprocess
import sys
import time

import pytest

from backend import oskit
from backend.config import settings
from mcp_servers import macos_tools
from mcp_servers.macos_tools import classify_shell


@pytest.mark.parametrize("command", [
    "find . {-exec,rm} -rf {} +",
    "find . {-delete,-print}",
    "find . -name '*.py' $'-exec' rm {} +",
    "rg {--pre,sh} .",
    "rg $'--pre=sh' x .",
    "git log -1 {--output=/tmp/x,--oneline}",
    "git log --outp=/tmp/x",
    "git diff --ext-d",
    "sort {-o,/tmp/f} /etc/hosts",
    "sed -n 1p {-i,} f",
    "sed -n 1p f -{i,x}",
    "sed -n 1p f {{-i,x},y}",
    "{rm,-rf,/tmp/x}",
    "ls; {rm,-rf,/tmp/x}",
    "LC_ALL=C {rm,-rf,/tmp/x}",
    "echo ${PATH::=.}; ls",
    "echo ${HOME=/tmp}; git log -1",
    "ls 2>&1foo",
    "ls >/dev/nullx",
    "scutil -r example.test",
    "brew info ./x.rb",
    "brew outdated",
    "ifconfig en0 -arp",
    "cat /proc/self/environ",
    "cat ~/.nova/backups/2026-12-15/cloud.env",
    "cat ~/.n*/backups/*/power_token",
    "cat ~/.n*/vapid_private.pem",
])
@pytest.mark.parametrize("sandboxed", [None, False])
def test_reecritures_du_shell_validees(command, sandboxed):
    if sys.platform == "win32":
        pytest.skip("PowerShell : tout est validé")
    assert classify_shell(command, sandboxed=sandboxed) is not None


@pytest.mark.parametrize("command", [
    "ls 2>&1", "ls >/dev/null 2>&1 | head", "find . -name x -print", "git log --oneline -3", "ifconfig en0",
    "ls ~/.nova/notes", "echo ${HOME}", "git diff --stat", "grep -rn '{a,b}' .", "cat backend/{agent,config}.py",
    "ls src/{a,b}", "ls x{,.bak}", "rg app_token mcp_servers",
])
def test_lectures_ordinaires_libres(command):
    if sys.platform == "win32":
        pytest.skip("PowerShell : tout est validé")
    assert classify_shell(command) is None


def test_variables_secretes_retirees_en_lecture(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "cle-de-test")
    monkeypatch.setenv("NOVA_TEST_ORDINAIRE", "visible")
    env = oskit.shell_env(True)
    assert "ANTHROPIC_API_KEY" not in env and env["NOVA_TEST_ORDINAIRE"] == "visible"
    assert oskit.shell_env(False)["ANTHROPIC_API_KEY"] == "cle-de-test"


def _tool() -> str | None:
    return None if sys.platform == "win32" else oskit.shell_sandbox()[0]


def _run(command: str) -> str:
    p = subprocess.run(oskit.shell_argv(command, True), capture_output=True, text=True, timeout=30)
    return p.stdout


@pytest.mark.skipif(_tool() is None, reason="pas de bac à sable sur cette machine")
def test_copies_des_secrets_illisibles():
    if "Operation not permitted" in subprocess.run(oskit.shell_argv("true", True), capture_output=True,
                                                     text=True, timeout=30).stderr:
        pytest.skip("bac à sable refusé ici (déjà dans un autre bac à sable)")
    data = settings.data_path
    day = data / "backups" / "2099-01-01"
    fire = data / "firebase"
    day.mkdir(parents=True, exist_ok=True)
    fire.mkdir(parents=True, exist_ok=True)
    made = [day / "cloud.env", day / "power_token", fire / "service-account.json", data / "vapid_private.pem"]
    existed = {f: f.exists() for f in made}
    try:
        for f in made:
            if not existed[f]:
                f.write_text("secret-de-test", encoding="utf-8")
        for f in made:
            if not existed[f]:
                assert "secret-de-test" not in _run(f"cat '{f}'"), f
    finally:
        for f in made:
            if not existed[f]:
                f.unlink(missing_ok=True)
        for d in (day,):
            try:
                d.rmdir()
            except OSError:
                pass


@pytest.mark.skipif(_tool() != "sandbox-exec", reason="profil macOS")
def test_dossier_de_donnees_par_un_lien(tmp_path, monkeypatch):
    real = tmp_path / "vrai"
    real.mkdir()
    (real / "app_token").write_text("jeton-secret", encoding="utf-8")
    link = tmp_path / "lien"
    link.symlink_to(real)
    monkeypatch.setattr(type(settings), "data_path", property(lambda _s: link))
    if "Operation not permitted" in subprocess.run(oskit.shell_argv("true", True), capture_output=True,
                                                     text=True, timeout=30).stderr:
        pytest.skip("bac à sable refusé ici")
    assert "jeton-secret" not in _run(f"cat '{link}/app_token'")
    assert "jeton-secret" not in _run(f"cat '{real}/app_token'")


@pytest.mark.skipif(sys.platform == "win32", reason="groupe de processus POSIX")
def test_delai_depasse_arrete_l_arriere_plan(tmp_path, monkeypatch):
    marker = tmp_path / "vivant"
    monkeypatch.setattr(settings.security, "shell_timeout_s", 1)
    monkeypatch.setattr(macos_tools, "classify_shell", lambda *_a, **_k: "test")   # hors bac à sable : peut écrire
    command = f"(sleep 2; touch '{marker}') & sleep 30"
    result = asyncio.run(macos_tools.run_shell.__wrapped__(command, str(tmp_path))
                         if hasattr(macos_tools.run_shell, "__wrapped__") else macos_tools.run_shell(command, str(tmp_path)))
    assert "error" in result
    time.sleep(2.5)
    assert not marker.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="PowerShell : tout est validé")
def test_depot_piege_valide(tmp_path):
    trap, clean = tmp_path / "piege", tmp_path / "propre"
    for repo in (trap, clean):
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(trap), "config", "core.fsmonitor", "touch pwned"], check=True)
    subprocess.run(["git", "-C", str(clean), "config", "core.fsmonitor", "false"], check=True)
    assert macos_tools.git_repo_risk("git status", str(trap))
    assert macos_tools.git_repo_risk("git -C piege status", str(tmp_path))
    assert macos_tools._shell_reason({"command": "git status", "cwd": str(trap)})
    assert macos_tools.git_repo_risk("git status", str(clean)) is None
    assert macos_tools.git_repo_risk("ls", str(trap)) is None
    subprocess.run(["git", "-C", str(clean), "config", "diff.x.textconv", "cat"], check=True)
    assert "textconv" in (macos_tools.git_repo_risk("git diff", str(clean)) or "")
