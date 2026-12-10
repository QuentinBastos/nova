"""Notifications Windows (toast du Centre de notifications, repli sur une bulle). Les tests simulent Windows
partout ; le dernier, marqué Windows, envoie une vraie notification (CI Windows)."""

import asyncio
import base64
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


def script_of(call: dict) -> str:
    argv = call["argv"]
    return base64.b64decode(argv[argv.index("-EncodedCommand") + 1]).decode("utf-16-le")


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
    assert "-NoProfile" in argv and "-NonInteractive" in argv and "-EncodedCommand" in argv
    assert "-Command" not in argv
    # Les textes ne sont nulle part sur la ligne de commande ni dans le script : seulement dans l'environnement.
    script = script_of(call)
    for value in (PIEGE, "accentué", url, "Remove-Item", "pwned"):
        assert value not in script
        assert all(value not in a for a in argv)
    assert script == oskit._WIN_TOAST
    env = call["env"]
    assert env["NOVA_TITLE"] == PIEGE
    assert env["NOVA_TEXT"] == "Texte & <i>accentué</i> é à ç"
    assert env["NOVA_URL"] == url
    assert env["NOVA_AUMID"] == "Nova.Studio"
    assert env["NOVA_ICON_URI"].startswith("file:///") and env["NOVA_ICON_URI"].endswith("nova-192.png")
    assert env["NOVA_ICON_PATH"].endswith("nova-192.png")
    assert env["NOVA_SILENT"] == ""


def test_script_toast(windows):
    s = oskit._WIN_TOAST
    assert "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]" in s
    assert "Windows.Data.Xml.Dom.XmlDocument" in s
    for needed in ("ToastGeneric", "appLogoOverride", "'activationType', 'protocol'", "CreateTextNode",
                   "ms-winsoundevent:Notification.Default", "$env:NOVA_TITLE", "$env:NOVA_TEXT", "$env:NOVA_URL",
                   "$env:NOVA_AUMID"):
        assert needed in s
    # Pas de XML assemblé à la main ni d'évaluation de texte.
    for forbidden in ("LoadXml", "Invoke-Expression", "iex ", "ExpandString", "<toast"):
        assert forbidden not in s
    assert "\u2014" not in s and "\u2014" not in oskit._WIN_BALLOON  # pas de tiret cadratin


def test_repli_bulle_si_toast_echoue(windows, fake_run):
    calls, codes = fake_run
    codes.extend([1, 0])
    assert notify("Titre", "Texte") is True
    assert len(calls) == 2
    assert script_of(calls[0]) == oskit._WIN_TOAST
    balloon = script_of(calls[1])
    assert balloon == oskit._WIN_BALLOON
    assert "NotifyIcon" in balloon and "GetHicon" in balloon and "$env:NOVA_ICON_PATH" in balloon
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
@pytest.mark.parametrize("name", ["_WIN_TOAST", "_WIN_BALLOON"])
def test_scripts_analysables_par_powershell(name):
    check = ("$errors = $null; $tokens = $null; "
             "$null = [System.Management.Automation.Language.Parser]::ParseInput($env:NOVA_SCRIPT, "
             "[ref]$tokens, [ref]$errors); "
             "if ($errors) { $errors | ForEach-Object { $_.Message }; exit 1 }")
    proc = subprocess.run([_powershell_parser(), "-NoProfile", "-NonInteractive", "-Command", check],
                          env=os.environ | {"NOVA_SCRIPT": getattr(oskit, name)},
                          capture_output=True, text=True, timeout=60)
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
