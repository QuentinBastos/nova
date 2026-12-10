"""Installateurs : options de install.sh, services launchd désactivés, unités systemd, scripts publics, Docker."""

import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
INSTALL = ROOT / "scripts" / "install.sh"
INSTALL_MAC = ROOT / "scripts" / "install_mac.sh"

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="bash requis")


def run(args: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=30, **kw)


# ---------------------------------------------------------------- options de install.sh
@pytest.mark.parametrize("opt, msg", [("--dir", "--dir demande un dossier"), ("--model", "--model demande")])
def test_option_sans_valeur(opt, msg):
    r = run(["bash", str(INSTALL), opt])
    assert r.returncode == 2
    assert msg in r.stderr
    assert "unbound variable" not in r.stderr


def test_aide_depuis_le_fichier():
    r = run(["bash", str(INSTALL), "--help"])
    assert r.returncode == 0
    assert "--no-service" in r.stdout
    assert "set -euo pipefail" not in r.stdout
    assert "shellcheck" not in r.stdout


def test_aide_en_mode_une_ligne():
    r = run(["bash", "-s", "--", "--help"], input=INSTALL.read_text())
    assert r.returncode == 0
    assert "--tailscale" in r.stdout


# ---------------------------------------------------------------- launchd : service désactivé par un interrupteur
FAKE_LAUNCHCTL = """#!/usr/bin/env bash
# Faux launchctl : bootstrap refuse un service désactivé, comme le vrai.
st="$FAKE_STATE"; echo "$*" >> "$st/calls"
case "$1" in
  print) [[ -f "$st/loaded.${2##*/}" ]] ;;
  bootout) rm -f "$st/loaded.${2##*/}" ;;
  disable) touch "$st/disabled.${2##*/}" ;;
  enable) rm -f "$st/disabled.${2##*/}" ;;
  bootstrap) l="$(basename "$3" .plist)"; [[ -f "$st/disabled.$l" ]] && exit 5; touch "$st/loaded.$l" ;;
esac
"""


@pytest.fixture
def fake_launchctl(tmp_path):
    bindir, state = tmp_path / "bin", tmp_path / "state"
    bindir.mkdir()
    state.mkdir()
    lc = bindir / "launchctl"
    lc.write_text(FAKE_LAUNCHCTL)
    lc.chmod(0o755)
    return bindir, state


def _function(text: str, name: str) -> str:
    m = re.search(rf"^( *){name}\(\) \{{.*?^\1\}}$", text, re.S | re.M)
    assert m, name
    return m.group(0)


def _env(tmp_path, bindir, state):
    return {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "FAKE_STATE": str(state)}


def test_install_sh_relance_un_service_desactive(tmp_path, fake_launchctl):
    bindir, state = fake_launchctl
    (state / "disabled.com.nova.agent").touch()  # « Tout couper » de Nova.app, nova_power.sh off
    agents = tmp_path / "LaunchAgents"
    agents.mkdir()
    script = (f'set -euo pipefail\nAGENTS="{agents}"; UIDN=501; SVC_PATH=/usr/bin; LOGS="{tmp_path}"\n'
              + _function(INSTALL.read_text(), "plist")
              + '\nplist com.nova.agent /tmp backend "PYTHONUNBUFFERED=1" /usr/bin/python3 -m x\n'
              + 'ON_DEMAND=1 plist com.nova.voice /tmp voice "" /usr/bin/python3 agent.py start\necho fini\n')
    r = run(["bash", "-c", script], env=_env(tmp_path, bindir, state))
    assert r.returncode == 0, r.stderr
    assert "fini" in r.stdout
    assert (state / "loaded.com.nova.agent").exists()
    # Service à la demande, éteint : il reste éteint (l'interrupteur décide).
    assert not (state / "loaded.com.nova.voice").exists()
    assert (state / "disabled.com.nova.voice").exists()


def test_install_mac_relance_un_service_desactive(tmp_path, fake_launchctl):
    bindir, state = fake_launchctl
    (state / "disabled.com.nova.ollama").touch()  # fin du premier passage : nova_power.sh off all
    agents = tmp_path / "LaunchAgents"
    agents.mkdir()
    (agents / "com.nova.ollama.plist").write_text("<plist/>")
    script = (f'set -euo pipefail\nAGENTS="{agents}"; UID_NUM=501\n'
              + _function(INSTALL_MAC.read_text(), "reload_agent")
              + "\nreload_agent com.nova.ollama\necho fini\n")
    r = run(["bash", "-c", script], env=_env(tmp_path, bindir, state))
    assert r.returncode == 0, r.stderr
    assert (state / "loaded.com.nova.ollama").exists()


# ---------------------------------------------------------------- systemd : dépôt dont le chemin a une espace
def test_unites_systemd_avec_espace(tmp_path):
    text = INSTALL.read_text()
    blocks = re.findall(r'cat > "\$UNITS/([\w.-]+)" <<UNIT\n(.*?)\nUNIT\n', text, re.S)
    assert {name for name, _ in blocks} >= {"nova-agent.service", "nova-ui.service", "nova-livekit.service",
                                            "nova-voice.service"}
    repo = "/home/sam/mon nova"
    values = {"REPO": repo, "PY": f"{repo}/.venv/bin/python", "NODE_BIN": "/home/sam/.local/share/nova/node/bin/node",
              "NEXT": f"{repo}/livekit_app/node_modules/next/dist/bin/next", "LK": "/home/sam/.local/bin/livekit-server",
              "VOICE_PY": f"{repo}/voice_agent/.venv/bin/python", "SVC_PATH": "/home/sam/.local/bin:/usr/bin",
              "LOGS": "/home/sam/.nova/logs", "API_PORT": "8420", "UI_PORT": "8430"}
    assign = "".join(f"{k}={shlex.quote(v)}\n" for k, v in values.items())
    expected = {"nova-agent.service": values["PY"], "nova-ui.service": values["NODE_BIN"],
                "nova-livekit.service": values["LK"], "nova-voice.service": values["VOICE_PY"]}
    for name, body in blocks:
        r = run(["bash", "-c", f"{assign}cat <<UNIT\n{body}\nUNIT\n"])
        unit = dict(line.split("=", 1) for line in r.stdout.splitlines() if "=" in line and not line.startswith("["))
        # systemd découpe ExecStart comme un shell : guillemets doubles respectés.
        argv = shlex.split(unit["ExecStart"])
        assert argv[0] == expected[name], name
        if name == "nova-ui.service":
            assert argv[1] == values["NEXT"]
        paths = [line for line in r.stdout.splitlines() if line.startswith("Environment=") and "PATH=" in line]
        assert paths and all(line.startswith('Environment="PATH=') for line in paths), name


# ---------------------------------------------------------------- scripts publics : rien chez les logiciels tiers
@pytest.mark.parametrize("path", ["scripts/install_mac.sh", "scripts/nova_power.sh", "scripts/remote_access.sh"])
def test_pas_de_service_tiers(path):
    text = (ROOT / path).read_text()
    assert "openclaw" not in text.lower()
    assert "--https=10000" not in text


def test_remote_access_ne_touche_que_tailscale():
    text = (ROOT / "scripts" / "remote_access.sh").read_text()
    for word in ("launchctl", "livekit.yaml", "LaunchAgents", ".env", "8443"):
        assert word not in text, word
    assert "serve --bg --https=8430" in text


# ---------------------------------------------------------------- Docker
def test_docker_claude_et_fuseau():
    dockerfile = (ROOT / "docker" / "Dockerfile").read_text()
    assert "npm install -g @anthropic-ai/claude-code" in dockerfile
    assert dockerfile.index("@anthropic-ai/claude-code") < dockerfile.index("\nENV HOME=/data")  # hors du volume
    compose = (ROOT / "docker-compose.yml").read_text()
    assert re.search(r"^\s+TZ: \$\{TZ:-", compose, re.M)
    assert "/etc/localtime" in (ROOT / "docker" / "entrypoint.sh").read_text()


def test_consignes_manuelles_dans_le_bon_ordre():
    src = INSTALL.read_text()
    # Le terminal de l'installation n'a pas encore ~/.local/bin dans son PATH : nouveau terminal d'abord, npm ensuite.
    hint = re.search(r'^\s+CLAUDE_HINT="ouvre un nouveau terminal, puis : (npm install[^"]*)"', src, re.M)
    assert hint and "--prefix ~/.local" in hint.group(1)
    # « ollama serve & » peut être la première ligne : la consigne nomme la commande du backend.
    assert "première commande" not in src
    assert "Relance alors la commande du backend (uvicorn)" in src
