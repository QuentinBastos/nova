"""Adaptateurs par système : macOS, Linux, Windows.

Tout ce qui dépend du système de la machine maison passe par ici : notifications, services d'arrière-plan
(launchd, systemd utilisateur, Planificateur de tâches), bac à sable du shell, relevé mémoire, réveil du
PC à GPU. Une fonction absente se désactive proprement : `capabilities()` dit ce qui marche et pourquoi
le reste ne marche pas, l'interface l'affiche, et aucune route ne lève d'erreur 500 à cause du système.
"""

from __future__ import annotations

import asyncio
import ctypes
import csv
import functools
import io
import logging
import os
import platform
import re
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

log = logging.getLogger("nova.oskit")

if sys.platform == "darwin":
    OS = "macos"
elif sys.platform.startswith("win"):
    OS = "windows"
else:
    OS = "linux"

IS_MAC, IS_WIN, IS_LINUX = OS == "macos", OS == "windows", OS == "linux"


def os_label() -> str:
    if IS_MAC:
        ver = platform.mac_ver()[0]
        return f"macOS {ver}".strip()
    if IS_WIN:
        return f"Windows {platform.release()}".strip()
    name = "Linux"
    try:
        for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
            if line.startswith("PRETTY_NAME="):
                name = line.split("=", 1)[1].strip().strip('"')
                break
    except OSError:
        pass
    return name


async def run(*argv: str, timeout: float = 20, stdin: bytes | None = None,
              env: dict[str, str] | None = None, no_window: bool = False) -> tuple[int, str]:
    """Lance un programme sans shell. (127, …) s'il est absent, (124, …) au-delà du délai.
    `no_window` (Windows) : le programme n'a aucune console, ni la sienne ni celle de Nova."""
    extra: dict[str, Any] = {}
    if no_window and IS_WIN:
        import subprocess

        extra["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv, stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            env=(os.environ | env) if env else None, **extra,
        )
    except (FileNotFoundError, PermissionError, NotImplementedError) as exc:
        return 127, str(exc)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(stdin), timeout)
    except TimeoutError:
        proc.kill()
        return 124, "délai dépassé"
    return proc.returncode or 0, out.decode("utf-8", errors="replace")


# ====================================================================== PATH des outils
def tool_path(current: str | None = None) -> str:
    """PATH augmenté des dossiers d'outils usuels (Homebrew, ~/.local/bin, npm), avec le séparateur du système."""
    home = Path.home()
    extra = [home / ".local" / "bin"]
    if IS_MAC:
        extra += [Path("/opt/homebrew/bin"), Path("/usr/local/bin")]
    elif IS_LINUX:
        extra += [Path("/usr/local/bin"), home / ".npm-global" / "bin"]
    else:
        appdata = os.environ.get("APPDATA")
        if appdata:
            extra.append(Path(appdata) / "npm")
    base = current if current is not None else os.environ.get("PATH", "")
    parts = [str(p) for p in extra if p.is_dir()] + [x for x in base.split(os.pathsep) if x]
    seen: set[str] = set()
    return os.pathsep.join(x for x in parts if not (x in seen or seen.add(x)))


# ====================================================================== notifications
# Identité d'appli des toasts Windows (AUMID) : le Centre de notifications affiche « Nova » et la planète.
WIN_AUMID = "Nova.Studio"


def _win_powershell() -> str | None:
    """Windows PowerShell 5.1 (powershell.exe, qui charge les projections WinRT ; pwsh 7 ne le fait pas)."""
    root = os.environ.get("SystemRoot") or os.environ.get("windir") or r"C:\Windows"
    exe = Path(root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if exe.is_file():
        return str(exe)
    return shutil.which("powershell")


def notifications_available() -> tuple[bool, str]:
    if IS_MAC:
        return bool(shutil.which("osascript")), "Centre de notifications de macOS"
    if IS_WIN:
        ok = bool(_win_powershell())
        return ok, "Notifications de Windows" if ok else "Windows PowerShell (powershell.exe) introuvable"
    if shutil.which("notify-send"):
        return True, "notify-send (libnotify)"
    return False, "notify-send absent : installe libnotify-bin (Debian/Ubuntu) ou libnotify (Fedora, Arch)"


# Icône planète des notifications (Windows, Linux ; macOS passe par Nova.app et son icône).
NOTIFY_ICON = Path(__file__).resolve().parent.parent / "livekit_app" / "public" / "icons" / "nova-192.png"
# Adresse du Studio sur la machine maison, pour qu'un clic sur la notification ouvre la bonne page.
STUDIO_URL = os.environ.get("NOVA_STUDIO_URL", "http://127.0.0.1:8430")


def studio_link(url: str | None) -> str | None:
    """Chemin du Studio (« /?ticket=7 ») en adresse complète ; None si rien à ouvrir."""
    if not url:
        return None
    if url.lower().startswith(("http://", "https://")):
        return url
    # Seul un chemin du Studio est complété ; file:, ms-settings:, javascript: et le reste sont ignorés.
    if url.startswith("/") and not url.startswith("//"):
        return STUDIO_URL.rstrip("/") + url
    return None


# Dans le backend, main.py branche ici la remise à Nova.app (backend/desktop_notify.py). Ailleurs (outils
# MCP), la notification passe par le backend local, qui la remet à Nova.app s'il l'a à l'écoute.
desktop_sink: Callable[[str, str, str | None, str | None], bool] | None = None
_API = os.environ.get("NOVA_API_URL", "http://127.0.0.1:8420")


def _post_to_backend(title: str, text: str, sound: str, url: str | None) -> bool:
    import json
    import urllib.request

    from .devices import local_headers   # jeton des outils locaux (~/.nova/app_token)

    req = urllib.request.Request(
        _API.rstrip("/") + "/api/notify/desktop",
        data=json.dumps({"title": title, "body": text, "url": url, "sound": sound}).encode(),
        headers={"Content-Type": "application/json", "X-Nova": "1", **local_headers()}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:  # noqa: S310 - adresse locale fixe
            return bool(json.loads(resp.read() or b"{}").get("delivered"))
    except Exception:  # noqa: BLE001 - backend arrêté : repli osascript
        return False


async def _notify_mac(title: str, text: str, sound: str, url: str | None) -> bool:
    # 1) Nova.app (icône planète, clic qui ouvre la page) ; 2) osascript (icône de l'Éditeur de script).
    if desktop_sink is not None:
        if desktop_sink(title, text, url, sound):
            return True
    elif await asyncio.to_thread(_post_to_backend, title, text, sound, url):
        return True
    # Textes en arguments (accents intacts, aucune injection).
    script = ("on run argv\n"
              "display notification (item 2 of argv) with title (item 1 of argv) sound name (item 3 of argv)\n"
              "end run")
    # « -- » : un titre ou un texte qui commence par « - » reste un argument, jamais une option d'osascript.
    code, _ = await run("osascript", "-e", script, "--", title, text, sound, timeout=10)
    return code == 0


# Notifications Windows : scripts/windows/notify.ps1, lancé avec -File (un fichier lisible du dépôt, pas de
# commande encodée), textes par l'environnement uniquement.
_WIN_NOTIFY = Path(__file__).resolve().parent.parent / "scripts" / "windows" / "notify.ps1"
_WIN_STOP = Path(__file__).resolve().parent.parent / "scripts" / "windows" / "nova-stop.ps1"


_win_aumid_done = False


def _win_register_aumid() -> bool:
    """Enregistre l'identité « Nova.Studio » des applis non empaquetées (HKCU\\Software\\Classes\\AppUserModelId),
    comme le fait aussi scripts/install.ps1 : nom « Nova » et planète dans l'en-tête du toast et dans
    Paramètres > Notifications. Idempotent, une fois par processus, sans droits administrateur."""
    global _win_aumid_done
    if _win_aumid_done:
        return True
    try:
        import winreg  # uniquement sous Windows

        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, rf"Software\Classes\AppUserModelId\{WIN_AUMID}", 0,
                                winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, "Nova")
            if NOTIFY_ICON.is_file():
                winreg.SetValueEx(key, "IconUri", 0, winreg.REG_SZ, str(NOTIFY_ICON))
    except (ImportError, OSError) as exc:
        log.warning("Identité de notification Windows non enregistrée : %s", exc)
        return False
    _win_aumid_done = True
    return True


async def _notify_windows(title: str, text: str, sound: str | None, url: str | None) -> bool:
    """Toast du Centre de notifications au nom de « Nova », repli sur une bulle. Vrai si quelque chose s'est affiché."""
    exe = _win_powershell()
    if not exe:
        return False
    await asyncio.to_thread(_win_register_aumid)
    icon = NOTIFY_ICON if NOTIFY_ICON.is_file() else None
    # Seules les adresses web s'ouvrent au clic : jamais file:, ms-settings: ni un autre protocole.
    link = url if url and url.lower().startswith(("http://", "https://")) else ""
    env = {
        "NOVA_TITLE": title or "Nova",
        "NOVA_TEXT": text or "",
        "NOVA_URL": link,
        "NOVA_AUMID": WIN_AUMID,
        "NOVA_ICON_URI": icon.as_uri() if icon else "",
        "NOVA_ICON_PATH": str(icon) if icon else "",
        "NOVA_SILENT": "" if sound else "1",
    }
    # Pas de -WindowStyle Hidden : il cacherait la console de Nova lancé à la main. Aucune console à la place.
    base = [exe, "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(_WIN_NOTIFY),
            "-Mode"]
    code, out = await run(*base, "toast", timeout=20, env=env, no_window=True)
    if code == 0:
        return True
    if code == 3:  # l'utilisateur a coupé les notifications de Nova : son choix est respecté, pas de bulle
        return False
    log.info("Toast Windows impossible (code %s), repli sur la bulle : %s", code, out.strip()[-300:])
    code, out = await run(*base, "balloon", timeout=20, env=env, no_window=True)
    if code != 0:
        log.warning("Bulle Windows impossible (code %s) : %s", code, out.strip()[-300:])
    return code == 0


async def _notify_linux(title: str, text: str, sound: str, url: str | None) -> bool:
    args = ["notify-send", "--app-name=Nova"]
    if NOTIFY_ICON.is_file():
        args.append(f"--icon={NOTIFY_ICON}")
    # « -- » : un texte qui commence par « - » (« -10 % chez… ») n'est pas pris pour une option de notify-send.
    code, _ = await run(*args, "--", title, text, timeout=10)
    return code == 0


async def notify(title: str, text: str, sound: str = "Glass", url: str | None = None) -> bool:
    """Notification sur la machine maison. Faux (sans erreur) si le système n'en a pas.

    `url` : page du Studio à ouvrir au clic (chemin « /?ticket=7 » ou adresse complète), si le système le permet.
    """
    ok, _ = notifications_available()
    if not ok:
        return False
    link = studio_link(url)
    if IS_MAC:
        return await _notify_mac(title, text, sound, link)
    if IS_WIN:
        return await _notify_windows(title, text, sound, link)
    return await _notify_linux(title, text, sound, link)


# ====================================================================== services d'arrière-plan
# Nom logique -> libellé du service selon le système. Les installateurs (scripts/install.sh, install.ps1)
# créent les mêmes noms.
SERVICES = ["agent", "ui", "ollama", "livekit", "voice"]
GROUPS: dict[str, list[str]] = {
    "studio": ["agent", "ui"],
    "ollama": ["ollama"],
    "voice": ["livekit", "voice"],
}


def service_id(name: str) -> str:
    if IS_MAC:
        return f"com.nova.{name}"
    if IS_WIN:
        return f"\\Nova\\{name}"
    return f"nova-{name}.service"


def service_manager() -> tuple[str | None, str]:
    """(nom du gestionnaire, explication si absent)."""
    if IS_MAC:
        return ("launchd", "") if Path("/bin/launchctl").exists() else (None, "launchctl introuvable")
    if IS_WIN:
        return ("Planificateur de tâches", "") if shutil.which("schtasks") else (None, "schtasks introuvable")
    if shutil.which("systemctl") and (Path("/run/systemd/system").exists() or os.environ.get("XDG_RUNTIME_DIR")):
        return "systemd (utilisateur)", ""
    return None, "systemd absent (conteneur ?) : les services se gèrent hors de Nova"


def _launch_agents() -> Path:
    return Path.home() / "Library" / "LaunchAgents"


def _systemd_dir() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "systemd" / "user"


async def service_installed(name: str) -> bool:
    if IS_MAC:
        return (_launch_agents() / f"{service_id(name)}.plist").is_file()
    if IS_WIN:
        code, _ = await run("schtasks", "/Query", "/TN", service_id(name), timeout=10)
        return code == 0
    return (_systemd_dir() / service_id(name)).is_file()


async def service_running(name: str) -> bool:
    if IS_MAC:
        code, _ = await run("/bin/launchctl", "print", f"gui/{os.getuid()}/{service_id(name)}", timeout=10)
        return code == 0
    if IS_WIN:
        code, out = await run("schtasks", "/Query", "/TN", service_id(name), "/FO", "CSV", "/NH", timeout=10)
        return code == 0 and ("Running" in out or "En cours" in out)
    code, out = await run("systemctl", "--user", "is-active", service_id(name), timeout=10)
    return out.strip() == "active"


async def service_set(name: str, enabled: bool) -> tuple[bool, str]:
    sid = service_id(name)
    if IS_MAC:
        domain = f"gui/{os.getuid()}"
        plist = _launch_agents() / f"{sid}.plist"
        if not plist.is_file():
            return False, "non installé"
        if enabled:
            await run("/bin/launchctl", "enable", f"{domain}/{sid}")
            if not await service_running(name):
                code, out = await run("/bin/launchctl", "bootstrap", domain, str(plist))
                # Échec du bootstrap et service toujours arrêté : signalé (le Studio ne dit pas « allumée »).
                if code != 0 and not await service_running(name):
                    log.warning("bootstrap %s : %s", sid, out)
                    return False, out.strip()[-200:] or f"launchctl bootstrap a échoué (code {code})"
            return True, ""
        await run("/bin/launchctl", "disable", f"{domain}/{sid}")
        await run("/bin/launchctl", "bootout", f"{domain}/{sid}")
        return True, ""
    if IS_WIN:
        if enabled:
            await run("schtasks", "/Change", "/TN", sid, "/ENABLE")
            code, out = await run("schtasks", "/Run", "/TN", sid)
        else:
            # Comme launchctl disable sur macOS : éteint ET ne repart pas à la prochaine ouverture de session.
            # /End échoue quand rien ne tourne : seul le résultat de /DISABLE compte.
            await run("schtasks", "/End", "/TN", sid)
            # /End n'arrête que le lanceur PowerShell : le programme qu'il a lancé (livekit-server, agent vocal,
            # backend, interface) continuerait seul. nova-stop.ps1 l'arrête, avec ses processus enfants.
            exe = _win_powershell()
            if exe:
                await run(exe, "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                          str(_WIN_STOP), "-Name", name, timeout=30, no_window=True)
            code, out = await run("schtasks", "/Change", "/TN", sid, "/DISABLE")
        return code == 0, out.strip()[-200:]
    # Comme sur macOS et Windows : l'état choisi survit à un redémarrage (enable/disable), et s'applique tout de suite.
    code, out = await run("systemctl", "--user", "enable" if enabled else "disable", "--now", sid, timeout=60)
    return code == 0, out.strip()[-200:]


# ====================================================================== bac à sable du shell
def shell_sandbox() -> tuple[str | None, str]:
    """(outil de bac à sable en lecture seule, explication). Sans bac à sable, seules les commandes de
    lecture de la liste blanche passent sans validation (Linux) ; sous Windows, toutes sont validées."""
    if IS_MAC:
        return ("sandbox-exec", "") if Path("/usr/bin/sandbox-exec").exists() else (None, "sandbox-exec absent")
    if IS_LINUX:
        return _bwrap_status()
    return None, "pas de bac à sable sous Windows : chaque commande est validée"


@functools.lru_cache(maxsize=1)
def _bwrap_status() -> tuple[str | None, str]:
    """bwrap installé ne suffit pas : un conteneur ou un noyau qui refuse les espaces de noms non privilégiés
    le fait échouer à chaque commande. On l'essaie une fois, avec les options de shell_argv ; s'il est refusé,
    on retombe sans bac à sable (et ses validations plus strictes)."""
    if not shutil.which("bwrap"):
        return None, "bubblewrap (bwrap) absent : les commandes de lecture tournent sans bac à sable"
    import subprocess

    try:
        probe = subprocess.run(["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
                                "--die-with-parent", "true"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"bubblewrap installé mais inutilisable ({exc}) : les commandes de lecture tournent sans bac à sable"
    if probe.returncode != 0:
        why = ((probe.stderr or probe.stdout).strip().splitlines() or ["refusé"])[-1][:160]
        return None, (f"bubblewrap installé mais refusé par le noyau ({why}) : "
                      "les commandes de lecture tournent sans bac à sable")
    return "bubblewrap", ""


_MAC_SANDBOX = (
    "(version 1)(allow default)(deny file-write*)"
    '(allow file-write* (literal "/dev/null") (regex #"^/dev/tty") (regex #"^/dev/fd/")'
    ' (subpath "/private/var/folders") (subpath "/private/tmp"))'
)


def _mac_sandbox_profile() -> str:
    """_MAC_SANDBOX, plus un refus de connexion vers le backend et le Studio de cette machine : une commande de
    lecture ne peut pas appeler l'API locale (changer le mode de permission, valider une action)."""
    from urllib.parse import urlsplit

    from .config import settings

    ports = {settings.server.port}
    try:
        ports.add(urlsplit(settings.server.ui_url).port or 8430)
    except ValueError:
        ports.add(8430)
    # Jetons d'appareil et clés du cloud : jamais lisibles par une commande de lecture du modèle (un jeton lu là
    # lui donnerait les droits d'un appareil appairé, sans validation).
    data = str(settings.data_path).replace("\\", "\\\\").replace('"', '\\"')
    secrets = (f'(deny file-read* (regex #"^{re.escape(data)}/[^/]*(token|\\.env)[^/]*$"))'
               f'(deny file-read* (regex #"^/private{re.escape(data)}/[^/]*(token|\\.env)[^/]*$"))')
    return _MAC_SANDBOX + secrets + "".join(
        f'(deny network-outbound (remote tcp "localhost:{int(p)}"))' for p in sorted(ports))


def shell_argv(command: str, read_only: bool) -> list[str]:
    """Commande à lancer : le shell du système, enfermé en lecture seule quand c'est possible."""
    if IS_WIN:
        return ["powershell", "-NoProfile", "-NonInteractive", "-Command", command]
    sh = "/bin/zsh" if Path("/bin/zsh").exists() else ("/bin/bash" if Path("/bin/bash").exists() else "/bin/sh")
    argv = [sh, "-c", command]
    if not read_only:
        return argv
    if sh == "/bin/zsh":
        # Lecture : sans fichiers de démarrage ni qualificatifs de glob nus, « ls *(e:'commande':) » n'exécute rien.
        argv = [sh, "-f", "-o", "nobareglobqual", "-c", command]
    tool, _ = shell_sandbox()
    if tool == "sandbox-exec":
        return ["/usr/bin/sandbox-exec", "-p", _mac_sandbox_profile(), *argv]
    if tool == "bubblewrap":
        # Tout le système en lecture seule, /tmp jetable, réseau gardé (ollama list, tailscale status).
        # Jetons d'appareil et clés du cloud masqués (remplacés par un fichier vide), comme sous macOS.
        from .config import settings

        hidden: list[str] = []
        # Dossier de données sous /tmp (tests, installation jetable) : remis en lecture seule par-dessus le /tmp
        # jetable, sinon la commande ne le verrait pas et ses jetons y seraient « masqués » par simple absence.
        data = settings.data_path.resolve()
        if data.is_dir() and (data == Path("/tmp") or Path("/tmp") in data.parents):
            hidden += ["--ro-bind", str(data), str(data)]
        try:
            for f in settings.data_path.iterdir():
                if f.is_file() and ("token" in f.name or f.name.endswith(".env")):
                    hidden += ["--ro-bind", "/dev/null", str(f)]
        except OSError:
            pass
        return ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
                *hidden, "--die-with-parent", *argv]
    return argv


# ====================================================================== mémoire
def windows_used_ram_gb() -> float | None:
    """RAM utilisée sous Windows (totale moins disponible, GlobalMemoryStatusEx) ; None ailleurs ou en échec."""
    if not IS_WIN:
        return None
    try:
        class _MemStatus(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        st = _MemStatus()
        st.dwLength = ctypes.sizeof(_MemStatus)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):  # type: ignore[attr-defined]
            return round((st.ullTotalPhys - st.ullAvailPhys) / 1073741824, 1)
    except (OSError, ValueError, AttributeError):
        pass
    return None


async def windows_command_lines() -> dict[int, str]:
    """{pid: ligne de commande} des processus Windows (CIM, par PowerShell) ; vide en cas d'échec. tasklist ne
    donne que le nom de l'image (node.exe, python.exe) : la ligne de commande dit si c'est Nova."""
    if not IS_WIN:
        return {}
    code, out = await run("powershell", "-NoProfile", "-NonInteractive", "-Command",
                          "Get-CimInstance Win32_Process | ForEach-Object { \"$($_.ProcessId)`t$($_.CommandLine)\" }",
                          timeout=20, no_window=True)
    if code != 0:
        return {}
    found: dict[int, str] = {}
    for line in out.splitlines():
        pid, sep, cmd = line.partition("\t")
        if sep and pid.strip().isdigit():
            found[int(pid.strip())] = cmd.strip()
    return found


def total_ram_gb() -> float | None:
    try:
        if IS_MAC or IS_LINUX:
            if IS_LINUX:
                for line in Path("/proc/meminfo").read_text().splitlines():
                    if line.startswith("MemTotal:"):
                        return round(int(line.split()[1]) / 1048576, 1)
            return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1073741824, 1)
        if IS_WIN:
            class _MemStatus(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            st = _MemStatus()
            st.dwLength = ctypes.sizeof(_MemStatus)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):  # type: ignore[attr-defined]
                return round(st.ullTotalPhys / 1073741824, 1)
    except (OSError, ValueError, AttributeError):
        pass
    return None


async def linux_processes() -> tuple[dict[int, float], dict[int, tuple[str, str]], float | None, float | None]:
    """(Mo par pid, (uid, exécutable) par pid, Go utilisés, Go de swap) sous Linux. L'uid plutôt que le nom :
    `ps` tronque les noms de plus de 8 caractères (« utilisate+ »)."""
    mem: dict[int, float] = {}
    info: dict[int, tuple[str, str]] = {}
    _, ps = await run("ps", "-eo", "pid=,uid=,rss=,args=")
    for line in ps.splitlines():
        parts = line.split(None, 3)
        if len(parts) < 4 or not parts[0].isdigit():
            continue
        pid = int(parts[0])
        mem[pid] = int(parts[2]) / 1024 if parts[2].isdigit() else 0.0
        info[pid] = (parts[1], parts[3].split()[0] if parts[3] else "")
    used = swap = None
    try:
        values = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, _, rest = line.partition(":")
            values[key] = int(rest.split()[0]) if rest.split() else 0
        used = round((values["MemTotal"] - values.get("MemAvailable", 0)) / 1048576, 1)
        swap = round((values.get("SwapTotal", 0) - values.get("SwapFree", 0)) / 1048576, 1)
    except (OSError, KeyError, ValueError):
        pass
    return mem, info, used, swap


async def windows_processes() -> tuple[dict[int, float], dict[int, tuple[str, str]]]:
    """(Mo par pid, (utilisateur, image) par pid) sous Windows, par tasklist."""
    mem: dict[int, float] = {}
    info: dict[int, tuple[str, str]] = {}
    code, out = await run("tasklist", "/FO", "CSV", "/NH", "/V")
    if code != 0:
        return mem, info
    for row in csv.reader(io.StringIO(out)):
        if len(row) < 7 or not row[1].isdigit():
            continue
        pid = int(row[1])
        kb = re.sub(r"[^\d]", "", row[4])
        mem[pid] = int(kb) / 1024 if kb else 0.0
        info[pid] = (row[6].split("\\")[-1], row[0])
    return mem, info


def memory_available() -> tuple[bool, str]:
    if IS_MAC:
        ok, how = Path("/usr/bin/top").exists(), "top et ps de macOS"
    elif IS_LINUX:
        ok, how = bool(shutil.which("ps")) and Path("/proc/meminfo").exists(), "ps et /proc/meminfo"
    else:
        ok, how = bool(shutil.which("tasklist")), "tasklist de Windows"
    return ok, how if ok else f"{how} introuvable : relevé par application indisponible"


# ====================================================================== réveil et veille du PC à GPU
def wake_tools() -> dict[str, Any]:
    """Le paquet magique part d'un socket UDP (tous systèmes) ; le relais demande ssh."""
    return {"local": True, "ssh": bool(shutil.which("ssh"))}


# ====================================================================== adresses de l'interface
def _tailscale_bin() -> str | None:
    found = shutil.which("tailscale")
    if found:
        return found
    mac_app = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
    return mac_app if IS_MAC and Path(mac_app).exists() else None


async def remote_urls(ui_url: str) -> list[str]:
    """Adresses où les autres appareils ouvrent le Studio : le nom Tailscale de la machine (HTTPS de
    `tailscale serve`, port de l'interface), à défaut rien (l'interface n'écoute que sur la machine)."""
    import json
    from urllib.parse import urlsplit

    ts = _tailscale_bin()
    if not ts:
        return []
    code, out = await run(ts, "status", "--json", timeout=5)
    if code != 0:
        return []
    try:
        dns = str(json.loads(out)["Self"]["DNSName"]).rstrip(".")
    except (ValueError, KeyError, TypeError):
        return []
    port = urlsplit(ui_url).port or 8430
    return [f"https://{dns}:{port}/"] if dns.endswith(".ts.net") else []


# ====================================================================== heure
def timezone_name() -> str | None:
    """Fuseau IANA de la machine maison (« Europe/Paris »), ou None si le système ne le dit pas."""
    # TZ d'abord, sur tous les systèmes : c'est lui qui règle datetime.now() (rappels), par exemple dans Docker
    # où /etc/localtime reste en UTC. « :Europe/Paris » est la forme POSIX ; une valeur inconnue est ignorée.
    env = (os.environ.get("TZ") or "").lstrip(":").strip()
    if IS_WIN:
        return env or None  # pas de base IANA sous Windows sans le paquet tzdata : rien à vérifier
    if env:
        try:
            from zoneinfo import ZoneInfo

            ZoneInfo(env)
            return env
        except Exception:  # noqa: BLE001 - ValueError, ZoneInfoNotFoundError selon la valeur
            pass
    try:
        target = os.readlink("/etc/localtime")
        if "zoneinfo/" in target:
            return target.split("zoneinfo/", 1)[1]
    except OSError:
        pass
    try:
        return Path("/etc/timezone").read_text().strip() or None
    except OSError:
        return None


# ====================================================================== bilan
async def capabilities(desktop: Any = None) -> dict[str, Any]:
    """Ce que cette machine sait faire, avec la raison quand une fonction est désactivée."""
    notif_ok, notif_how = notifications_available()
    manager, manager_why = service_manager()
    services: dict[str, Any] = {}
    if manager:
        for name in SERVICES:
            services[name] = await service_installed(name)
    sandbox, sandbox_why = shell_sandbox()
    mem_ok, mem_how = memory_available()
    tools = wake_tools()
    wol: dict[str, Any] = {"available": True, "detail": "paquet magique UDP, plus relais SSH si configuré"}
    if desktop is not None:
        if not desktop.enabled:
            wol = {"available": False, "detail": "aucun PC à GPU configuré"}
        elif not desktop.wol.mac_address:
            wol = {"available": False, "detail": "adresse MAC du PC absente (desktop.wol.mac_address)"}
        elif desktop.wol.ssh_relay and not tools["ssh"]:
            wol = {"available": True, "detail": "relais SSH configuré mais ssh introuvable : réveil local seulement"}
    sleep = {"available": bool(desktop is not None and desktop.enabled and desktop.token()),
             "detail": "agent d'alimentation du PC (windows_node/power_agent.py)"}
    if desktop is not None and desktop.enabled and not desktop.token():
        sleep["detail"] = "jeton de veille absent (~/.nova/power_token)"
    elif desktop is not None and not desktop.enabled:
        sleep["detail"] = "aucun PC à GPU configuré"
    return {
        "os": OS,
        "os_label": os_label(),
        "notifications": {"available": notif_ok, "detail": notif_how},
        "services": {"available": manager is not None, "manager": manager, "detail": manager_why,
                     "installed": services},
        "shell_sandbox": {"available": sandbox is not None, "tool": sandbox, "detail": sandbox_why},
        "memory": {"available": mem_ok, "detail": mem_how},
        "wake": wol,
        "sleep": sleep,
        "spotlight": {"available": bool(shutil.which("mdfind")), "detail": "recherche de fichiers Spotlight"},
    }
