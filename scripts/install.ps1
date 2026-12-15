# Installation de Nova sur une machine maison Windows 10 ou 11, en une ligne (PowerShell) : le script est
# enregistré dans un fichier, puis lancé avec -File (rien n'est exécuté directement depuis le réseau).
#
#   irm https://raw.githubusercontent.com/QuentinBastos/nova/main/scripts/install.ps1 -OutFile "$env:TEMP\nova-install.ps1"; powershell -ExecutionPolicy Bypass -File "$env:TEMP\nova-install.ps1"
#
# (options à la suite, ex. ... -File "$env:TEMP\nova-install.ps1" -Ollama -Tailscale). Lancé hors d'un dépôt, il
# clone Nova dans -Dir (défaut %USERPROFILE%\nova).
#
# ou depuis un dépôt cloné :  powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1 [options]
#
# Options : -Dir DOSSIER (défaut %USERPROFILE%\nova), -Ollama, -Model NOM, -Tailscale, -Voice, -NoOpen, -NoService
#
# Ce que fait le script, sans droits administrateur : git, uv et Node.js LTS par winget s'ils manquent,
# Poppler et Tesseract (lecture des PDF et OCR, facultatifs : l'installateur de Tesseract demande l'élévation),
# dépendances Python, construction de l'interface, deux tâches planifiées à l'ouverture de session
# (\Nova\agent et \Nova\ui, relancées si elles s'arrêtent), identité « Nova » des notifications Windows, puis
# ouverture de l'assistant de premier lancement sur http://127.0.0.1:8430. Relançable sans risque.
#
# -Voice ajoute la voix : faster-whisper et kokoro-onnx, modèles Kokoro (%USERPROFILE%\.nova\models\kokoro),
# Whisper small préchargé (la dictée du bouton micro), serveur livekit-server (%LOCALAPPDATA%\Nova\bin, somme
# SHA-256 vérifiée), agent vocal (voice_agent) et deux tâches \Nova\livekit et \Nova\voice, désactivées. La dictée
# n'en a pas besoin : elles servent à un client LiveKit que tu relies toi-même. L'interrupteur Voix du panneau
# Machines du Studio les allume, ou : Enable-ScheduledTask -TaskPath '\Nova\' -TaskName livekit, puis
# Start-ScheduledTask avec les mêmes options (idem pour voice).
[CmdletBinding()]
param(
    [string]$Dir = $(if ($env:NOVA_DIR) { $env:NOVA_DIR } else { Join-Path $env:USERPROFILE 'nova' }),
    [switch]$Ollama,
    [string]$Model = '',
    [switch]$Tailscale,
    [switch]$Voice,
    [switch]$NoOpen,
    [switch]$NoService
)
$ErrorActionPreference = 'Stop'
# Windows PowerShell 5.1 sur un Windows 10 ancien peut encore proposer TLS 1.0 par défaut : GitHub exige TLS 1.2.
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
$RepoUrl = if ($env:NOVA_REPO) { $env:NOVA_REPO } else { 'https://github.com/QuentinBastos/nova.git' }
$Pnpm = 'pnpm@9.15.9'
if ($Model) { $Ollama = $true }

function Step([string]$Text) { Write-Host "`n> $Text" -ForegroundColor Magenta }
function Ok([string]$Text) { Write-Host "  OK $Text" -ForegroundColor Green }
function Warn([string]$Text) { Write-Host "  !  $Text" -ForegroundColor Yellow }
# Lancé par -File : exit 1. Lancé en une ligne (bloc de script, $PSCommandPath vide), exit fermerait la console
# avec le message : on lève une exception, qui arrête l'installation et laisse la fenêtre ouverte.
function Die([string]$Text) {
    Write-Host "`nERREUR : $Text" -ForegroundColor Red
    Restart-StoppedTasks
    if ($PSCommandPath) { exit 1 }
    throw 'Installation de Nova interrompue.'
}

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

# Dossier d'un outil de lecture des documents absent du PATH : l'installateur de Tesseract (UB Mannheim) ne touche
# pas au PATH, et Poppler peut rester dans le dossier des paquets winget. Même recherche dans
# scripts\windows\nova-service.ps1, qui ajoute ce dossier au PATH du backend. Rien s'il est introuvable.
function Find-DocToolDir([string]$Exe) {
    $Dirs = @("$env:ProgramFiles\Tesseract-OCR", "$env:LOCALAPPDATA\Programs\Tesseract-OCR")
    $Dirs += @(Get-ChildItem -Path "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\oschwartz10612.Poppler_*", "$env:ProgramFiles\WinGet\Packages\oschwartz10612.Poppler_*" -Directory -ErrorAction SilentlyContinue |
            ForEach-Object { Get-ChildItem -LiteralPath $_.FullName -Recurse -Filter $Exe -ErrorAction SilentlyContinue } |
            Sort-Object FullName -Descending | ForEach-Object { $_.DirectoryName })
    foreach ($D in $Dirs) { if (Test-Path -LiteralPath (Join-Path $D $Exe)) { return $D } }
}

# Chemin d'un outil de lecture des documents (PATH, sinon Find-DocToolDir) ; rien s'il manque.
function Get-DocTool([string]$Exe) {
    $Cmd = Get-Command $Exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($Cmd) { return $Cmd.Source }
    $D = Find-DocToolDir $Exe
    if ($D) { return (Join-Path $D $Exe) }
}

# Commande native sans arrêt du script sur sa sortie d'erreur (Windows PowerShell 5.1 transforme stderr en
# erreurs, fatales avec 'Stop'). Rend le code de sortie. -Quiet jette la sortie.
function Invoke-Native([string]$Exe, [string[]]$Arguments, [switch]$Quiet) {
    $ErrorActionPreference = 'Continue'
    if ($Quiet) { & $Exe @Arguments 2>&1 | Out-Null } else { & $Exe @Arguments 2>&1 | ForEach-Object { "$_" } | Out-Host }
    return $LASTEXITCODE
}

# Sortie d'une commande native, en lignes de texte ; rien si elle échoue.
function Invoke-NativeOutput([string]$Exe, [string[]]$Arguments) {
    $ErrorActionPreference = 'Continue'
    try { & $Exe @Arguments 2>&1 | ForEach-Object { "$_" } } catch { }
}

# Téléchargement vers un fichier .part renommé à la fin : jamais de fichier tronqué à sa place.
function Save-Download([string]$Url, [string]$Dest) {
    $part = "$Dest.part"
    $ProgressPreference = 'SilentlyContinue'   # la barre de progression de 5.1 ralentit énormément le transfert
    try {
        Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $part -ErrorAction Stop
        Move-Item -LiteralPath $part -Destination $Dest -Force
        return $true
    } catch {
        Remove-Item -LiteralPath $part -Force -ErrorAction SilentlyContinue
        Warn "téléchargement impossible : $Url ($($_.Exception.Message))"
        return $false
    }
}

# Identité « Nova.Studio » des notifications (applis non empaquetées) : le Centre de notifications affiche
# « Nova » et la planète. Le backend refait le même enregistrement avant son premier toast.
function Register-NotificationIdentity([string]$RepoDir) {
    $key = 'HKCU:\Software\Classes\AppUserModelId\Nova.Studio'
    # New-Item -Force sur une clé existante l'effacerait avec ses valeurs : on ne la crée que si elle manque.
    if (-not (Test-Path -LiteralPath $key)) { New-Item -Path $key -Force | Out-Null }
    New-ItemProperty -LiteralPath $key -Name 'DisplayName' -Value 'Nova' -PropertyType String -Force | Out-Null
    $icon = Join-Path $RepoDir 'livekit_app\public\icons\nova-192.png'
    if (Test-Path -LiteralPath $icon) {
        New-ItemProperty -LiteralPath $key -Name 'IconUri' -Value $icon -PropertyType String -Force | Out-Null
    }
}

# Tâche planifiée à l'ouverture de session, relancée si elle s'arrête. -Disabled : créée éteinte, sauf si elle
# existait déjà allumée (une réinstallation garde l'état choisi par l'interrupteur).
function Register-NovaTask([string]$Name, [switch]$Disabled) {
    $existing = Get-ScheduledTask -TaskPath '\Nova\' -TaskName $Name -ErrorAction SilentlyContinue
    $keepOn = $existing -and ($existing.State -ne 'Disabled')
    $Action = New-ScheduledTaskAction -Execute 'powershell.exe' `
        -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Runner`" -Name $Name"
    Stop-ScheduledTask -TaskPath '\Nova\' -TaskName $Name -ErrorAction SilentlyContinue
    Register-ScheduledTask -TaskPath '\Nova\' -TaskName $Name -Action $Action -Trigger $Trigger `
        -Settings $Settings -Principal $Principal -Force | Out-Null
    if ($Disabled -and -not $keepOn) {
        Disable-ScheduledTask -TaskPath '\Nova\' -TaskName $Name | Out-Null
        Ok "\Nova\$Name (éteinte : interrupteur Voix du panneau Machines)"
    } else {
        Start-ScheduledTask -TaskPath '\Nova\' -TaskName $Name
        Ok "\Nova\$Name"
    }
}

# Tâches arrêtées par Stop-NovaApp, relancées par Die si l'installation s'interrompt avant Register-NovaTask :
# sinon Nova resterait éteinte jusqu'à la prochaine ouverture de session.
$StoppedTasks = New-Object System.Collections.ArrayList
function Restart-StoppedTasks {
    if ($StoppedTasks.Count -eq 0) { return }
    foreach ($Name in $StoppedTasks) {
        try { Start-ScheduledTask -TaskPath '\Nova\' -TaskName $Name -ErrorAction Stop } catch { }
    }
    Write-Host "  Nova est relancée telle quelle (\Nova\$($StoppedTasks -join ', \Nova\')) : corrige l'erreur puis relance ce script." -ForegroundColor Yellow
    $StoppedTasks.Clear()
}

# Mise à jour : arrête la version en cours avant uv sync et la construction. Stop-ScheduledTask ne termine que le
# lanceur PowerShell : python (8420) et node (8430) lui survivraient avec l'ancien code, garderaient les ports (les
# nouveaux lanceurs échoueraient en boucle) et verrouilleraient les fichiers du .venv.
function Stop-NovaApp([string]$RepoDir) {
    try {
        # Les tâches d'abord : sinon le lanceur relance le processus arrêté 3 s plus tard.
        foreach ($Name in 'agent', 'ui') {
            $Task = Get-ScheduledTask -TaskPath '\Nova\' -TaskName $Name -ErrorAction SilentlyContinue
            if ($Task -and $Task.State -eq 'Running' -and -not $StoppedTasks.Contains($Name)) { [void]$StoppedTasks.Add($Name) }
            Stop-ScheduledTask -TaskPath '\Nova\' -TaskName $Name -ErrorAction SilentlyContinue
        }
        $Ids = @(Get-NetTCPConnection -State Listen -LocalPort 8420, 8430 -ErrorAction SilentlyContinue |
            Select-Object -ExpandProperty OwningProcess -Unique)
        $Procs = @()
        if ($Ids.Count -gt 0) {
            $Procs = @(Get-Process -Id $Ids -ErrorAction SilentlyContinue | Where-Object { $_.Name -in 'python', 'node' })
        }
        # python.exe du .venv n'est qu'un relais qui lance l'interpréteur de base : il tient lui aussi le .venv.
        $VenvDir = Join-Path $RepoDir '.venv\'
        $Procs += @(Get-Process -Name 'python' -ErrorAction SilentlyContinue |
            Where-Object { $_.Path -and $_.Path.StartsWith($VenvDir, [StringComparison]::OrdinalIgnoreCase) })
        if ($Procs.Count -gt 0) {
            $Procs | Stop-Process -Force -ErrorAction SilentlyContinue
            Start-Sleep -Seconds 2
            Ok 'version en cours arrêtée (backend, interface)'
        }
    } catch {
        Warn "arrêt de la version en cours incomplet : $($_.Exception.Message)"
    }
}

# ---------------------------------------------------------------- dépôt
Step 'Dépôt Nova'
Ensure-Tool git 'Git.Git' 'git'
$Repo = $null
if ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot '..\backend\main.py'))) {
    $Repo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
    Ok "dépôt local : $Repo"
    # Relancé pour mettre à jour (le Studio le conseille sous Windows) : la nouvelle version d'abord.
    if (Test-Path (Join-Path $Repo '.git')) {
        git -C $Repo pull --ff-only
        if ($LASTEXITCODE -ne 0) { Warn 'mise à jour du dépôt impossible (modifications locales ?), on garde la version présente' }
    }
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

# Sans eux, Nova ne lit ni les PDF ni les scans (fiches de paie, factures) : facultatifs, un échec ne bloque pas.
Step 'Lecture des documents : Poppler (PDF), Tesseract (OCR)'
foreach ($Tool in @(
        @{ Exe = 'pdftotext.exe'; Id = 'oschwartz10612.Poppler'; Label = 'Poppler (lecture des PDF)' },
        @{ Exe = 'tesseract.exe'; Id = 'UB-Mannheim.TesseractOCR'; Label = 'Tesseract (OCR des scans)' })) {
    if (-not (Get-DocTool $Tool.Exe) -and (Get-Command winget -ErrorAction SilentlyContinue)) {
        $null = Invoke-Native 'winget' @('install', '--id', $Tool.Id, '--exact', '--silent', '--accept-package-agreements', '--accept-source-agreements')
        Refresh-Path
    }
    $Found = Get-DocTool $Tool.Exe
    if ($Found) {
        Ok "$($Tool.Label) : $Found"
    } else {
        Warn "$($Tool.Label) absent, Nova ne pourra pas lire ces documents : winget install -e --id $($Tool.Id), puis relance ce script"
    }
}
# Nova lance l'OCR en français et en anglais : sans fra.traineddata, il se replie sur l'anglais seul (accents mal lus).
$Tesseract = Get-DocTool 'tesseract.exe'
if ($Tesseract -and -not ((Invoke-NativeOutput $Tesseract @('--list-langs')) | Where-Object { $_.Trim() -eq 'fra' })) {
    Warn "Tesseract sans le français : ajoute fra.traineddata (dépôt tesseract-ocr/tessdata_fast) dans $(Join-Path (Split-Path -Parent $Tesseract) 'tessdata')"
}

# ---------------------------------------------------------------- Python
Step 'Environnement Python (uv, Python 3.12)'
Stop-NovaApp $Repo
$VenvPython = Join-Path $Repo '.venv\Scripts\python.exe'
# Sans -Voice, une voix déjà installée est gardée (uv sync retire les paquets d'un extra absent).
$VoiceExtra = $Voice -or ((Test-Path -LiteralPath $VenvPython) -and ((Invoke-Native $VenvPython @('-c', 'import faster_whisper') -Quiet) -eq 0))
$SyncArgs = @()
if ($VoiceExtra) { $SyncArgs = @('--extra', 'voice') }
uv sync --frozen @SyncArgs
if ($LASTEXITCODE -ne 0) {
    uv sync @SyncArgs
    if ($LASTEXITCODE -ne 0) {
        if (-not $VoiceExtra) { Die 'uv sync a échoué' }
        # Voix impossible ici (ctranslate2 n'a pas de wheel pour Windows ARM64, par exemple) : Nova s'installe sans.
        Warn 'dépendances de la voix impossibles à installer sur cette machine : Nova continue sans la voix'
        $VoiceExtra = $false; $Voice = $false
        uv sync --frozen
        if ($LASTEXITCODE -ne 0) { uv sync; if ($LASTEXITCODE -ne 0) { Die 'uv sync a échoué' } }
    }
}
New-Item -ItemType Directory -Force -Path (Join-Path $env:USERPROFILE '.nova'), (Join-Path $env:USERPROFILE 'NovaMemory') | Out-Null
Ok $(if ($VoiceExtra) { '.venv prêt (voix comprise)' } else { '.venv prêt' })

Step 'Notifications Windows (identité « Nova »)'
try { Register-NotificationIdentity $Repo; Ok 'HKCU\Software\Classes\AppUserModelId\Nova.Studio' }
catch { Warn "identité des notifications non enregistrée : $($_.Exception.Message)" }

# ---------------------------------------------------------------- interface
Step "Construction de l'interface"
Set-Location (Join-Path $Repo 'livekit_app')
# npx.cmd et non npx : PowerShell choisirait npx.ps1, refusé par la politique d'exécution par défaut (Restricted)
# quand le script tourne en une ligne, sans -ExecutionPolicy Bypass. (Volta, lui, ne fournit qu'un npx.exe.)
$Npx = if (Get-Command npx.cmd -ErrorAction SilentlyContinue) { 'npx.cmd' } else { 'npx' }
& $Npx --yes $Pnpm install --frozen-lockfile
if ($LASTEXITCODE -ne 0) { Die 'installation des dépendances de l''interface impossible' }
& $Npx --yes $Pnpm build
if ($LASTEXITCODE -ne 0) { Die 'construction de l''interface impossible' }
Ok 'livekit_app\.next'
Set-Location $Repo

# ---------------------------------------------------------------- Ollama (facultatif)
if ($Ollama) {
    Step 'Ollama (IA locale)'
    Ensure-Tool ollama 'Ollama.Ollama' 'Ollama'
}

# ---------------------------------------------------------------- voix (facultatif)
$LiveKitExe = Join-Path $env:LOCALAPPDATA 'Nova\bin\livekit-server.exe'
if ($Voice) {
    Step 'Voix : modèles Kokoro (synthèse)'
    # Dossier de config.yaml (voice.tts_model_path = ~/.nova/models/kokoro/...) : ~ vaut %USERPROFILE% sous Windows.
    $Kokoro = Join-Path $env:USERPROFILE '.nova\models\kokoro'
    New-Item -ItemType Directory -Force -Path $Kokoro | Out-Null
    $KokoroBase = 'https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0'
    foreach ($File in 'kokoro-v1.0.onnx', 'voices-v1.0.bin') {
        $Dest = Join-Path $Kokoro $File
        if (-not ((Test-Path -LiteralPath $Dest) -and (Get-Item -LiteralPath $Dest).Length -gt 0)) {
            $null = Save-Download "$KokoroBase/$File" $Dest
        }
        if ((Test-Path -LiteralPath $Dest) -and (Get-Item -LiteralPath $Dest).Length -gt 0) { Ok $File } else { Warn "$File absent (synthèse vocale désactivée)" }
    }

    Step 'Voix : Whisper small (transcription)'
    # Préchargé pour que la première dictée ne télécharge rien.
    $Code = Invoke-Native $VenvPython @('-c', "from faster_whisper import WhisperModel; WhisperModel('small', device='cpu', compute_type='int8')") -Quiet
    if ($Code -eq 0) { Ok 'Whisper small en cache' } else { Warn 'Whisper non préchargé (il se téléchargera à la première dictée)' }

    Step 'Voix : serveur LiveKit'
    $Arch = if ($env:PROCESSOR_ARCHITEW6432) { $env:PROCESSOR_ARCHITEW6432 } else { $env:PROCESSOR_ARCHITECTURE }
    $LkArch = if ($Arch -eq 'ARM64') { 'arm64' } else { 'amd64' }
    $LkVersion = $env:NOVA_LIVEKIT_VERSION
    if (-not $LkVersion) {
        try {
            $LkVersion = ([string](Invoke-RestMethod -UseBasicParsing -Uri 'https://api.github.com/repos/livekit/livekit/releases/latest' -ErrorAction Stop).tag_name).TrimStart('v')
        } catch {
            $LkVersion = '1.14.0'
            Warn "dernière version de LiveKit inconnue (API GitHub injoignable) : $LkVersion"
        }
    }
    $Current = ''
    if (Test-Path -LiteralPath $LiveKitExe) { $Current = ((Invoke-NativeOutput $LiveKitExe @('--version')) -join ' ') }
    if ($Current -match ('(^|[^\d.])' + [regex]::Escape($LkVersion) + '($|[^\d.])')) {
        Ok "livekit-server $LkVersion déjà installé"
    } else {
        $Zip = "livekit_${LkVersion}_windows_$LkArch.zip"
        $Base = "https://github.com/livekit/livekit/releases/download/v$LkVersion"
        $Tmp = Join-Path ([IO.Path]::GetTempPath()) ('nova-livekit-' + [guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Force -Path $Tmp | Out-Null
        try {
            $ZipPath = Join-Path $Tmp $Zip
            $SumsPath = Join-Path $Tmp 'checksums.txt'
            if (-not (Save-Download "$Base/$Zip" $ZipPath)) { throw "archive $Zip introuvable" }
            if (-not (Save-Download "$Base/checksums.txt" $SumsPath)) { throw 'checksums.txt introuvable : archive non vérifiable, pas installée' }
            $Line = Get-Content -LiteralPath $SumsPath | Where-Object { $_ -match ('\s\*?' + [regex]::Escape($Zip) + '\s*$') } | Select-Object -First 1
            if (-not $Line) { throw "$Zip absent de checksums.txt : archive non vérifiable, pas installée" }
            $Expected = ($Line.Trim() -split '\s+')[0].ToLowerInvariant()
            $Actual = (Get-FileHash -LiteralPath $ZipPath -Algorithm SHA256).Hash.ToLowerInvariant()
            if ($Expected -ne $Actual) { throw "somme SHA-256 de $Zip incorrecte (attendu $Expected, obtenu $Actual)" }
            Ok "somme SHA-256 vérifiée ($Zip)"
            $Unzip = Join-Path $Tmp 'x'
            Expand-Archive -LiteralPath $ZipPath -DestinationPath $Unzip -Force
            $Found = Get-ChildItem -LiteralPath $Unzip -Recurse -Filter 'livekit-server.exe' | Select-Object -First 1
            if (-not $Found) { throw "livekit-server.exe absent de $Zip" }
            # Le binaire en service est verrouillé : on arrête la tâche et le processus avant de le remplacer.
            Stop-ScheduledTask -TaskPath '\Nova\' -TaskName 'livekit' -ErrorAction SilentlyContinue
            Get-Process -Name 'livekit-server' -ErrorAction SilentlyContinue |
                Where-Object { $_.Path -eq $LiveKitExe } | Stop-Process -Force -ErrorAction SilentlyContinue
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $LiveKitExe) | Out-Null
            Copy-Item -LiteralPath $Found.FullName -Destination $LiveKitExe -Force
            Ok "livekit-server $LkVersion ($LiveKitExe)"
        } catch {
            Warn "serveur LiveKit non installé : $($_.Exception.Message)"
        } finally {
            Remove-Item -LiteralPath $Tmp -Recurse -Force -ErrorAction SilentlyContinue
        }
    }

    Step 'Voix : agent vocal (voice_agent)'
    # Agent vocal allumé : son python garde chargés les .pyd et .dll du venv, et uv sync ne pourrait pas les
    # remplacer. On l'arrête le temps de la mise à jour (même raison que Stop-NovaApp), puis on le relance.
    $VoiceTask = Get-ScheduledTask -TaskPath '\Nova\' -TaskName 'voice' -ErrorAction SilentlyContinue
    $VoiceWasRunning = $VoiceTask -and $VoiceTask.State -eq 'Running'
    if ($VoiceWasRunning) {
        Stop-ScheduledTask -TaskPath '\Nova\' -TaskName 'voice' -ErrorAction SilentlyContinue
        & (Join-Path $Repo 'scripts\windows\nova-stop.ps1') -Name voice | Out-Host
        Start-Sleep -Seconds 2
    }
    Set-Location (Join-Path $Repo 'voice_agent')
    # --frozen : le uv.lock du dépôt, sans le réécrire (modifié hors de git, il bloquerait les mises à jour).
    $VoiceSync = Invoke-Native 'uv' @('sync', '--frozen')
    if ($VoiceSync -ne 0) {
        Warn 'uv sync --frozen de voice_agent a échoué : nouvel essai avec uv sync, qui peut réécrire uv.lock'
        $VoiceSync = Invoke-Native 'uv' @('sync')
    }
    if ($VoiceSync -eq 0) {
        # Modèles de l'agent (détection de voix) téléchargés une fois pour toutes, par le python du venv (uv run
        # peut réécrire uv.lock).
        $VoicePython = Join-Path $Repo 'voice_agent\.venv\Scripts\python.exe'
        if ((Invoke-Native $VoicePython @('agent.py', 'download-files') -Quiet) -eq 0) { Ok 'voice_agent\.venv et modèles' }
        else { Warn 'modèles de l''agent vocal non téléchargés (ils le seront au premier démarrage)' }
    } else {
        Warn 'uv sync de voice_agent a échoué : agent vocal indisponible'
    }
    Set-Location $Repo

    Step 'Voix : clés LiveKit'
    # Clés propres à la machine, jamais les clés publiques « devkey/secret » du mode --dev (n'importe quel programme
    # de la machine ouvrirait une salle où l'agent vocal le suit). Gardées si déjà là (~/.nova/livekit.keys), sinon
    # tirées au hasard. Le serveur lit ~/.nova/livekit.yaml (scripts\windows\nova-service.ps1), l'agent vocal
    # voice_agent\.env ; AGENT_NAME=nova : l'agent ne rejoint que les salles dont le jeton le demande. L'interface
    # (livekit_app) ne parle pas à LiveKit : elle n'a pas besoin des clés.
    $NovaData = Join-Path $env:USERPROFILE '.nova'
    $LkKeys = Join-Path $NovaData 'livekit.keys'
    $LkConf = Join-Path $NovaData 'livekit.yaml'
    New-Item -ItemType Directory -Force -Path $NovaData | Out-Null
    if (-not ((Test-Path -LiteralPath $LkKeys) -and ([string](Get-Content -LiteralPath $LkKeys -Raw)).Trim())) {
        $Bytes = New-Object byte[] 38
        [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($Bytes)
        $Hex = -join ($Bytes | ForEach-Object { $_.ToString('x2') })
        Set-Content -LiteralPath $LkKeys -Value ('API' + $Hex.Substring(0, 12) + ' ' + $Hex.Substring(12, 64)) -Encoding ASCII
    }
    $LkPair = ([string](Get-Content -LiteralPath $LkKeys -Raw)).Trim() -split '\s+'
    $LkKey = $LkPair[0]; $LkSecret = $LkPair[1]
    if (-not (Test-Path -LiteralPath $LkConf)) {
        $Yaml = @(
            '# Écrit par scripts/install.ps1 : serveur LiveKit de la machine seule, clés propres à la machine.',
            'port: 7880', 'bind_addresses: ["127.0.0.1"]', 'rtc:', '  tcp_port: 7881', '  port_range_start: 50000',
            '  port_range_end: 60000', '  use_external_ip: false', '  node_ip: 127.0.0.1', 'keys:',
            "  ${LkKey}: $LkSecret", 'logging:', '  level: info')
        [IO.File]::WriteAllLines($LkConf, [string[]]$Yaml)   # UTF-8 sans BOM
    }
    $VoiceEnv = Join-Path $Repo 'voice_agent\.env'
    # Nom de l'agent : celui déjà choisi (même vide) ; vide pour un .env d'avant sans nom ; « nova » sinon.
    $AgentName = 'nova'
    if (Test-Path -LiteralPath $VoiceEnv) {
        $Line = Get-Content -LiteralPath $VoiceEnv | Where-Object { $_ -match '^AGENT_NAME=' } | Select-Object -Last 1
        $AgentName = if ($Line) { $Line.Substring(11) } else { '' }
    }
    foreach ($EnvFile in @($VoiceEnv)) {
        $Values = [ordered]@{ LIVEKIT_URL = 'ws://127.0.0.1:7880'; LIVEKIT_API_KEY = $LkKey
                              LIVEKIT_API_SECRET = $LkSecret; AGENT_NAME = $AgentName }
        $Kept = @(if (Test-Path -LiteralPath $EnvFile) {
            Get-Content -LiteralPath $EnvFile | Where-Object { $_ -notmatch '^(LIVEKIT_URL|LIVEKIT_API_KEY|LIVEKIT_API_SECRET|AGENT_NAME)=' }
        })
        # ASCII : sans l'en-tête BOM de Windows PowerShell 5.1, que python-dotenv lirait dans le premier nom.
        Set-Content -LiteralPath $EnvFile -Encoding ASCII -Value ($Kept + @($Values.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" }))
    }
    Ok "clés LiveKit : $LkKeys"
    if ($VoiceWasRunning) { Start-ScheduledTask -TaskPath '\Nova\' -TaskName 'voice' -ErrorAction SilentlyContinue }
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
    foreach ($Name in 'agent', 'ui') { Register-NovaTask $Name }
    if ($Voice) {
        Step 'Tâches planifiées de la voix \Nova\livekit et \Nova\voice'
        if (Test-Path -LiteralPath $LiveKitExe) { Register-NovaTask 'livekit' -Disabled } else { Warn "\Nova\livekit non créée : $LiveKitExe absent" }
        Register-NovaTask 'voice' -Disabled
    }

    Step 'Démarrage'
    $ready = $false
    foreach ($i in 1..60) {
        try { Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:8420/api/health' -TimeoutSec 2 | Out-Null; $ready = $true; break } catch { Start-Sleep -Seconds 1 }
    }
    if ($ready) { Ok 'backend prêt' } else { Warn "le backend ne répond pas encore : $env:USERPROFILE\.nova\logs\backend.log" }
    $ready = $false
    foreach ($i in 1..60) {
        try { Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:8430/' -TimeoutSec 2 | Out-Null; $ready = $true; break } catch { Start-Sleep -Seconds 1 }
    }
    if ($ready) { Ok 'interface prête' } else { Warn "l'interface ne répond pas encore : $env:USERPROFILE\.nova\logs\ui.log" }
} else {
    Step 'Lancement à la main (une fenêtre PowerShell par commande)'
    Write-Host "    cd '$Repo' ; .venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8420"
    Write-Host "    cd '$Repo\livekit_app' ; `$env:NOVA_UI_HOST='127.0.0.1' ; node node_modules\next\dist\bin\next start -H 127.0.0.1 -p 8430"
    if ($Voice) {
        Write-Host '  Voix (serveur LiveKit local, puis agent vocal) :'
        Write-Host "    & '$LiveKitExe' --config '$env:USERPROFILE\.nova\livekit.yaml'"
        Write-Host "    cd '$Repo\voice_agent' ; uv run --frozen python agent.py start"
        Write-Host '  (sans tâche planifiée, le panneau Machines n''a pas d''interrupteur Voix ; la dictée marche sans eux)'
    }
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
if ($NoService) {
    Write-Host "  Sur cette machine : lance le backend et l'interface (commandes ci-dessus), puis ouvre http://127.0.0.1:8430/"
} else {
    Write-Host "  Sur cette machine : http://127.0.0.1:8430/  (l'assistant de premier lancement s'ouvre)"
}
Write-Host '  Téléphone et autres appareils : Tailscale des deux côtés, relance avec -Tailscale, puis ouvre'
Write-Host "  https://<nom-de-la-machine>.<tailnet>.ts.net:8430/ et entre le code d'appairage"
Write-Host "  (Réglages > Appareils, ou : cd $Repo ; .venv\Scripts\python.exe -m backend.devices code)."
if ($Voice) {
    Write-Host '  Voix : la dictée (bouton micro du chat) marche tout de suite. LiveKit et l''agent vocal servent à un'
    Write-Host '  client LiveKit que tu relies toi-même (aucun n''est fourni) :'
    if ($NoService) {
        Write-Host '  lance-les à la main (commandes ci-dessus).'
    } else {
        Write-Host '  interrupteur Voix du panneau Machines, ou Enable-ScheduledTask -TaskPath ''\Nova\'' -TaskName livekit,'
        Write-Host '  puis Start-ScheduledTask avec les mêmes options (idem pour voice).'
    }
}
