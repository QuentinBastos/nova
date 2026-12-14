"""Applications qui tiennent la RAM de la machine maison, et leur fermeture propre.

macOS : la mémoire est celle du Moniteur d'activité (empreinte physique, via `top`), regroupée par application :
tous les « Helper » de Chrome comptent pour Chrome, la machine virtuelle de Docker pour Docker.
Fermer = la sortie propre de chaque application (SIGTERM : l'app enregistre et quitte), et pour les
cas particuliers leur propre commande (`docker desktop stop`, `adb emu kill`, `xcrun simctl shutdown`).
Linux : mémoire résidente de `ps`, regroupée par exécutable. Windows : `tasklist`, fermeture par `taskkill`
(sans /F : l'application reçoit la demande de fermeture et peut enregistrer ; /F seulement pour un processus
sans fenêtre qui a refusé cette demande et tourne encore). L'Explorateur, le gestionnaire de fenêtres et les
processus de Nova (reconnus à leur ligne de commande) ne sont jamais fermés.
"""

from __future__ import annotations

import asyncio
import os
import re
import signal
from dataclasses import dataclass, field
from typing import Any

from . import oskit

HOME = os.path.expanduser("~")
_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + os.sep   # processus de Nova elle-même

# Ce que Nova ne ferme jamais : la session Claude en cours (Studio, délégations) et Nova lui-même.
PROTECTED = {
    "Claude": "Claude fait tourner cette session et les délégations de Nova : ferme-le toi-même si besoin.",
    "Claude Code": "Ce sont les sessions Claude Code en cours (dont celles de Nova) : ferme-les depuis leur terminal.",
    "Nova": "C'est Nova elle-même : utilise ses interrupteurs.",
    "Ollama": "C'est l'IA Mac : utilise son interrupteur dans le Studio.",
    "Finder": "Finder fait partie de macOS.",
}
# Processus hors application qu'on peut fermer sans risque (navigateurs de test laissés ouverts).
CLOSABLE_PROCESSES = {"Navigateur automatisé (Playwright)"}
SYSTEM_PREFIXES = ("/System/", "/usr/", "/sbin/", "/bin/", "/Library/Apple/")
# Linux : processus de la session graphique et du compte, jamais fermés (les fermer couperait la session).
LINUX_SESSION = {"systemd", "(sd-pam)", "gnome-shell", "gnome-session-binary", "gnome-keyring-daemon", "Xwayland",
                 "Xorg", "X", "mutter", "kwin_wayland", "kwin_x11", "plasmashell", "ksmserver", "kded5", "kded6",
                 "xfce4-session", "xfwm4", "xfce4-panel", "cinnamon", "mate-session", "lxsession", "sway", "Hyprland",
                 "weston", "dbus-daemon", "dbus-broker", "dbus-broker-launch", "pipewire", "pipewire-pulse",
                 "wireplumber", "pulseaudio", "sshd", "sshd-session", "tmux", "screen", "login", "bash", "zsh", "sh", "dash", "fish"}
LINUX_SESSION_PREFIXES = ("gsd-", "xdg-", "at-spi", "gvfs", "ibus", "evolution-", "tracker-", "gnome-session")
# Windows : processus du bureau et de la session (sans .exe, en minuscules), jamais fermés.
WINDOWS_SESSION = {"explorer", "dwm", "csrss", "winlogon", "wininit", "lsass", "services", "smss", "svchost",
                   "sihost", "fontdrvhost", "ctfmon", "taskhostw", "runtimebroker", "shellexperiencehost",
                   "startmenuexperiencehost", "searchhost", "searchapp", "textinputhost", "applicationframehost",
                   "systemsettings", "securityhealthsystray", "conhost", "openconsole", "windowsterminal"}


@dataclass
class AppUsage:
    name: str
    mb: float = 0.0
    pids: list[int] = field(default_factory=list)
    main_pid: int | None = None
    kind: str = "app"            # app | docker | emulator | simulator | process
    protected: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "gb": round(self.mb / 1024, 2), "kind": self.kind,
                "processes": len(self.pids), "protected": self.protected}


def _mem_to_mb(value: str) -> float:
    m = re.match(r"([\d.]+)([BKMGT])?", value.strip().rstrip("+-"))
    if not m:
        return 0.0
    n = float(m.group(1))
    return n * {"B": 1 / 1048576, "K": 1 / 1024, "M": 1, "G": 1024, "T": 1048576}.get(m.group(2) or "B", 1)


async def _run(*argv: str, timeout: float = 20) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(*argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        return 124, "délai dépassé"
    return proc.returncode or 0, out.decode("utf-8", errors="replace")


def _classify(path: str) -> tuple[str, str, bool]:
    """(nom affiché, type, processus principal de l'app ?) à partir du chemin de l'exécutable."""
    if "com.apple.Virtualization.VirtualMachine" in path:
        return "Docker", "docker", False
    if "/Android/sdk/emulator/" in path or os.path.basename(path).startswith("qemu-system"):
        return "Émulateur Android", "emulator", False
    if "CoreSimulator" in path or "/Simulator.app/" in path:
        return "Simulateur iOS", "simulator", "/Simulator.app/Contents/MacOS/" in path
    if "chrome-headless-shell" in path or "/ms-playwright/" in path:
        return "Navigateur automatisé (Playwright)", "process", False
    if "/.local/share/claude/" in path or path.endswith("/claude") or os.path.basename(path) == "claude":
        return "Claude Code", "process", False
    if "ollama" in path:
        return "Ollama", "process", False
    if path.startswith(_REPO):
        return "Nova", "process", False
    m = re.search(r"/([^/]+)\.app/", path)
    if m:
        name = m.group(1)
        if name == "Docker":
            return "Docker", "docker", False
        main = bool(re.search(r"/[^/]+\.app/Contents/MacOS/[^/]+$", path)) and path.count(".app/") == 1
        return name, "app", main
    return os.path.basename(path), "process", True


def _linux_nova(pid: int) -> bool:
    """Processus de Nova sous Linux : services lancés depuis le dépôt (interface Next, LiveKit, voix), reconnus
    par leur dossier de travail ou un argument dans le dépôt (l'exécutable seul est node, python...)."""
    try:
        if (os.readlink(f"/proc/{pid}/cwd") + os.sep).startswith(_REPO):
            return True
    except OSError:
        pass
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            args = f.read().split(b"\0")
    except OSError:
        return False
    repo = _REPO.encode()
    return any(a.startswith(repo) for a in args)


def _windows_nova(pid: int, cmdlines: dict[int, str]) -> bool:
    """Processus de Nova sous Windows : ce processus-ci, son parent, ou une ligne de commande qui passe par le
    dépôt (backend, interface Next, voix, LiveKit)."""
    if pid in {os.getpid(), os.getppid()}:
        return True
    return _REPO.rstrip("\\/").lower() in cmdlines.get(pid, "").lower()


async def _usage_other(min_mb: float) -> dict[str, Any]:
    """Linux et Windows : mémoire résidente par processus, regroupée par exécutable."""
    used = swap = None
    cmdlines: dict[int, str] = {}
    if oskit.IS_LINUX:
        mem, info, used, swap = await oskit.linux_processes()
        me = str(os.getuid())
    else:
        mem, info = await oskit.windows_processes()
        me = os.environ.get("USERNAME", "")
        used = oskit.windows_used_ram_gb()
        cmdlines = await oskit.windows_command_lines()
    apps: dict[str, AppUsage] = {}
    for pid, mb in mem.items():
        user, path = info.get(pid, ("", ""))
        if me and user and user.lower() != me.lower():
            continue
        name, kind, _ = _classify(path)
        if oskit.IS_WIN:
            name = name.removesuffix(".exe")
        protected = PROTECTED.get(name)
        if oskit.IS_LINUX and protected is None:
            short = name.lstrip("-").rstrip(":")   # « -bash » : shell de connexion ; « sshd: moi@pts/0 »
            if _linux_nova(pid):
                name, kind, protected = "Nova", "process", PROTECTED["Nova"]
            elif short in LINUX_SESSION or short.startswith(LINUX_SESSION_PREFIXES):
                protected = f"« {short} » fait partie de ta session Linux : le fermer pourrait la couper."
        elif oskit.IS_WIN and protected is None:
            if _windows_nova(pid, cmdlines):
                name, kind, protected = "Nova", "process", PROTECTED["Nova"]
            elif name.lower() in WINDOWS_SESSION:
                protected = f"« {name} » fait partie de Windows (bureau, fenêtres) : le fermer couperait ta session."
        app = apps.setdefault(name, AppUsage(name, kind="app" if kind == "process" else kind, protected=protected))
        app.mb += mb
        app.pids.append(pid)
        if app.main_pid is None:
            app.main_pid = pid
    ranked = sorted((a for a in apps.values() if a.mb >= min_mb), key=lambda a: a.mb, reverse=True)
    return {"total_gb": oskit.total_ram_gb(), "used_gb": used, "swap_gb": swap,
            "apps": [a.as_dict() for a in ranked], "_raw": {a.name: a for a in ranked}}


async def usage(min_mb: float = 150) -> dict[str, Any]:
    if not oskit.IS_MAC:
        return await _usage_other(min_mb)
    _, top = await _run("/usr/bin/top", "-l", "1", "-stats", "pid,mem")
    mem: dict[int, float] = {}
    total_used = None
    for line in top.splitlines():
        if line.startswith("PhysMem:"):
            m = re.search(r"([\d.]+[MG]) used", line)
            total_used = _mem_to_mb(m.group(1)) / 1024 if m else None
        parts = line.split()
        if len(parts) == 2 and parts[0].isdigit():
            mem[int(parts[0])] = _mem_to_mb(parts[1])
    _, ps = await _run("/bin/ps", "-axo", "pid=,user=,comm=")
    me = os.environ.get("USER", "")
    apps: dict[str, AppUsage] = {}
    for line in ps.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) < 3 or not parts[0].isdigit():
            continue
        pid, user, path = int(parts[0]), parts[1], parts[2]
        if user != me or pid not in mem:
            continue
        name, kind, is_main = _classify(path)
        if kind == "process" and (path.startswith(SYSTEM_PREFIXES) or "/System/" in path) and name not in PROTECTED:
            continue
        protected = PROTECTED.get(name)
        if protected is None and kind == "process" and name not in CLOSABLE_PROCESSES:
            protected = (f"« {name} » est un processus en arrière-plan (souvent Nova, ses serveurs MCP ou un "
                         "outil de dev) : je ne le ferme pas à l'aveugle.")
        app = apps.setdefault(name, AppUsage(name, kind=kind, protected=protected))
        app.mb += mem[pid]
        app.pids.append(pid)
        if is_main and app.main_pid is None:
            app.main_pid = pid
    ranked = sorted((a for a in apps.values() if a.mb >= min_mb), key=lambda a: a.mb, reverse=True)
    _, swap = await _run("/usr/sbin/sysctl", "-n", "vm.swapusage")
    sw = re.search(r"used = ([\d.]+)M", swap)
    return {
        "total_gb": round(int((await _run("/usr/sbin/sysctl", "-n", "hw.memsize"))[1].strip() or 0) / 1073741824, 1),
        "used_gb": round(total_used, 1) if total_used else None,
        "swap_gb": round(float(sw.group(1)) / 1024, 1) if sw else None,
        "apps": [a.as_dict() for a in ranked],
        "_raw": {a.name: a for a in ranked},
    }


async def quit_app(name: str) -> dict[str, Any]:
    data = await usage(min_mb=0)
    apps: dict[str, AppUsage] = data["_raw"]
    app = apps.get(name) or next((a for n, a in apps.items() if n.lower() == name.strip().lower()), None)
    if app is None:
        return {"ok": False, "error": f"Aucune application « {name} » ouverte."}
    if app.protected:
        return {"ok": False, "error": app.protected}
    freed = round(app.mb / 1024, 1)

    if app.kind == "docker":
        code, out = await _run("docker", "desktop", "stop", timeout=90)
        if code != 0:
            return {"ok": False, "error": f"docker desktop stop a échoué : {out[-300:]}"}
        return {"ok": True, "closed": "Docker", "detail": "Machine virtuelle arrêtée", "freed_gb": freed}

    if app.kind == "emulator":
        adb = os.path.join(HOME, "Library/Android/sdk/platform-tools/adb")
        _, devices = await _run(adb, "devices")
        serials = re.findall(r"^(emulator-\d+)\s", devices, re.M)
        for serial in serials:
            await _run(adb, "-s", serial, "emu", "kill")
        if not serials:
            for pid in app.pids:
                _signal(pid, signal.SIGTERM)
        return {"ok": True, "closed": "Émulateur Android", "freed_gb": freed}

    if app.kind == "simulator":
        await _run("/usr/bin/xcrun", "simctl", "shutdown", "all", timeout=60)
        if app.main_pid:
            _signal(app.main_pid, signal.SIGTERM)
        return {"ok": True, "closed": "Simulateur iOS", "detail": "Appareils arrêtés", "freed_gb": freed}

    if app.kind == "process":  # navigateur automatisé : tous ses processus
        for pid in app.pids:
            _signal(pid, signal.SIGTERM)
        return {"ok": True, "closed": app.name, "freed_gb": freed}

    if oskit.IS_WIN:
        return await _quit_windows(app, freed)

    # Application ordinaire : SIGTERM au processus principal, comme « Quitter » (l'app enregistre son état).
    target = [app.main_pid] if app.main_pid else app.pids
    for pid in target:
        _signal(pid, signal.SIGTERM)
    for _ in range(20):
        await asyncio.sleep(0.25)
        if not any(_alive(p) for p in target):
            break
    still = [p for p in target if _alive(p)]
    if still:
        return {"ok": False, "error": f"{app.name} ne s'est pas fermé (fenêtre d'enregistrement ouverte ?).",
                "freed_gb": 0}
    return {"ok": True, "closed": app.name, "freed_gb": freed}


async def _quit_windows(app: AppUsage, freed: float) -> dict[str, Any]:
    """Demande de fermeture (comme la croix de la fenêtre) : l'application peut enregistrer. Un processus sans
    fenêtre refuse cette demande (taskkill rend une erreur) : s'il tourne encore, /F. Une application qui a
    accepté mais reste ouverte (fenêtre d'enregistrement) n'est jamais forcée."""
    refused: dict[int, str] = {}
    for pid in app.pids:
        code, out = await oskit.run("taskkill", "/PID", str(pid), timeout=15, no_window=True)
        if code != 0:
            refused[pid] = out.strip()
    await asyncio.sleep(2)
    alive = set((await oskit.windows_processes())[0])
    forced_fail: list[str] = []
    for pid in refused:
        if pid in alive:
            code, out = await oskit.run("taskkill", "/F", "/PID", str(pid), timeout=15, no_window=True)
            if code != 0:
                forced_fail.append(out.strip())
    if refused:
        await asyncio.sleep(1)
        alive = set((await oskit.windows_processes())[0])
    still = [p for p in app.pids if p in alive]
    if not still:
        return {"ok": True, "closed": app.name, "freed_gb": freed}
    if forced_fail:
        return {"ok": False, "error": f"taskkill n'a pas pu fermer {app.name} : {forced_fail[0][-300:]}", "freed_gb": 0}
    return {"ok": False, "error": f"{app.name} ne s'est pas fermé (fenêtre d'enregistrement ouverte ?).",
            "freed_gb": 0}


def _signal(pid: int, sig: int) -> None:
    try:
        os.kill(pid, sig)
    except ProcessLookupError:
        pass


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
