"""Scripts Windows (pas de PowerShell ici) : relecture automatique des pièges corrigés.

Chaque test vise un défaut précis : BOM et commande en une ligne, npx.ps1 bloqué par la politique d'exécution,
journaux en UTF-16, services SYSTEM sur des fichiers modifiables, stderr fatal sous Windows PowerShell 5.1.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INSTALL = ROOT / "scripts" / "install.ps1"
SERVICE = ROOT / "scripts" / "windows" / "nova-service.ps1"
SETUP = ROOT / "windows_node" / "setup_windows.ps1"
SCRIPTS = (INSTALL, SERVICE, SETUP)


def _text(path: Path) -> str:
    return path.read_bytes().decode("utf-8").lstrip("﻿")


def _function_body(text: str, name: str) -> str:
    start = text.index(f"function {name}")
    depth = 0
    for i in range(text.index("{", start), len(text)):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if depth == 0:
            return text[start : i + 1]
    raise AssertionError(f"fonction {name} non fermée")


def test_bom_kept_for_windows_powershell_51() -> None:
    # Sans BOM, 5.1 lit le fichier en ANSI avec -File et abîme les accents.
    for path in SCRIPTS:
        assert path.read_bytes().startswith(b"\xef\xbb\xbf"), path


def test_one_liner_runs_a_file() -> None:
    # La commande en une ligne enregistre le script puis le lance avec -File : pas de [scriptblock]::Create sur du
    # texte téléchargé (motif que Windows Defender prend pour un logiciel malveillant), et le BOM est lu normalement.
    for doc in (_text(INSTALL), (ROOT / "README.md").read_text(encoding="utf-8")):
        assert "[scriptblock]::Create" not in doc
        assert '-OutFile "$env:TEMP\\nova-install.ps1"; powershell -ExecutionPolicy Bypass -File "$env:TEMP\\nova-install.ps1"' in doc


def test_npx_called_through_cmd_shim() -> None:
    text = _text(INSTALL)
    assert not re.search(r"^\s*npx\s", text, re.M), "npx nu : PowerShell prendrait npx.ps1 (Restricted)"
    assert "npx.cmd" in text


def test_die_does_not_close_one_liner_console() -> None:
    body = _function_body(_text(INSTALL), "Die")
    assert "throw" in body
    assert re.search(r"if \(\$PSCommandPath\) \{ exit 1 \}", body)


def test_running_version_stopped_before_uv_sync() -> None:
    text = _text(INSTALL)
    body = _function_body(text, "Stop-NovaApp")
    assert "8420" in body and "8430" in body and "Stop-ScheduledTask" in body
    call = text.index("Stop-NovaApp $Repo")
    assert call < text.index("uv sync --frozen")


def test_no_service_prints_manual_commands() -> None:
    text = _text(INSTALL)
    assert "Lancement à la main" in text
    # Récapitulatif de la voix : sans tâche planifiée, pas d'interrupteur à promettre.
    recap = text[text.index("if ($Voice) {\n    Write-Host '  Voix : la dictée") :]
    assert recap.index("if ($NoService)") < recap.index("interrupteur Voix du panneau Machines")


def test_service_logs_written_in_utf8() -> None:
    text = _text(SERVICE)
    # « *>> » de Windows PowerShell 5.1 écrit en UTF-16 : l'état de santé n'y trouvait aucune erreur.
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert "*>>" not in code
    for line in text.splitlines():
        if "Add-Content" in line:
            assert "-Encoding UTF8" in line, line
    assert "Write-ToLog { & (Join-Path $Repo '.venv\\Scripts\\python.exe') -m uvicorn" in text
    assert "Write-ToLog { & node " in text


def test_gpu_node_services_run_admin_only_files() -> None:
    text = _text(SETUP)
    lock = text.index("icacls $d /inheritance:r")
    assert lock < text.index("Set-Content -Path $TokenFile")
    assert lock < text.index("& $Uv venv")
    # Copies et non liens physiques vers le cache de uv (modifiable par l'utilisateur, ACL partagée).
    assert text.index("$env:UV_LINK_MODE = 'copy'") < text.index("& $Uv venv")
    assert text.index("$env:UV_LINK_MODE = 'copy'") < text.index("& $Uv pip install")
    assert "\"-I `\"$agentPy`\"\"" in text
    assert "Install-NssmService 'OllamaService' $OllamaSvcExe" in text
    assert "$Nssm = $NssmSvc" in text
    assert text.index("$Nssm = $NssmSvc") < text.index("Install-NssmService 'OllamaService'")


def test_gpu_node_native_stderr_not_fatal() -> None:
    text = _text(SETUP)
    for needle in ("& $tsExe set --unattended=true", "& $tsExe ip -4", "powercfg /deviceenablewake", "winget list"):
        line = next(line for line in text.splitlines() if needle in line)
        assert "$ErrorActionPreference = 'Continue'" in line, line


def test_gpu_node_recap_points_to_local_config() -> None:
    text = _text(SETUP)
    assert "  config.yaml :" not in text
    assert "config.local.yaml" in text
    assert "sur le Mac" not in text


def test_voice_messages_match_the_studio() -> None:
    # Le panneau Machines est à part (pas dans Réglages), et le Studio n'a pas de conversation vocale.
    text = _text(INSTALL)
    assert "Réglages > Machines" not in text
    assert "parle à Nova" not in text
    assert "Enable-ScheduledTask -TaskPath ''\\Nova\\'' -TaskName livekit" in text
    assert "la dictée (bouton micro du chat) marche tout de suite" in text


def test_document_tools_installed_without_blocking() -> None:
    # Sans Poppler ni Tesseract, Nova ne lit ni les PDF ni les scans ; leur échec ne doit pas arrêter l'installation.
    text = _text(INSTALL)
    start = text.index("Step 'Lecture des documents")
    section = text[start : text.index("# ------", start)]
    assert "'oschwartz10612.Poppler'" in section and "'UB-Mannheim.TesseractOCR'" in section
    assert "Invoke-Native 'winget'" in section
    assert "Refresh-Path" in section
    assert "Die " not in section and "Ensure-Tool" not in section
    assert "Warn " in section and "--list-langs" in section


def test_service_finds_document_tools_off_path() -> None:
    # L'installateur de Tesseract ne touche pas au PATH : le lanceur du backend cherche aux mêmes endroits.
    install, service = _text(INSTALL), _text(SERVICE)
    lines = [line.strip() for line in _function_body(install, "Find-DocToolDir").splitlines()
             if line.lstrip().startswith(("$Dirs", "ForEach-Object", "Sort-Object"))]
    assert len(lines) == 4 and "Tesseract-OCR" in lines[0] and "oschwartz10612.Poppler_*" in lines[1]
    # Windows PowerShell 5.1 : avec -Recurse, le joker du dernier élément devient un filtre de nom. Le joker choisit
    # donc les dossiers sans -Recurse, puis la recherche descend dans chacun par chemin littéral.
    assert "-Directory" in lines[1] and "-Recurse" not in lines[1]
    assert "-LiteralPath $_.FullName -Recurse -Filter $Exe" in lines[2]
    assert all(line in service for line in lines), lines
    block = service[service.index("if ($Name -eq 'agent') {") :]
    assert block.index("'tesseract.exe'") < block.index('$env:Path = "$env:Path;$Dir"')
    assert service.index("if ($Name -eq 'agent') {") < service.index("while ($true)")


def test_gpu_node_answers_lan_ping_only() -> None:
    # Le relais distingue « allumé hors Tailscale » de « éteint » par le ping, limité au réseau local.
    text = _text(SETUP)
    rule = text.index("New-NetFirewallRule -DisplayName 'Nova Présence (LAN)'")
    assert text.index("Get-NetFirewallRule -DisplayName 'Nova Présence (LAN)'") < rule
    assert "-Protocol ICMPv4 -IcmpType 8 `\n    -RemoteAddress LocalSubnet -Action Allow" in text[rule:]
    assert text.index("Nova Présence (LAN)") < text.index("[CmdletBinding()]")  # listée en tête du script


_OLD_INSTALL = "# ------------------------------------------------------------------ ancienne installation"


def test_conventions() -> None:
    for path in SCRIPTS:
        text = _text(path)
        assert "\u2014" not in text, path
        if path == SETUP:
            # L'ancien nom n'apparaît que dans le bloc qui retire l'installation d'avant le renommage.
            start = text.index(_OLD_INSTALL)
            end = text.index("# ------------------------------------------------------------------", start + 1)
            text = text[:start] + text[end:]
        assert "jarvis" not in text.lower(), path


def test_ancienne_installation_retiree_avant_le_nouveau_service() -> None:
    text = _text(SETUP)
    block = text.index(_OLD_INSTALL)
    assert "& $Nssm remove JarvisPowerAgent confirm" in text[block:]
    assert block < text.index("Install-NssmService 'NovaPowerAgent'")
    # Le jeton d'avant est repris avant qu'un nouveau soit tiré : la machine maison reste reconnue.
    assert text.index("Copy-Item -LiteralPath $OldToken") < text.index("if ($RotateToken -or -not (Test-Path $TokenFile))")


def test_aucun_motif_de_logiciel_malveillant() -> None:
    """Windows Defender a signalé le dépôt au clonage : aucun des motifs qu'il associe aux logiciels malveillants
    (commande encodée, C# compilé à la volée avec appels à kernel32, script exécuté depuis une chaîne téléchargée)."""
    files = [*ROOT.joinpath("scripts").rglob("*.ps1"), *ROOT.joinpath("windows_node").rglob("*.ps1"),
             ROOT / "backend" / "oskit.py", ROOT / "README.md", ROOT / "docs" / "ia-locale.md"]
    for path in files:
        text = path.read_text(encoding="utf-8-sig")
        for motif in ("-EncodedCommand", "FromBase64String", "Add-Type -TypeDefinition", "DllImport",
                      "[scriptblock]::Create", "Invoke-Expression", "DownloadString"):
            assert motif not in text, f"{path.name} : {motif}"
        assert not re.search(r"\|\s*iex\b", text, re.I), path.name
