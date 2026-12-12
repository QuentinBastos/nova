"""Panneau Session du Studio : informations d'une conversation, diff d'un fichier du projet (lecture seule, dossier
de la conversation seulement), et remplissage du contexte tiré du récit de Claude Code."""

import shutil
import subprocess

import pytest
from starlette.testclient import TestClient

from backend import devices, session_info
from backend.agent_events import AgentTrace, ClaudeStreamAdapter
from backend.main import app, memory

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git absent")

LOCAL = ("127.0.0.1", 50000)


def _git(repo, *args):
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c",
                    "commit.gpgsign=false", *args], cwd=repo, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "projet"
    root.mkdir()
    _git(root, "init", "-q", "-b", "travail")
    (root / "app.py").write_text("a = 1\nb = 2\n", encoding="utf-8")
    (root / "reste.py").write_text("x = 1\n", encoding="utf-8")
    (root / "CLAUDE.md").write_text("consignes\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "départ")
    (root / "app.py").write_text("a = 1\nb = 3\nc = 4\n", encoding="utf-8")
    (root / "nouveau.txt").write_bytes(b"un\ndeux\n")   # fins de ligne identiques sous Windows
    (tmp_path / "secret.txt").write_text("hors du projet\n", encoding="utf-8")
    session_info.clear_cache()
    return root


@pytest.fixture
def studio():
    token, _ = devices.register("Studio de test", "browser")
    return TestClient(app, client=LOCAL, base_url="http://127.0.0.1:8420", headers={"x-nova-token": token})


def _conversation(**meta):
    cid = memory.create_conversation("Session")
    if meta:
        memory.set_meta(cid, **meta)
    return cid


def test_infos_de_session(studio, repo):
    cid = _conversation(claude_project=str(repo), claude_session="0123abcd-0000")
    r = studio.get(f"/api/conversations/{cid}/session")
    assert r.status_code == 200
    data = r.json()
    env = data["environment"]
    assert env["engine"] == "Claude Code" and env["branch"] == "travail"
    assert env["project_path"] == str(repo.resolve())
    labels = [m["label"] for m in data["memory"]]
    assert "Mémoire de Nova" in labels and "Conversations de Nova" in labels
    assert "Consignes du projet (CLAUDE.md)" in labels
    files = {f["path"]: f for f in data["changes"]["files"]}
    assert files["app.py"]["added"] == 2 and files["app.py"]["removed"] == 1
    assert files["nouveau.txt"]["status"] == "untracked" and files["nouveau.txt"]["added"] == 2
    assert "reste.py" not in files and data["changes"]["total"] == 2


def test_conversation_sans_projet(studio):
    cid = _conversation()
    data = studio.get(f"/api/conversations/{cid}/session").json()
    assert data["environment"]["project"] is None and data["changes"] is None
    assert studio.get(f"/api/conversations/{cid}/diff", params={"file": "app.py"}).status_code == 404


def test_appareil_appaire_seulement(repo):
    cid = _conversation(claude_project=str(repo))
    native = TestClient(app, client=LOCAL, base_url="http://127.0.0.1:8420")
    assert native.get(f"/api/conversations/{cid}/session").status_code == 403
    assert native.get(f"/api/conversations/{cid}/diff", params={"file": "app.py"}).status_code == 403


def test_conversation_inconnue(studio):
    assert studio.get("/api/conversations/inexistante/session").status_code == 404


def test_diff_d_un_fichier(studio, repo):
    cid = _conversation(claude_project=str(repo))
    r = studio.get(f"/api/conversations/{cid}/diff", params={"file": "app.py"})
    assert r.status_code == 200
    diff = r.json()["diff"]
    assert "-b = 2" in diff and "+b = 3" in diff and "+c = 4" in diff
    new = studio.get(f"/api/conversations/{cid}/diff", params={"file": "nouveau.txt"}).json()
    assert new["status"] == "untracked" and "+un\n+deux\n" in new["diff"]


@pytest.mark.parametrize("file", ["../secret.txt", "/etc/passwd", "sous/../../secret.txt", "", "C:/x", "a\\b",
                                  "reste.py", "absent.py", "./app.py"])
def test_diff_chemins_refuses(studio, repo, file):
    cid = _conversation(claude_project=str(repo))
    assert studio.get(f"/api/conversations/{cid}/diff", params={"file": file}).status_code == 400


def test_diff_lien_hors_du_projet(studio, repo):
    (repo / "lien.txt").symlink_to(repo.parent / "secret.txt")
    with pytest.raises(ValueError):
        session_info.safe_relative(repo, "lien.txt")
    cid = _conversation(claude_project=str(repo))
    assert studio.get(f"/api/conversations/{cid}/diff", params={"file": "lien.txt"}).status_code == 400


def test_diff_borne(studio, repo, monkeypatch):
    monkeypatch.setattr(session_info, "MAX_DIFF_LINES", 3)
    cid = _conversation(claude_project=str(repo))
    data = studio.get(f"/api/conversations/{cid}/diff", params={"file": "app.py"}).json()
    assert data["truncated"] is True and len(data["diff"].splitlines()) == 3


def test_git_ne_change_rien(repo):
    index = (repo / ".git" / "index").read_bytes()
    session_info.changes(repo)
    session_info.file_diff(repo, "app.py")
    assert (repo / ".git" / "index").read_bytes() == index


def test_chemin_raccourci(monkeypatch, tmp_path):
    monkeypatch.setattr(session_info.Path, "home", lambda: tmp_path)
    assert session_info.short(tmp_path / "x") == "~" + session_info.os.sep + "x"
    assert session_info.short(tmp_path) == "~"
    assert session_info.short("/ailleurs") == "/ailleurs"


def test_remplissage_du_contexte():
    adapter = ClaudeStreamAdapter("/p")
    trace = AgentTrace()
    lines = [
        {"type": "system", "subtype": "init", "model": "claude-x", "permissionMode": "acceptEdits"},
        {"type": "assistant", "parent_tool_use_id": None, "message": {"id": "m1", "content": [], "usage": {
            "input_tokens": 10, "cache_creation_input_tokens": 1000, "cache_read_input_tokens": 20000,
            "output_tokens": 90}}},
        # Même message découpé : pas compté deux fois ; sous-agent : ignoré.
        {"type": "assistant", "parent_tool_use_id": None, "message": {"id": "m1", "content": [], "usage": {
            "input_tokens": 10}}},
        {"type": "assistant", "parent_tool_use_id": "t1", "message": {"id": "m2", "content": [], "usage": {
            "input_tokens": 99999}}},
        {"type": "result", "modelUsage": {"claude-petit": {"inputTokens": 5, "contextWindow": 100000},
                                          "claude-x": {"inputTokens": 10, "contextWindow": 200000}}},
    ]
    for line in lines:
        for ev in adapter.feed(line):
            trace.apply(ev)
    ctx = trace.get("context", "context")
    assert ctx == {"kind": "context", "id": "context", "model": "claude-x", "permission_mode": "acceptEdits",
                   "used": 21100, "window": 200000}
