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

function Test-Target($P) {
    $Line = [string]$P.CommandLine
    $Path = [string]$P.ExecutablePath
    switch ($Name) {
        'agent' { return $Line -like '*uvicorn*backend.main:app*' -and $Line -like '*--port 8420*' }
        'ui' { return $P.Name -eq 'node.exe' -and $Line -like '*next*' -and $Line -like '* start *' -and $Line -like '*-p 8430*' }
        'livekit' { return $P.Name -eq 'livekit-server.exe' -and $Path -like "$env:LOCALAPPDATA\Nova\bin\*" }
        'voice' { return $Line -like '*agent.py*start*' -and ($Path -like "$Repo\voice_agent\*" -or $P.Name -eq 'uv.exe') }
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
function Add-Tree([int]$Id) {
    foreach ($Child in ($All | Where-Object { $_.ParentProcessId -eq $Id })) { Add-Tree ([int]$Child.ProcessId) }
    if (-not $Keep.ContainsKey($Id) -and -not $Stop.Contains($Id)) { [void]$Stop.Add($Id) }
}
foreach ($P in ($All | Where-Object { Test-Target $_ })) { Add-Tree ([int]$P.ProcessId) }
foreach ($Id in $Stop) { Stop-Process -Id $Id -Force -ErrorAction SilentlyContinue }
if ($Stop.Count) { Write-Output "$Name : $($Stop.Count) processus arrêtés" }
exit 0
