# Installation de Nova sur une machine maison Windows 10 ou 11, en une ligne (PowerShell) :
#
#   & ([scriptblock]::Create((irm https://raw.githubusercontent.com/QuentinBastos/nova/main/scripts/install.ps1)))
#
# (options à la suite, ex. ... install.ps1))) -Ollama -Tailscale)
#
# ou depuis un dépôt cloné :  powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1 [options]
#
# Options : -Dir DOSSIER (défaut %USERPROFILE%\nova), -Ollama, -Model NOM, -Tailscale, -NoOpen, -NoService
#
# Ce que fait le script, sans droits administrateur : git, uv et Node.js LTS par winget s'ils manquent,
# dépendances Python, construction de l'interface, deux tâches planifiées à l'ouverture de session
# (\Nova\agent et \Nova\ui, relancées si elles s'arrêtent), puis ouverture de l'assistant de premier lancement
# sur http://127.0.0.1:8430. Relançable sans risque.
[CmdletBinding()]
param(
    [string]$Dir = $(if ($env:NOVA_DIR) { $env:NOVA_DIR } else { Join-Path $env:USERPROFILE 'nova' }),
    [switch]$Ollama,
    [string]$Model = '',
    [switch]$Tailscale,
    [switch]$NoOpen,
    [switch]$NoService
)
$ErrorActionPreference = 'Stop'
$RepoUrl = if ($env:NOVA_REPO) { $env:NOVA_REPO } else { 'https://github.com/QuentinBastos/nova.git' }
$Pnpm = 'pnpm@9.15.9'
if ($Model) { $Ollama = $true }

function Step([string]$Text) { Write-Host "`n> $Text" -ForegroundColor Magenta }
function Ok([string]$Text) { Write-Host "  OK $Text" -ForegroundColor Green }
function Warn([string]$Text) { Write-Host "  !  $Text" -ForegroundColor Yellow }
function Die([string]$Text) { Write-Host "`nERREUR : $Text" -ForegroundColor Red; exit 1 }

function Refresh-Path {
    $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $user = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = "$machine;$user;$env:USERPROFILE\.local\bin"
}

function Ensure-Tool([string]$Command, [string]$WingetId, [string]$Label) {
    if (Get-Command $Command -ErrorAction SilentlyContinue) { Ok $Label; return }
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        Die "$Label manquant et winget absent : installe-le à la main puis relance ce script."
    }
    winget install --id $WingetId --exact --silent --accept-package-agreements --accept-source-agreements | Out-Host
    Refresh-Path
    if (-not (Get-Command $Command -ErrorAction SilentlyContinue)) { Die "$Label introuvable après installation (ouvre une nouvelle console et relance)." }
    Ok "$Label installé"
}

# ---------------------------------------------------------------- dépôt
Step 'Dépôt Nova'
Ensure-Tool git 'Git.Git' 'git'
$Repo = $null
if ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot '..\backend\main.py'))) {
    $Repo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
    Ok "dépôt local : $Repo"
} else {
    if (Test-Path (Join-Path $Dir '.git')) {
        git -C $Dir pull --ff-only
        if ($LASTEXITCODE -ne 0) { Warn 'mise à jour du dépôt impossible, on garde la version présente' }
    } else {
        git clone --depth 1 $RepoUrl $Dir
        if ($LASTEXITCODE -ne 0) { Die 'clonage du dépôt impossible' }
    }
    $Repo = (Resolve-Path $Dir).Path
    Ok "cloné dans $Repo"
}
Set-Location $Repo

# ---------------------------------------------------------------- outils
Step 'Outils : uv, Node.js'
Ensure-Tool uv 'astral-sh.uv' 'uv'
Ensure-Tool node 'OpenJS.NodeJS.LTS' 'Node.js'
# « node --version » plutôt que « node -p '…"…"…' » : Windows PowerShell 5.1 perd les guillemets internes.
$NodeMajor = ([version]((node --version).Trim().TrimStart('v'))).Major
if ($NodeMajor -lt 20) { Die "Node.js 20 ou plus requis (trouvé : $NodeMajor). winget upgrade OpenJS.NodeJS.LTS" }
if (Get-Command gh -ErrorAction SilentlyContinue) { Ok 'gh (tickets GitHub)' } else { Warn 'gh absent : facultatif, pour les tickets GitHub (winget install GitHub.cli)' }
if (Get-Command claude -ErrorAction SilentlyContinue) { Ok 'claude (Claude Code)' } else { Warn "claude absent : facultatif, pour l'IA cloud (voir docs/ia-locale.md)" }

# ---------------------------------------------------------------- Python
Step 'Environnement Python (uv, Python 3.12)'
uv sync --frozen
if ($LASTEXITCODE -ne 0) { uv sync; if ($LASTEXITCODE -ne 0) { Die 'uv sync a échoué' } }
New-Item -ItemType Directory -Force -Path (Join-Path $env:USERPROFILE '.jarvis'), (Join-Path $env:USERPROFILE 'JarvisMemory') | Out-Null
Ok '.venv prêt'

# ---------------------------------------------------------------- interface
Step "Construction de l'interface"
Set-Location (Join-Path $Repo 'livekit_app')
if (-not (Test-Path '.env.local')) {
    Set-Content -Path '.env.local' -Value "LIVEKIT_URL=ws://127.0.0.1:7880`nLIVEKIT_API_KEY=devkey`nLIVEKIT_API_SECRET=secret`nAGENT_NAME=" -Encoding UTF8
}
npx --yes $Pnpm install --frozen-lockfile
if ($LASTEXITCODE -ne 0) { Die 'installation des dépendances de l''interface impossible' }
npx --yes $Pnpm build
if ($LASTEXITCODE -ne 0) { Die 'construction de l''interface impossible' }
Ok 'livekit_app\.next'
Set-Location $Repo

# ---------------------------------------------------------------- Ollama (facultatif)
if ($Ollama) {
    Step 'Ollama (IA locale)'
    Ensure-Tool ollama 'Ollama.Ollama' 'Ollama'
}

# ---------------------------------------------------------------- tâches planifiées
if (-not $NoService) {
    Step 'Tâches planifiées \Nova\agent et \Nova\ui'
    $Runner = Join-Path $Repo 'scripts\windows\nova-service.ps1'
    $Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
        -MultipleInstances IgnoreNew
    $Trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
    $Principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
    foreach ($Name in 'agent', 'ui') {
        $Action = New-ScheduledTaskAction -Execute 'powershell.exe' `
            -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Runner`" -Name $Name"
        Stop-ScheduledTask -TaskPath '\Nova\' -TaskName $Name -ErrorAction SilentlyContinue
        Register-ScheduledTask -TaskPath '\Nova\' -TaskName $Name -Action $Action -Trigger $Trigger `
            -Settings $Settings -Principal $Principal -Force | Out-Null
        Start-ScheduledTask -TaskPath '\Nova\' -TaskName $Name
        Ok "\Nova\$Name"
    }

    Step 'Démarrage'
    $ready = $false
    foreach ($i in 1..60) {
        try { Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:8420/api/health' -TimeoutSec 2 | Out-Null; $ready = $true; break } catch { Start-Sleep -Seconds 1 }
    }
    if ($ready) { Ok 'backend prêt' } else { Warn "le backend ne répond pas encore : $env:USERPROFILE\.jarvis\logs\backend.log" }
    $ready = $false
    foreach ($i in 1..60) {
        try { Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:8430/' -TimeoutSec 2 | Out-Null; $ready = $true; break } catch { Start-Sleep -Seconds 1 }
    }
    if ($ready) { Ok 'interface prête' } else { Warn "l'interface ne répond pas encore : $env:USERPROFILE\.jarvis\logs\ui.log" }
}

if ($Ollama) {
    Step 'Modèle local'
    if (-not $Model) {
        $Model = (& (Join-Path $Repo '.venv\Scripts\python.exe') -m backend.hardware --model 2>$null)
        if (-not $Model) { $Model = 'gemma4:12b' }
    }
    if ($Model -ne 'none') {
        ollama pull $Model
        if ($LASTEXITCODE -eq 0) { Ok $Model } else { Warn "téléchargement de $Model impossible (Ollama démarré ?)" }
        ollama pull bge-m3 | Out-Null
    } else {
        Warn "Pas assez de mémoire pour un modèle local confortable : choisis l'IA cloud dans l'assistant"
    }
}

if ($Tailscale) {
    Step 'Accès depuis le téléphone (Tailscale)'
    if (Get-Command tailscale -ErrorAction SilentlyContinue) {
        tailscale serve --bg --https=8430 http://127.0.0.1:8430 | Out-Null
        if ($LASTEXITCODE -eq 0) { Ok 'interface publiée sur le tailnet' } else { Warn 'tailscale serve a échoué (Tailscale connecté ? HTTPS activé sur le tailnet ?)' }
    } else {
        Warn 'Tailscale absent : https://tailscale.com/download, puis relance avec -Tailscale'
    }
}

if (-not $NoOpen -and -not $NoService) { Start-Process 'http://127.0.0.1:8430/' }

Write-Host "`nNova est installée." -ForegroundColor Green
Write-Host "  Sur cette machine : http://127.0.0.1:8430/  (l'assistant de premier lancement s'ouvre)"
Write-Host '  Téléphone et autres appareils : Tailscale des deux côtés, relance avec -Tailscale, puis ouvre'
Write-Host "  https://<nom-de-la-machine>.<tailnet>.ts.net:8430/ et entre le code d'appairage"
Write-Host "  (Réglages > Appareils, ou : cd $Repo ; .venv\Scripts\python.exe -m backend.devices code)."
