import pytest

from backend import oskit
from mcp_servers.macos_tools import classify_shell
from mcp_servers.registry import _is_destructive_shell


@pytest.fixture
def macos(monkeypatch):
    monkeypatch.setattr(oskit, "OS", "macos")
    monkeypatch.setattr(oskit, "IS_MAC", True)
    monkeypatch.setattr(oskit, "IS_LINUX", False)
    monkeypatch.setattr(oskit, "IS_WIN", False)
    monkeypatch.setattr(oskit, "shell_sandbox", lambda: ("sandbox-exec", ""))


@pytest.fixture
def linux_sans_bac(monkeypatch):
    monkeypatch.setattr(oskit, "OS", "linux")
    monkeypatch.setattr(oskit, "IS_MAC", False)
    monkeypatch.setattr(oskit, "IS_LINUX", True)
    monkeypatch.setattr(oskit, "IS_WIN", False)
    monkeypatch.setattr(oskit, "shell_sandbox", lambda: (None, "absent"))


def destructive(cmd: str) -> bool:
    why = classify_shell(cmd)
    return bool(why and _is_destructive_shell(why))


@pytest.mark.parametrize("cmd", ["ls -la", "git status", "git log --oneline", "git branch -a", "cat f | sort"])
def test_lecture_sans_validation(macos, cmd):
    assert classify_shell(cmd) is None


@pytest.mark.parametrize("cmd", ["rm -rf x", "git reset --hard HEAD~1", "git clean -fd", "git checkout -- a.py",
                                 "git branch -D x", "git push --force", "git stash drop"])
def test_destructif(macos, cmd):
    assert destructive(cmd)


@pytest.mark.parametrize("cmd", ["git push origin main", "git commit -m x", "git branch nouvelle", "git tag -d v1",
                                 "git remote add o u", "sed -Ei s/a/b/ f", "systemctl --user stop x"])
def test_ecriture_validee(macos, cmd):
    assert classify_shell(cmd) is not None


def test_linux_sans_bac_a_sable(linux_sans_bac):
    assert classify_shell("sed -n /x/p f") is not None
    assert classify_shell("sed -n 1p f") is None   # numéros de ligne et p : ni e ni w possibles
    assert classify_shell("sort -o x y") is not None
    assert classify_shell("cat f | sort") is None


def test_windows_tout_est_valide(monkeypatch):
    monkeypatch.setattr(oskit, "IS_WIN", True)
    assert classify_shell("Get-ChildItem") is not None
    assert destructive("Remove-Item -Recurse C:\\x")
