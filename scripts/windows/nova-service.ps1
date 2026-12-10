# Lance un service de Nova et le relance s'il s'arrête (tâches planifiées \Nova\agent et \Nova\ui).
# Le backend s'arrête de lui-même après l'assistant de configuration : il repart ici avec la nouvelle config.
param(
    [Parameter(Mandatory = $true)][ValidateSet('agent', 'ui')][string]$Name
)
$ErrorActionPreference = 'Continue'
$Repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$Logs = Join-Path $env:USERPROFILE '.jarvis\logs'
New-Item -ItemType Directory -Force -Path $Logs | Out-Null
$Log = Join-Path $Logs ($(if ($Name -eq 'agent') { 'backend.log' } else { 'ui.log' }))
$env:PYTHONUNBUFFERED = '1'
$env:NOVA_UI_HOST = '127.0.0.1'

while ($true) {
    if ($Name -eq 'agent') {
        Set-Location $Repo
        & (Join-Path $Repo '.venv\Scripts\python.exe') -m uvicorn backend.main:app --host 127.0.0.1 --port 8420 --no-access-log *>> $Log
    } else {
        Set-Location (Join-Path $Repo 'livekit_app')
        & node (Join-Path $Repo 'livekit_app\node_modules\next\dist\bin\next') start -H 127.0.0.1 -p 8430 *>> $Log
    }
    Add-Content -Path $Log -Value "$(Get-Date -Format s) : $Name arrêté (code $LASTEXITCODE), relance dans 3 s"
    Start-Sleep -Seconds 3
}
