# Arrête le programme d'un service de Nova et ses processus enfants (tâches planifiées \Nova\agent, \Nova\ui,
# \Nova\livekit et \Nova\voice). « schtasks /End » ne termine que le lanceur nova-service.ps1 : sans ce script, le
# programme qu'il a lancé continuerait seul. Appelé par le backend quand un interrupteur éteint un service, et par
# nova-service.ps1 au démarrage pour retirer ce qu'un lanceur précédent aurait laissé.
# Seuls des processus de Nova sont visés : reconnus par leur ligne de commande et le dossier du dépôt.
param(
    [Parameter(Mandatory = $true)][ValidateSet('agent', 'ui', 'livekit', 'voice')][string]$Name
)
$ErrorActionPreference = 'SilentlyContinue'
$Repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$All = @(Get-CimInstance Win32_Process)
$VoiceDir = Join-Path $Repo 'voice_agent\'
$AgentPy = Join-Path $Repo 'voice_agent\agent.py'

function Test-Target($P) {
    $Line = [string]$P.CommandLine
    $Path = [string]$P.ExecutablePath
    switch ($Name) {
        'agent' { return $Line -like '*uvicorn*backend.main:app*' -and $Line -like '*--port 8420*' }
        'ui' { return $P.Name -eq 'node.exe' -and $Line -like '*next*' -and $Line -like '* start *' -and $Line -like '*-p 8430*' }
        'livekit' { return $P.Name -eq 'livekit-server.exe' -and $Path -like "$env:LOCALAPPDATA\Nova\bin\*" }
        # « agent.py start » en fin de ligne, et dans le dépôt : le chemin complet de agent.py (uv.exe et
        # l'interpréteur lancés par nova-service.ps1) ou un python du venv de voice_agent. Un autre agent LiveKit
        # lancé ailleurs par « uv run python agent.py start » n'est pas visé.
        'voice' {
            if ($Line -notmatch '(^|[\\/"\s])agent\.py"?\s+start\s*$') { return $false }
            return $Line.IndexOf($AgentPy, [StringComparison]::OrdinalIgnoreCase) -ge 0 -or
                $Path.StartsWith($VoiceDir, [StringComparison]::OrdinalIgnoreCase)
        }
    }
    return $false
}

# Le processus visé et toute sa descendance, les enfants d'abord. Jamais ce script ni ses parents.
$Keep = @{}
$Id = $PID
while ($Id) {
    $Keep[[int]$Id] = $true
    $Parent = $All | Where-Object { $_.ProcessId -eq $Id } | Select-Object -First 1
    if (-not $Parent -or $Keep.ContainsKey([int]$Parent.ParentProcessId)) { break }
    $Id = $Parent.ParentProcessId
}
$Stop = New-Object System.Collections.ArrayList
# Un enfant n'est retenu que s'il est né après son parent : Windows réutilise les PID, et ParentProcessId garde
# celui d'un parent mort (explorer.exe, par exemple), qui ne doit pas passer pour un enfant d'un processus de Nova.
# Chaque PID n'est visité qu'une fois (pas de boucle infinie).
$Seen = @{}
function Add-Tree($P) {
    $Id = [int]$P.ProcessId
    if ($Seen.ContainsKey($Id)) { return }
    $Seen[$Id] = $true
    $Born = $P.CreationDate
    foreach ($Child in ($All | Where-Object { $_.ParentProcessId -eq $Id -and $_.ProcessId -ne $Id -and $Born -and $_.CreationDate -and $_.CreationDate -ge $Born })) { Add-Tree $Child }
    if (-not $Keep.ContainsKey($Id) -and -not $Stop.Contains($Id)) { [void]$Stop.Add($Id) }
}
foreach ($P in ($All | Where-Object { Test-Target $_ })) { Add-Tree $P }
foreach ($Id in $Stop) { Stop-Process -Id $Id -Force -ErrorAction SilentlyContinue }
if ($Stop.Count) { Write-Output "$Name : $($Stop.Count) processus arrêtés" }
exit 0
