"""Relecture 1, lot Windows : arrêt des services, journaux, mise à jour interrompue, puces graphiques intégrées.

Pas de PowerShell ici : les scripts sont relus, et le motif de l'agent vocal est essayé en Python (même syntaxe
d'expression régulière que .NET pour ce motif).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from backend import hardware

ROOT = Path(__file__).resolve().parent.parent
STOP = ROOT / "scripts" / "windows" / "nova-stop.ps1"
SERVICE = ROOT / "scripts" / "windows" / "nova-service.ps1"
INSTALL = ROOT / "scripts" / "install.ps1"


def _text(path: Path) -> str:
    return path.read_bytes().decode("utf-8").lstrip("\ufeff")


def _function_body(text: str, name: str) -> str:
    start = text.index(f"function {name}")
    depth = 0
    for i in range(text.index("{", start), len(text)):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if depth == 0:
            return text[start : i + 1]
    raise AssertionError(f"fonction {name} non fermée")


def test_bom_kept() -> None:
    for path in (STOP, SERVICE, INSTALL):
        assert path.read_bytes().startswith(b"\xef\xbb\xbf"), path


# ---------------------------------------------------------------- nova-stop.ps1 -Name voice
def _voice_pattern() -> re.Pattern[str]:
    text = _text(STOP)
    found = re.search(r"\$Line -notmatch '([^']+)'", text)
    assert found, "motif de l'agent vocal introuvable"
    return re.compile(found.group(1), re.I)


def test_voice_target_requires_the_repo() -> None:
    text = _text(STOP)
    voice = text[text.index("'voice' {") : text.index("return $false\n}")]
    # Plus de raccourci « ou uv.exe » qui viserait tout agent LiveKit de la machine.
    assert "uv.exe" not in voice
    assert "$AgentPy" in voice and "$VoiceDir" in voice
    assert "$AgentPy = Join-Path $Repo 'voice_agent\\agent.py'" in text


@pytest.mark.parametrize("line", [
    r'"C:\Users\a\.local\bin\uv.exe" run python C:\Users\a\nova\voice_agent\agent.py start',
    r'"C:\Users\a b\.local\bin\uv.exe" run python "C:\Users\a b\nova\voice_agent\agent.py" start',
    r'"C:\Users\a\nova\voice_agent\.venv\Scripts\python.exe" agent.py start',
    r'python agent.py start',
])
def test_voice_pattern_matches_the_launcher(line: str) -> None:
    assert _voice_pattern().search(line)


@pytest.mark.parametrize("line", [
    r'uv.exe run python src/my_agent.py start',
    r'uv.exe run agent.py restart',
    r'uv.exe run python agent.py start --dev',
    r'python agent.py download-files',
    r'python agent.py start-date 2026',
])
def test_voice_pattern_is_bounded(line: str) -> None:
    assert not _voice_pattern().search(line)


def test_launcher_passes_full_agent_path() -> None:
    # nova-stop.ps1 reconnaît l'agent de ce dépôt par le chemin complet de agent.py.
    text = _text(SERVICE)
    assert "$AgentPy = Join-Path $Repo 'voice_agent\\agent.py'" in text
    assert "run --frozen python $AgentPy start" in text
    assert "python.exe') $AgentPy start" in text
    assert "python agent.py start" not in text


def test_process_tree_checks_creation_date_and_visits_once() -> None:
    # PID réutilisés : un orphelin (explorer.exe) dont le PPID périmé vaut le PID d'un processus de Nova n'est pas
    # son enfant ; et deux PPID qui se pointent l'un l'autre ne font pas boucler la récursion.
    body = _function_body(_text(STOP), "Add-Tree")
    assert "$Seen.ContainsKey($Id)) { return }" in body
    assert body.index("$Seen[$Id] = $true") < body.index("Add-Tree $Child")
    assert "$_.CreationDate -ge $Born" in body


# ---------------------------------------------------------------- nova-service.ps1 : journaux lisibles
def test_write_to_log_does_not_hold_the_log_open() -> None:
    # « | Add-Content -LiteralPath $Log » garde le fichier ouvert sans partage en lecture tant que le programme
    # tourne : l'état de santé ne pouvait plus lire backend.log ni ui.log.
    text = _text(SERVICE)
    body = _function_body(text, "Write-ToLog")
    assert "Add-Content" not in body
    assert "[IO.File]::AppendAllText($Log" in body and "catch" in body
    assert "$Utf8 = New-Object System.Text.UTF8Encoding($false)" in text
    assert not re.search(r"\|\s*Add-Content\s+-LiteralPath\s+\$Log", text)


# ---------------------------------------------------------------- install.ps1 : mise à jour interrompue
def test_die_restarts_the_stopped_tasks() -> None:
    text = _text(INSTALL)
    die = _function_body(text, "Die")
    assert die.index("Restart-StoppedTasks") < die.index("exit 1")
    stop = _function_body(text, "Stop-NovaApp")
    assert "$StoppedTasks.Add($Name)" in stop and "'Running'" in stop
    assert stop.index("$StoppedTasks.Add($Name)") < stop.index("Stop-ScheduledTask")
    restart = _function_body(text, "Restart-StoppedTasks")
    assert "Start-ScheduledTask -TaskPath '\\Nova\\' -TaskName $Name" in restart
    # Défini avant le premier appel possible de Die (après l'en-tête des fonctions).
    assert text.index("$StoppedTasks = New-Object") < text.index("Step 'Dépôt Nova'")


def test_voice_agent_stopped_before_its_uv_sync() -> None:
    text = _text(INSTALL)
    start = text.index("Step 'Voix : agent vocal (voice_agent)'")
    section = text[start : text.index("# ------", start)]
    sync = section.index("Invoke-Native 'uv' @('sync')")
    assert section.index("Stop-ScheduledTask -TaskPath '\\Nova\\' -TaskName 'voice'") < sync
    assert section.index("nova-stop.ps1') -Name voice") < sync
    assert section.index("Start-ScheduledTask -TaskPath '\\Nova\\' -TaskName 'voice'") > sync


def test_no_forbidden_powershell_patterns() -> None:
    for path in (STOP, SERVICE, INSTALL):
        text = _text(path)
        assert "-EncodedCommand" not in text and "Add-Type -TypeDefinition" not in text, path


# ---------------------------------------------------------------- puces graphiques intégrées
@pytest.mark.parametrize("name", ["AMD Radeon 780M Graphics", "AMD Radeon(TM) 680M", "AMD Radeon 890M",
                                  "AMD Radeon(TM) 8060S Graphics", "Intel(R) Arc(TM) 140V GPU (16GB)"])
def test_numbered_integrated_gpu_is_cpu_only(name: str) -> None:
    rec = hardware.recommend(32, [{"name": name, "vram_gb": None, "unified": False}])
    assert "processeur seul" in rec["reason"] and "inconnue" not in rec["reason"]


@pytest.mark.parametrize("name", ["AMD Radeon RX 7600M XT", "AMD Radeon RX 7900 XTX", "AMD Radeon Pro W7900",
                                  "Intel(R) Arc(TM) A770 Graphics"])
def test_dedicated_gpu_still_unknown(name: str) -> None:
    rec = hardware.recommend(32, [{"name": name, "vram_gb": None, "unified": False}])
    assert "processeur seul" not in rec["reason"] and "inconnue" in rec["reason"]
