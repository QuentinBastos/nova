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


def test_one_liner_strips_bom() -> None:
    # irm laisse U+FEFF en tête du texte : [scriptblock]::Create échoue sans TrimStart.
    lines = [line for line in _text(INSTALL).splitlines() if "[scriptblock]::Create" in line]
    assert lines
    for line in lines:
        assert ".TrimStart([char]0xFEFF)" in line, line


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
    assert "if ($Voice -and -not $NoService)" in text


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


def test_conventions() -> None:
    for path in SCRIPTS:
        text = _text(path)
        assert "\u2014" not in text, path
        assert "jarvis" not in text.lower(), path
