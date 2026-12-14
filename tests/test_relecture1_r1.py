"""Relecture 1, lot sécurité : sort --compress-program et GNU sed, règles préfixes de Claude Code en Demander,
lecture de secrets par recherche récursive ou motif, « # » entre guillemets, motif de Grep, « rm » dans une
adresse, effacements Windows, écrasements de files_move_batch, remember_conversation."""

import asyncio
import json
import os
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import oskit
from backend.agent import Agent
from mcp_servers.macos_tools import classify_shell
from mcp_servers.registry import REGISTRY, _is_destructive_shell


def _os(monkeypatch, name: str, sandbox: str | None) -> None:
    monkeypatch.setattr(oskit, "OS", name)
    monkeypatch.setattr(oskit, "IS_MAC", name == "macos")
    monkeypatch.setattr(oskit, "IS_LINUX", name == "linux")
    monkeypatch.setattr(oskit, "IS_WIN", name == "windows")
    monkeypatch.setattr(oskit, "shell_sandbox", lambda: (sandbox, ""))


@pytest.fixture
def macos(monkeypatch):
    _os(monkeypatch, "macos", "sandbox-exec")


def _destructive(cmd: str) -> bool:
    why = classify_shell(cmd)
    return bool(why and _is_destructive_shell(why, cmd))


def _decider(mode: str, critical: bool = True):
    asked: list[str] = []

    async def ask(name, args, reason, risk="", conversation_id=None, **_k):
        asked.append(reason)
        return SimpleNamespace(approved=False)

    fake = SimpleNamespace(permission_mode=mode, confirm_critical_external=critical, broker=SimpleNamespace(ask=ask),
                           _session_allowed={})

    def decide(tool, args):
        allow, _ = asyncio.run(Agent.decide_external(fake, tool, args, conversation_id="c"))
        return allow, bool(asked and asked.pop())

    return decide


# ---------------------------------------------------------------- 1. programmes lancés par sort et sed
@pytest.mark.parametrize("sandbox", ["sandbox-exec", "bubblewrap", None])
@pytest.mark.parametrize("cmd", ["sort -S 1K --compress-program sh notes.txt", "sort --compress=python3 -S 1K f",
                                 "sort --compress-program=sh /etc/hosts", "echo x | sort --compress-program=sh"])
def test_sort_compress_program_valide(monkeypatch, sandbox, cmd):
    _os(monkeypatch, "linux" if sandbox != "sandbox-exec" else "macos", sandbox)
    assert _destructive(cmd)


def test_sed_gnu_valide_meme_sous_bubblewrap(monkeypatch):
    _os(monkeypatch, "linux", "bubblewrap")
    assert classify_shell("sed -n /x/p f") is not None
    assert classify_shell("sed -n 1p f") is None   # numéros de ligne et p : ni e ni w possibles
    assert classify_shell("sort -u f") is None
    _os(monkeypatch, "macos", "sandbox-exec")
    assert classify_shell("sed -n 1p f") is None


# ---------------------------------------------------------------- 2. règles préfixes de Claude Code
@pytest.mark.skipif(os.name == "nt", reason="faux binaire en script")
@pytest.mark.parametrize("mode", ["ask", "auto"])
def test_claude_sans_regle_git_diff_ni_log(tmp_path, monkeypatch, mode):
    from backend.config import settings
    from mcp_servers import claude_delegate

    argv_file = tmp_path / "argv.json"
    fake = tmp_path / "claude"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        f"open({str(argv_file)!r}, 'w', encoding='utf-8').write(json.dumps(sys.argv))\n"
        "print(json.dumps({'type': 'result', 'result': 'ok', 'session_id': 's'}))\n",
        encoding="utf-8",
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(claude_delegate, "_claude_binary", lambda: str(fake))
    monkeypatch.setattr(settings.claude, "config_dir", "")
    monkeypatch.setattr(settings.claude, "allowed_tools",
                        ["Bash(git status:*)", "Bash(git diff:*)", "Bash(git log:*)", "Bash(ls:*)", "Bash(npm run:*)"])
    asyncio.run(claude_delegate.run_claude(str(tmp_path), "tâche", studio_mode=mode))
    argv = json.loads(argv_file.read_text(encoding="utf-8"))
    allowed = argv[argv.index("--allowedTools") + 1].split(",")
    assert "Bash(git diff:*)" not in allowed and "Bash(git log:*)" not in allowed
    assert allowed == (["Bash(git status:*)", "Bash(ls:*)"] if mode == "ask"
                       else ["Bash(git status:*)", "Bash(ls:*)", "Bash(npm run:*)"])
    # Lecture des secrets : demandée par Claude Code, donc soumise à nova-permission.
    ask = json.loads(Path(argv[argv.index("--settings") + 1]).read_text(encoding="utf-8"))["permissions"]["ask"]
    assert "Read(~/.ssh/**)" in ask and "Read(**/.env)" in ask and "Read(**/app_token)" in ask
    assert any(r.startswith("Read(//") and r.endswith("/**)") for r in ask)


def test_git_diff_output_reste_dangereux(macos):
    assert _destructive("git diff --no-index /dev/null x --output=/tmp/x")
    assert _destructive("git log -1 --output=.git/config")


# ---------------------------------------------------------------- 3. secrets lus par recherche ou motif
@pytest.mark.parametrize("cmd", ["grep -rA60 'PRIVATE KEY' ~/", "cat ~/.s?h/id_ed2551*",
                                 "grep -r '' ~ --include=app_token", "grep -R KEY /", "rg --hidden KEY ~",
                                 "grep -e KEY -r ~/*", "cat ~/.*/id_rsa"])
def test_secret_par_recherche_recursive_ou_motif(macos, cmd):
    if os.name == "nt" and cmd.endswith(" /"):
        pytest.skip("« / » n'est pas la racine qui contient le dossier personnel sous Windows")
    assert _decider("auto")("Bash", {"command": cmd}) == (False, True)


# Options dont la valeur est facultative pour un grep réel (« --context » pour celui de macOS, « --sort » pour
# ugrep, le grep du Bash de Claude Code) : le mot suivant est le motif, le fichier lu reste vérifié.
@pytest.mark.parametrize("cmd", ["grep --sort SECRET .env", "grep --context SECRET .env",
                                 "/usr/bin/grep --context KEY credentials.json", "egrep --sortr KEY .env",
                                 "grep --glob x KEY .env"])
def test_grep_option_a_valeur_facultative(macos, cmd):
    assert _decider("auto")("Bash", {"command": cmd}) == (False, True)


def test_rg_options_a_valeur(macos):
    decide = _decider("auto")
    # Pour rg ces options ont toujours une valeur : le motif n'est pas lu comme un fichier.
    assert decide("Bash", {"command": "rg --sort path power_token backend"}) == (True, False)
    assert decide("Bash", {"command": "rg --context 2 power_token backend"}) == (True, False)
    assert decide("Bash", {"command": "rg --sort path KEY .env"}) == (False, True)


# Expansion d'accolades du shell : même effet qu'un motif.
@pytest.mark.parametrize("cmd", ["cat ~/.{ssh,aws}/*", "grep -r KEY ~/.{ssh,x}", "cat ~/{.ssh,x}/id_rsa",
                                 "cat ~/.ss{h,}/id_ed25519", "cat ~/.{r..t}sh/id_rsa", "grep -r KEY ~/{.s,.a}*",
                                 "cat {~/.ssh/id_rsa,x}"])
def test_secret_par_accolades(macos, cmd):
    assert _decider("auto")("Bash", {"command": cmd}) == (False, True)


def test_accolades_ordinaires_libres(macos):
    from backend.agent import _secret_word_in

    decide = _decider("auto")
    for cmd in ("ls src/{a,b}", "cat backend/{agent,config}.py", "echo {1..5}", "echo {1..100000}"):
        assert decide("Bash", {"command": cmd}) == (True, False), cmd
    assert _secret_word_in("find . -name '*.py' -exec wc -l {} +") is None
    assert decide("Glob", {"pattern": "~/.{ssh,aws}/**"}) == (False, True)


def test_grep_de_claude_sur_le_dossier_personnel(macos):
    decide = _decider("auto")
    assert decide("Grep", {"pattern": "PRIVATE KEY", "path": "~"}) == (False, True)
    assert decide("Grep", {"pattern": "PRIVATE KEY", "path": str(Path.home())}) == (False, True)
    assert decide("Glob", {"pattern": "~/.s?h/*"}) == (False, True)


def test_recherche_ordinaire_libre(macos):
    decide = _decider("auto")
    for cmd in ("grep -rn TODO backend", "grep -rn TODO /projet/src", "rg -n 'def main' src", "ls -la ~/"):
        assert decide("Bash", {"command": cmd}) == (True, False), cmd


# ---------------------------------------------------------------- 4. « # » entre guillemets
@pytest.mark.parametrize("cmd", ['git commit -m "Fix #12 (crash au démarrage)"',
                                 'gh pr create --title "fix(ui): bouton" --body "Closes #4"',
                                 "git commit -m 'feat(api): #3'", 'echo "a#(b)"'])
def test_diese_entre_guillemets_pas_dangereux(macos, cmd):
    assert not _destructive(cmd)


@pytest.mark.parametrize("cmd", ["echo hi # $'\\'\nls *(e:'kill -9 1234':)", "ls # (x)",
                                 "echo hi #\"\nls *(e:'rm x':)\""])
def test_commentaire_toujours_lu(macos, cmd):
    assert _destructive(cmd)


# ---------------------------------------------------------------- 5. motif de Grep et gabarits
@pytest.mark.parametrize("pattern", ["\\.env", "power_token", "credentials", "config.local.yaml"])
def test_motif_de_grep_n_est_pas_un_chemin(macos, pattern):
    assert _decider("auto")("Grep", {"pattern": pattern, "path": "backend"}) == (True, False)


def test_bash_motif_et_gabarit(macos):
    decide = _decider("auto")
    assert decide("Bash", {"command": "grep -rn power_token backend"}) == (True, False)
    assert decide("Bash", {"command": "git diff .env.example"}) == (True, False)
    # Le fichier lu reste repéré, et le motif quand il a la forme d'un chemin.
    assert decide("Bash", {"command": "grep -rn KEY .env"}) == (False, True)
    assert decide("Bash", {"command": "grep -e x power_token"}) == (False, True)
    assert decide("Bash", {"command": "grep ~/.ssh/id_rsa f"}) == (False, True)
    assert decide("Glob", {"pattern": "**/.env"}) == (False, True)


# ---------------------------------------------------------------- 6. « rm » dans une adresse
def test_rm_dans_une_adresse_pas_destructif(macos):
    for url in ("https://docs.python.org/3/library/string.html#format-specification-mini-language",
                "https://exemple.test/settings/permissions", "https://exemple.test/terms"):
        assert not _is_destructive_shell(f"Claude Code veut ouvrir {url}", "")
        # Sans limite + confirmation des actions critiques : une adresse ne demande pas de validation.
        assert _decider("unrestricted")("WebFetch", {"url": url}) == (True, False)
    why = classify_shell("./scripts/format.sh")
    assert why and not _is_destructive_shell(why, "./scripts/format.sh")
    assert _is_destructive_shell("« rm » peut modifier le système")
    assert _is_destructive_shell("Commande mal formée")
    assert _decider("unrestricted")("Bash", {"command": "rm -rf x"}) == (False, True)


# ---------------------------------------------------------------- 7. effacements Windows
@pytest.mark.parametrize("cmd", ["robocopy C:\\vide C:\\Users\\moi\\Documents /MIR",
                                 "robocopy C:\\a C:\\b /PURGE",
                                 "Get-ChildItem | ForEach-Object { [IO.File]::WriteAllText($_.FullName, '') }",
                                 "$p='Remove-It'+'em'; & $p C:\\x", "$p='Remove-It'+'em'; & \"$p\" C:\\x",
                                 "& \"$p\" C:\\x"])
def test_windows_effacements_jamais_couverts(monkeypatch, cmd):
    _os(monkeypatch, "windows", None)
    ctx = {"permission_mode": "auto", "session_allowed_tools": {"run_shell"}}
    assert REGISTRY["run_shell"].confirmation_reason({"command": cmd}, ctx) is not None
    ctx = {"permission_mode": "unrestricted", "confirm_critical_external": True}
    assert REGISTRY["run_shell"].confirmation_reason({"command": cmd}, ctx) is not None


def test_windows_commande_ordinaire_couverte(monkeypatch):
    _os(monkeypatch, "windows", None)
    ctx = {"permission_mode": "auto", "session_allowed_tools": {"run_shell"}}
    assert REGISTRY["run_shell"].confirmation_reason({"command": "git pull"}, ctx) is None
    assert REGISTRY["run_shell"].confirmation_reason({"command": "& 'C:\\Program Files\\Git\\bin\\git.exe' pull"},
                                                     ctx) is None


# ---------------------------------------------------------------- 8. écrasements de files_move_batch
def test_deplacement_qui_ecrase_jamais_couvert(tmp_path):
    for name in ("src_a.txt", "src_b.txt", "dst_a.txt", "dst_b.txt", "src_c.txt"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    ops = [{"src": str(tmp_path / f"src_{k}.txt"), "dst": str(tmp_path / f"dst_{k}.txt")} for k in "ab"]
    spec = REGISTRY["files_move_batch"]
    reason = spec.confirmation_reason({"operations": ops}, {"permission_mode": "auto"})
    assert reason and "dst_a.txt" in reason and "dst_b.txt" in reason and "2 fichiers" in reason
    for ctx in ({"permission_mode": "auto", "session_allowed_tools": {"files_move_batch"}},
                {"permission_mode": "ask", "session_allowed_tools": {"files_move_batch"}},
                {"permission_mode": "unrestricted", "confirm_critical_external": True}):
        assert spec.confirmation_reason({"operations": ops}, ctx) == reason
    # Un déplacement sans écrasement reste couvert par « Toujours ».
    simple = [{"src": str(tmp_path / "src_c.txt"), "dst": str(tmp_path / "neuf.txt")}]
    ctx = {"permission_mode": "ask", "session_allowed_tools": {"files_move_batch"}}
    assert spec.confirmation_reason({"operations": simple}, ctx) is None


# ---------------------------------------------------------------- 9. remember_conversation
def test_remember_conversation_passe_par_remember_shown(monkeypatch):
    from backend import ollama_api

    calls = []
    store = SimpleNamespace(messages=lambda cid: [{"role": "user", "content": "Salut"},
                                                  {"role": "assistant", "content": "Bonjour"}])
    monkeypatch.setattr(ollama_api, "remember_shown", lambda *a, **k: calls.append(a))
    ollama_api.remember_conversation("c1", store)
    assert calls == [("c1", store, [{"role": "user", "content": "Salut"}], "Bonjour")]


def test_bash_de_claude_juge_sans_bac_a_sable(monkeypatch):
    """Le Bash de Claude Code tourne hors du bac à sable de Nova : une écriture par sort -o ou tree -o est validée."""
    from backend import oskit
    from mcp_servers import macos_tools

    monkeypatch.setattr(oskit, "IS_WIN", False)
    monkeypatch.setattr(oskit, "shell_sandbox", lambda: ("sandbox-exec", ""))
    for cmd in ("sort -o ~/.zshrc x", "tree -o out ."):
        assert macos_tools.classify_shell(cmd) is None              # run_shell : le bac à sable arrête l'écriture
        assert macos_tools.classify_shell(cmd, sandboxed=False)     # Claude Code : validation
    assert macos_tools.classify_shell("ls -la", sandboxed=False) is None
