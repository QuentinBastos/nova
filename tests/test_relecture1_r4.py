"""Relecture 1, installateurs : recompilation de Nova.app (empreinte des sources), fenêtre du Studio gardée après
une recompilation, IA locale allumée le temps du téléchargement du modèle, commentaires alignés sur le code."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
UPDATE = ROOT / "scripts" / "update.sh"
INSTALL = ROOT / "scripts" / "install.sh"
INSTALL_MAC = ROOT / "scripts" / "install_mac.sh"
SWIFT = ROOT / "macos_app" / "NovaApp.swift"

unix = pytest.mark.skipif(shutil.which("bash") is None or shutil.which("git") is None or os.name == "nt",
                          reason="scripts macOS et Linux : bash, git et un système de type Unix requis")


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def write_exe(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


def _function(text: str, name: str) -> str:
    m = re.search(rf"^( *){name}\(\) \{{.*?^\1\}}$", text, re.S | re.M)
    assert m, name
    return m.group(0)


def git(repo: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=30,
                       env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture
def depot(tmp_path):
    """Dépôt jetable avec macos_app/, un update.sh copié et un faux install_mac.sh qui note son appel."""
    repo = tmp_path / "repo"
    (repo / "macos_app").mkdir(parents=True)
    (repo / "macos_app" / "NovaApp.swift").write_text("// v1\n", encoding="utf-8")
    (repo / "scripts").mkdir()
    shutil.copy(UPDATE, repo / "scripts" / "update.sh")
    write_exe(repo / "scripts" / "install_mac.sh", f'#!/usr/bin/env bash\necho "$*" >> "{tmp_path}/rebuild"\n')
    git(repo, "init", "-q", "-b", "main")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "v1")
    home = tmp_path / "home"
    (home / "Applications" / "Nova.app" / "Contents" / "Resources").mkdir(parents=True)
    write_exe(home / ".local" / "bin" / "uname", "#!/bin/sh\necho Darwin\n")   # update.sh met ~/.local/bin en tête
    return repo, home


def _source_tree(home: Path) -> Path:
    return home / "Applications" / "Nova.app" / "Contents" / "Resources" / "source-tree"


def _app_rebuild(repo: Path, home: Path) -> subprocess.CompletedProcess:
    script = ('status() { echo "STATUS $1 $2"; }\nMSG="Nova est passée"\nOLD=a; NEW=b\n'
              + _function(read(UPDATE), "app_rebuild") + '\napp_rebuild\necho "MSG=$MSG"\n')
    env = {**os.environ, "HOME": str(home), "PATH": f"{home / '.local' / 'bin'}:{os.environ['PATH']}"}
    env.pop("NOVA_UPDATE_NO_RESTART", None)
    return subprocess.run(["bash", "-c", script], cwd=repo, env=env, capture_output=True, text=True, timeout=30)


# ---------------------------------------------------------------- update.sh : empreinte des sources de Nova.app
@unix
def test_app_a_jour_pas_recompilee(depot, tmp_path):
    repo, home = depot
    _source_tree(home).write_text(git(repo, "rev-parse", "HEAD:macos_app") + "\n", encoding="utf-8")
    r = _app_rebuild(repo, home)
    assert r.returncode == 0, r.stderr
    assert not (tmp_path / "rebuild").exists()
    assert "MSG=Nova est passée\n" in r.stdout


@unix
@pytest.mark.parametrize("empreinte", [None, "0123456789abcdef"])
def test_app_ancienne_ou_sans_empreinte_recompilee(depot, tmp_path, empreinte):
    # Mise à jour faite par un ancien update.sh : macos_app/ n'a pas changé entre OLD et NEW, mais l'app installée
    # date d'avant. Seule l'empreinte le voit.
    repo, home = depot
    if empreinte:
        _source_tree(home).write_text(empreinte + "\n", encoding="utf-8")
    r = _app_rebuild(repo, home)
    assert r.returncode == 0, r.stderr
    assert read(tmp_path / "rebuild").strip() == "--app-only"
    assert "(Nova.app recompilée)" in r.stdout


@unix
def test_deja_a_jour_rattrape_nova_app(depot, tmp_path):
    # « git pull puis update.sh », ou deuxième clic après une mise à jour faite par l'ancien script.
    repo, home = depot
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(repo), str(origin)], check=True, timeout=30)
    git(repo, "remote", "add", "origin", str(origin))
    data = tmp_path / "data"
    env = {**os.environ, "HOME": str(home), "NOVA_DATA_DIR": str(data)}
    env.pop("NOVA_UPDATE_NO_RESTART", None)
    r = subprocess.run(["bash", str(repo / "scripts" / "update.sh")], env=env, capture_output=True, text=True,
                       timeout=60)
    assert r.returncode == 0, read(data / "logs" / "update.log")
    assert read(tmp_path / "rebuild").strip() == "--app-only"
    status = read(data / "update-status.json")
    assert '"state": "ok"' in status and "Déjà à jour (Nova.app recompilée)" in status


# ---------------------------------------------------------------- install_mac.sh : empreinte et marqueur de relance
@unix
@pytest.mark.parametrize("modifie", [False, True])
def test_build_app_ecrit_empreinte_et_marqueur(depot, tmp_path, modifie):
    # modifie : NovaApp.swift changé sans commit (développement). L'app compilée ne correspond pas à HEAD : pas
    # d'empreinte, sinon un retour à HEAD (git checkout -- macos_app) laisserait l'app croire à jour.
    repo, home = depot
    for name in ("Info.plist", "AppIcon.icns", "MenubarTemplate.png"):
        (repo / "macos_app" / name).write_text("x", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "v2")
    if modifie:
        (repo / "macos_app" / "NovaApp.swift").write_text("// en cours\n", encoding="utf-8")
    bindir = tmp_path / "bin"
    write_exe(bindir / "swiftc", '#!/bin/sh\nwhile [ $# -gt 0 ]; do [ "$1" = -o ] && touch "$2"; shift; done\n')
    write_exe(bindir / "codesign", "#!/bin/sh\nexit 0\n")
    write_exe(bindir / "mktemp", f'#!/bin/sh\nmkdir -p "{tmp_path}/build" && echo "{tmp_path}/build"\n')
    write_exe(bindir / "pkill", f'#!/bin/sh\n[ -f "{home}/.nova/app-relaunch" ] && touch "{tmp_path}/marqueur-avant-pkill"\n')
    (home / ".nova").mkdir()
    app = home / "Applications" / "Nova.app"
    # Sans le filtre de stderr de swiftc (substitution de processus, /dev/fd parfois refusé en bac à sable).
    body = _function(read(INSTALL_MAC), "build_app").replace(" 2> >(grep -v DVTFilePath >&2)", "")
    script = (f'set -euo pipefail\nREPO="{repo}"; APP_DIR="{app}"; DATA="{home}/.nova"\n'
              'step() { :; }; ok() { :; }\n' + body + "\nbuild_app\n")
    r = subprocess.run(["bash", "-c", script], env={**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}"},
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    if modifie:
        assert not _source_tree(home).exists()
    else:
        assert read(_source_tree(home)).strip() == git(repo, "rev-parse", "HEAD:macos_app")
    assert (tmp_path / "marqueur-avant-pkill").exists()


def test_install_mac_et_app_meme_marqueur():
    mac = read(INSTALL_MAC)
    assert 'DATA="$HOME/.nova"' in mac and 'touch "$DATA/app-relaunch"' in mac
    body = _function(mac, "build_app")
    # Le marqueur est posé après swiftc (un échec de compilation ne le laisse pas) et avant la fermeture de l'app ;
    # l'empreinte est écrite avant la signature (le sceau des ressources la couvre).
    assert body.index("swiftc") < body.index("app-relaunch") < body.index('pkill -f "^$APP_DIR/Contents/MacOS/Nova"')
    assert "\n  pkill -x Nova" not in body   # jamais par le seul nom (l'éditeur Nova de Panic s'appelle pareil)
    assert body.index("source-tree") < body.index("codesign")
    swift = read(SWIFT)
    assert '".nova/app-relaunch"' in swift
    launch = swift[swift.index("func applicationDidFinishLaunching"):swift.index("private let studioProfile")]
    assert launch.index("if !relaunchedAfterRebuild()") < launch.index('"/usr/bin/pkill"')


# ---------------------------------------------------------------- install.sh : IA locale coupée et --model
def test_ia_locale_allumee_le_temps_du_telechargement():
    src = read(INSTALL)
    assert "OLLAMA_SVC=0; OLLAMA_WAS_OFF=0" in src   # défini aussi sous Linux et avec --no-service (set -u)
    step = src[src.index('step "Modèle local"'):]
    step = step[:step.index("\nfi\n")]
    on = step.index('launchctl bootstrap "gui/$UIDN" "$AGENTS/com.nova.ollama.plist"')
    wait = step.index("for _ in $(seq 1 30)")
    pull = step.index('ollama pull bge-m3')
    off = step.index('launchctl bootout "gui/$UIDN/com.nova.ollama"')
    assert on < wait < pull < off
    assert step.index('launchctl disable "gui/$UIDN/com.nova.ollama"') > pull


# ---------------------------------------------------------------- commentaires alignés sur le code
def test_commentaire_interrupteur_voix_linux():
    src = read(INSTALL)
    assert "(systemctl --user start)" not in src
    assert "systemctl --user enable --now" in src


FAKE_LAUNCHCTL = """#!/usr/bin/env bash
# Faux launchctl (comme tests/test_lot_d.py) : bootstrap refuse un service désactivé, comme le vrai.
st="$FAKE_STATE"; echo "$*" >> "$st/calls"
case "$1" in
  print) [[ -f "$st/loaded.${2##*/}" ]] ;;
  bootout) rm -f "$st/loaded.${2##*/}" ;;
  disable) touch "$st/disabled.${2##*/}" ;;
  enable) rm -f "$st/disabled.${2##*/}" ;;
  bootstrap) l="$(basename "$3" .plist)"; [[ -f "$st/disabled.$l" ]] && exit 5; touch "$st/loaded.$l" ;;
esac
"""


def _ollama_service_block(src: str) -> str:
    """Bloc de install.sh qui écrit com.nova.ollama puis note s'il est coupé par l'interrupteur IA locale."""
    start = src.index('    first=1; [[ -f "$AGENTS/com.nova.ollama.plist" ]]')
    end = src.index('ok "Ollama : com.nova.ollama', start)
    return src[start:src.index("\n", end)]


def test_ia_locale_coupee_detectee_apres_ecriture_du_service():
    # La détection suit plist() (qui laisse un service à la demande éteint, sans le charger) : placée avant, ou
    # supprimée, OLLAMA_WAS_OFF resterait à 0 et le modèle ne pourrait pas se télécharger.
    block = _ollama_service_block(read(INSTALL))
    assert (block.index("plist com.nova.ollama")
            < block.index('launchctl print "gui/$UIDN/com.nova.ollama" >/dev/null 2>&1 || OLLAMA_WAS_OFF=1')
            < block.index('ok "Ollama : com.nova.ollama'))


@unix
@pytest.mark.parametrize("plist_existant, charge, attendu", [
    (False, False, "0"),   # première installation : allumé
    (True, True, "0"),     # réinstallation, IA locale allumée
    (True, False, "1"),    # réinstallation, IA locale coupée par l'interrupteur
])
def test_ia_locale_coupee_detectee(tmp_path, plist_existant, charge, attendu):
    src = read(INSTALL)
    bindir, state, agents = tmp_path / "bin", tmp_path / "state", tmp_path / "LaunchAgents"
    state.mkdir()
    agents.mkdir()
    write_exe(bindir / "launchctl", FAKE_LAUNCHCTL)
    write_exe(bindir / "brew", "#!/bin/sh\nexit 0\n")   # jamais le vrai brew services (il arrêterait Ollama)
    if plist_existant:
        (agents / "com.nova.ollama.plist").write_text("ancien", encoding="utf-8")
    if charge:
        (state / "loaded.com.nova.ollama").touch()
    script = (f'set -euo pipefail\nAGENTS="{agents}"; UIDN=501; SVC_PATH=/usr/bin; LOGS="{tmp_path}"\n'
              'OLLAMA_WAS_OFF=0\nok() { :; }; warn() { :; }\n'
              + _function(src, "plist") + "\n" + _ollama_service_block(src)
              + '\necho "WAS_OFF=$OLLAMA_WAS_OFF"\n')
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "FAKE_STATE": str(state)}
    r = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert f"WAS_OFF={attendu}\n" in r.stdout
    assert (state / "loaded.com.nova.ollama").exists() == (attendu == "0")
