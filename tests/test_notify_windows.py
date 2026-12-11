"""Notifications Windows (toast du Centre de notifications, repli sur une bulle). Les tests simulent Windows
partout ; le dernier, marqué Windows, envoie une vraie notification (CI Windows)."""

import asyncio
import os
import shutil
import subprocess
import sys

import pytest

from backend import oskit

POWERSHELL = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
PIEGE = "Titre <b> & \"guillemets\" 'apostrophes' $(Remove-Item C:\\x) `n $env:USERNAME ; Write-Host pwned"


@pytest.fixture
def windows(monkeypatch):
    """Windows simulé : powershell.exe présent, enregistrement de l'identité remplacé par un compteur."""
    monkeypatch.setattr(oskit, "OS", "windows")
    monkeypatch.setattr(oskit, "IS_WIN", True)
    monkeypatch.setattr(oskit, "IS_MAC", False)
    monkeypatch.setattr(oskit, "IS_LINUX", False)
    monkeypatch.setattr(oskit, "_win_powershell", lambda: POWERSHELL)
    registered: list[bool] = []
    monkeypatch.setattr(oskit, "_win_register_aumid", lambda: registered.append(True) or True)
    return registered


@pytest.fixture
def fake_run(monkeypatch):
    """Remplace oskit.run : enregistre chaque appel et rend les codes demandés, dans l'ordre."""
    calls: list[dict] = []
    codes: list[int] = []

    async def run(*argv, timeout=20, stdin=None, env=None, no_window=False):
        calls.append({"argv": list(argv), "env": dict(env or {}), "no_window": no_window})
        return (codes.pop(0) if codes else 0), ""

    monkeypatch.setattr(oskit, "run", run)
    return calls, codes


NOTIFY_PS1 = oskit._WIN_NOTIFY.read_text(encoding="utf-8-sig")


def mode_of(call: dict) -> str:
    """Mode demandé à scripts/windows/notify.ps1 (lancé avec -File, jamais en commande encodée)."""
    argv = call["argv"]
    assert argv[argv.index("-File") + 1] == str(oskit._WIN_NOTIFY)
    return argv[argv.index("-Mode") + 1]


def notify(*args, **kwargs) -> bool:
    return asyncio.run(oskit.notify(*args, **kwargs))


def test_toast_textes_par_environnement(windows, fake_run):
    calls, _ = fake_run
    url = "http://127.0.0.1:8430/?ticket=12&x=<y>"
    assert notify(PIEGE, "Texte & <i>accentué</i> é à ç", url=url) is True
    assert len(calls) == 1 and windows == [True]
    call = calls[0]
    argv = call["argv"]
    assert argv[0] == POWERSHELL
    assert "-NoProfile" in argv and "-NonInteractive" in argv and "-File" in argv
    assert "-Command" not in argv and "-EncodedCommand" not in argv
    assert mode_of(call) == "toast"
    # Les textes ne sont nulle part sur la ligne de commande ni dans le script : seulement dans l'environnement.
    for value in (PIEGE, "accentué", url, "Remove-Item", "pwned"):
        assert value not in NOTIFY_PS1
        assert all(value not in a for a in argv)
    env = call["env"]
    assert env["NOVA_TITLE"] == PIEGE
    assert env["NOVA_TEXT"] == "Texte & <i>accentué</i> é à ç"
    assert env["NOVA_URL"] == url
    assert env["NOVA_AUMID"] == "Nova.Studio"
    assert env["NOVA_ICON_URI"].startswith("file:///") and env["NOVA_ICON_URI"].endswith("nova-192.png")
    assert env["NOVA_ICON_PATH"].endswith("nova-192.png")
    assert env["NOVA_SILENT"] == ""


def test_script_toast(windows):
    s = NOTIFY_PS1
    assert "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]" in s
    assert "Windows.Data.Xml.Dom.XmlDocument" in s
    for needed in ("ToastGeneric", "appLogoOverride", "'activationType', 'protocol'", "CreateTextNode",
                   "ms-winsoundevent:Notification.Default", "$env:NOVA_TITLE", "$env:NOVA_TEXT", "$env:NOVA_URL",
                   "$env:NOVA_AUMID"):
        assert needed in s
    # Pas de XML assemblé à la main ni d'évaluation de texte.
    for forbidden in ("LoadXml", "Invoke-Expression", "iex ", "ExpandString", "<toast"):
        assert forbidden not in s
    assert "\u2014" not in s  # pas de tiret cadratin


def test_repli_bulle_si_toast_echoue(windows, fake_run):
    calls, codes = fake_run
    codes.extend([1, 0])
    assert notify("Titre", "Texte") is True
    assert len(calls) == 2
    assert mode_of(calls[0]) == "toast" and mode_of(calls[1]) == "balloon"
    assert "NotifyIcon" in NOTIFY_PS1 and "GetHicon" in NOTIFY_PS1 and "$env:NOVA_ICON_PATH" in NOTIFY_PS1
    assert calls[1]["env"]["NOVA_TITLE"] == "Titre"


def test_rien_de_montre(windows, fake_run):
    calls, codes = fake_run
    codes.extend([1, 1])
    assert notify("Titre", "Texte") is False
    assert len(calls) == 2


def test_powershell_absent(windows, fake_run, monkeypatch):
    calls, _ = fake_run
    monkeypatch.setattr(oskit, "_win_powershell", lambda: None)
    assert notify("Titre", "Texte") is False
    assert calls == []
    ok, why = oskit.notifications_available()
    assert not ok and "PowerShell" in why


def test_notifications_coupees_par_l_utilisateur(windows, fake_run):
    calls, codes = fake_run
    codes.append(3)
    assert notify("Titre", "Texte") is False
    assert len(calls) == 1  # pas de bulle pour contourner son choix


@pytest.mark.parametrize("url", ["file:///C:/Windows/System32/calc.exe", "ms-settings:privacy", "javascript:x", ""])
def test_seules_les_adresses_web_s_ouvrent(windows, fake_run, url):
    calls, _ = fake_run
    notify("Titre", "Texte", url=url)
    assert calls[0]["env"]["NOVA_URL"] == ""


def test_sans_son(windows, fake_run):
    calls, _ = fake_run
    notify("Titre", "Texte", sound="")
    assert calls[0]["env"]["NOVA_SILENT"] == "1"


def test_libelle(windows):
    assert oskit.notifications_available() == (True, "Notifications de Windows")


@pytest.mark.skipif(sys.platform.startswith("win"), reason="hors Windows seulement")
def test_enregistrement_identite_hors_windows(monkeypatch):
    monkeypatch.setattr(oskit, "_win_aumid_done", False)
    assert oskit._win_register_aumid() is False  # pas de winreg : aucun plantage


def _powershell_parser() -> str | None:
    return shutil.which("powershell") or shutil.which("pwsh")


@pytest.mark.skipif(_powershell_parser() is None, reason="PowerShell absent")
@pytest.mark.parametrize("path", [oskit._WIN_NOTIFY, oskit._WIN_STOP], ids=lambda p: p.name)
def test_scripts_analysables_par_powershell(path):
    check = ("$errors = $null; $tokens = $null; "
             "$null = [System.Management.Automation.Language.Parser]::ParseFile($env:NOVA_SCRIPT, "
             "[ref]$tokens, [ref]$errors); "
             "if ($errors) { $errors | ForEach-Object { $_.Message }; exit 1 }")
    proc = subprocess.run([_powershell_parser(), "-NoProfile", "-NonInteractive", "-Command", check],
                          env=os.environ | {"NOVA_SCRIPT": str(path)},
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr


@pytest.mark.skipif(not sys.platform.startswith("win"), reason="Windows seulement")
def test_vraie_notification_windows(monkeypatch):
    """Vraie notification. Dans une session sans bureau (CI), rien ne s'affiche forcément : on exige un booléen
    et l'identité enregistrée ; NOVA_TEST_NOTIFY_STRICT=1 exige en plus qu'elle se soit affichée."""
    import winreg

    monkeypatch.setattr(oskit, "_win_aumid_done", False)
    shown = asyncio.run(oskit.notify("Nova : test <&> $(x)", "Notification de test é à ç", url="http://127.0.0.1:8430/"))
    assert isinstance(shown, bool)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\AppUserModelId\Nova.Studio") as key:
        assert winreg.QueryValueEx(key, "DisplayName")[0] == "Nova"
        assert winreg.QueryValueEx(key, "IconUri")[0].endswith("nova-192.png")
    if os.environ.get("NOVA_TEST_NOTIFY_STRICT") == "1":
        assert shown


def test_aucune_console_cachee_ni_ouverte(windows, fake_run):
    """Pas de -WindowStyle Hidden (il cacherait la console de Nova lancé à la main) : PowerShell part sans console."""
    calls, codes = fake_run
    codes[:] = [1, 0]           # toast en échec, puis bulle
    assert notify("T", "x") is True
    assert len(calls) == 2
    for call in calls:
        assert "-WindowStyle" not in call["argv"] and call["no_window"] is True


def test_interrupteur_windows_arrete_aussi_le_programme(monkeypatch):
    """schtasks /End n'arrête que le lanceur : nova-stop.ps1 (lancé avec -File) arrête le programme et ses enfants."""
    monkeypatch.setattr(oskit, "IS_MAC", False)
    monkeypatch.setattr(oskit, "IS_WIN", True)
    monkeypatch.setattr(oskit, "_win_powershell", lambda: POWERSHELL)
    calls = []

    async def run(*argv, **kwargs):
        calls.append(list(argv))
        return 0, ""
    monkeypatch.setattr(oskit, "run", run)
    asyncio.run(oskit.service_set("voice", False))
    assert calls[0][:3] == ["schtasks", "/End", "/TN"]
    stop = calls[1]
    assert stop[0] == POWERSHELL and stop[stop.index("-File") + 1] == str(oskit._WIN_STOP)
    assert stop[-2:] == ["-Name", "voice"] and "-EncodedCommand" not in stop
    assert calls[2][-1] == "/DISABLE"
