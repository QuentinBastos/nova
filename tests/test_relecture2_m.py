"""Relecture 2, lot Mac : Nova.app ferme seulement sa propre app à la recompilation (pas l'éditeur Nova de Panic),
et reprend la fenêtre du Studio qu'elle garde ouverte après une recompilation."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
INSTALL_MAC = ROOT / "scripts" / "install_mac.sh"
SWIFT = ROOT / "macos_app" / "NovaApp.swift"

unix = pytest.mark.skipif(shutil.which("bash") is None or os.name == "nt",
                          reason="scripts macOS : bash et un système de type Unix requis")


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


def _swift_block(swift: str, start: str) -> str:
    """Corps d'une déclaration Swift (accolades équilibrées) à partir de `start`."""
    i = swift.index(start)
    depth, j = 0, swift.index("{", i)
    while True:
        if swift[j] == "{":
            depth += 1
        elif swift[j] == "}":
            depth -= 1
            if depth == 0:
                return swift[i:j + 1]
        j += 1


# ---------------------------------------------------------------- install_mac.sh : seule l'app de Nova est fermée
def test_build_app_ne_vise_plus_le_nom_nova():
    body = _function(read(INSTALL_MAC), "build_app")
    commands = [line.strip() for line in body.splitlines() if not line.strip().startswith("#")]
    kills = [line for line in commands if "pkill" in line]
    assert kills == ['pkill -f "^$APP_DIR/Contents/MacOS/Nova" 2>/dev/null || true']
    # Toujours après la pose du marqueur de relance (la nouvelle app garde la fenêtre du Studio).
    assert body.index('touch "$DATA/app-relaunch"') < body.index('pkill -f "^$APP_DIR')


@unix
def test_build_app_passe_le_chemin_de_l_app_a_pkill(tmp_path):
    repo, home = tmp_path / "repo", tmp_path / "home"
    for name in ("NovaApp.swift", "Info.plist", "AppIcon.icns", "MenubarTemplate.png"):
        (repo / "macos_app").mkdir(parents=True, exist_ok=True)
        (repo / "macos_app" / name).write_text("x", encoding="utf-8")
    (home / ".nova").mkdir(parents=True)
    bindir = tmp_path / "bin"
    write_exe(bindir / "swiftc", '#!/bin/sh\nwhile [ $# -gt 0 ]; do [ "$1" = -o ] && touch "$2"; shift; done\n')
    write_exe(bindir / "codesign", "#!/bin/sh\nexit 0\n")
    write_exe(bindir / "git", "#!/bin/sh\nexit 1\n")
    write_exe(bindir / "mktemp", f'#!/bin/sh\nmkdir -p "{tmp_path}/build" && echo "{tmp_path}/build"\n')
    write_exe(bindir / "pkill", f'#!/bin/sh\nprintf "%s\\n" "$@" > "{tmp_path}/pkill-args"\n')
    app = home / "Applications" / "Nova.app"
    body = _function(read(INSTALL_MAC), "build_app").replace(" 2> >(grep -v DVTFilePath >&2)", "")
    script = (f'set -euo pipefail\nREPO="{repo}"; APP_DIR="{app}"; DATA="{home}/.nova"\n'
              'step() { :; }; ok() { :; }\n' + body + "\nbuild_app\n")
    r = subprocess.run(["bash", "-c", script], env={**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}"},
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert read(tmp_path / "pkill-args").splitlines() == ["-f", f"^{app}/Contents/MacOS/Nova"]


@unix
def test_pkill_epargne_une_autre_app_nommee_nova(tmp_path):
    sleep = shutil.which("sleep")
    pkill = shutil.which("pkill")
    if not sleep or not pkill:
        pytest.skip("sleep et pkill requis")
    probe = subprocess.run([pkill, "-f", "^/aucun-processus-de-test-nova$"], capture_output=True, text=True)
    if probe.returncode >= 2:
        pytest.skip(f"liste des processus inaccessible ici ({probe.stderr.strip()})")
    home = tmp_path / "home"
    ours = home / "Applications" / "Nova.app" / "Contents" / "MacOS" / "Nova"
    other = tmp_path / "Applications" / "Nova.app" / "Contents" / "MacOS" / "Nova"   # l'éditeur de Panic
    for exe in (ours, other):
        exe.parent.mkdir(parents=True)
        exe.symlink_to(sleep)
    # sleep d'un exécutable « multi-appel » (uutils, busybox) choisit son outil d'après son nom : appelé « Nova »,
    # il s'arrête tout de suite. Le faux processus n'est alors pas possible ici.
    if subprocess.run([str(other), "0"], capture_output=True, timeout=10).returncode != 0:
        pytest.skip("sleep ne se lance pas sous un autre nom ici (exécutable multi-appel)")
    procs = [subprocess.Popen([str(exe), "30"]) for exe in (ours, other)]
    try:
        line = next(line.strip() for line in _function(read(INSTALL_MAC), "build_app").splitlines()
                    if line.strip().startswith("pkill"))
        r = subprocess.run(["bash", "-c", line], env={**os.environ, "APP_DIR": str(home / "Applications" / "Nova.app")},
                           capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, r.stderr
        procs[0].wait(timeout=10)
        assert procs[1].poll() is None
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
                p.wait()


# ---------------------------------------------------------------- NovaApp.swift : fenêtre du Studio reprise
def test_fenetre_du_studio_reprise_apres_recompilation():
    swift = read(SWIFT)
    launch = _swift_block(swift, "func applicationDidFinishLaunching")
    # Démarrage de session : les fenêtres orphelines sont fermées ; après une recompilation, la fenêtre est reprise.
    assert re.search(r"if !relaunchedAfterRebuild\(\) \{.*\"/usr/bin/pkill\".*\} else \{\s*(//[^\n]*\n\s*)*"
                     r"adoptedStudioPid = profileChromePID\(\)", launch, re.S)
    pid = _swift_block(swift, "private func profileChromePID()")
    assert '"/usr/bin/pgrep"' in pid and '["-o", "-f", "user-data-dir=\\(studioProfile)"]' in pid
    # ⌥Espace et le clic sur l'icône passent par studioApp : la fenêtre reprise est masquée ou montrée.
    assert "return adoptedStudio" in _swift_block(swift, "private var studioApp")
    adopted = _swift_block(swift, "private var adoptedStudio:")
    assert '"com.google.Chrome"' in adopted and "!app.isTerminated" in adopted
    # L'interrupteur du Studio, « Tout couper » et Quitter ferment aussi la fenêtre reprise.
    assert "closeAdoptedStudio()" in _swift_block(swift, "@objc private func menuToggleStudio()")
    assert "closeAdoptedStudio()" in _swift_block(swift, "@objc private func menuAllOff()")
    assert "closeAdoptedStudio()" in _swift_block(swift, "func applicationWillTerminate")
    assert "kill(app.processIdentifier, SIGTERM)" in _swift_block(swift, "private func closeAdoptedStudio()")
