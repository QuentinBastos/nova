# Lance un service de Nova et le relance s'il s'arrête (tâches planifiées \Nova\agent, \Nova\ui, \Nova\livekit et
# \Nova\voice). Le backend s'arrête de lui-même après l'assistant de configuration : il repart ici avec la
# nouvelle config. \Nova\livekit et \Nova\voice (la voix) sont allumées et éteintes par l'interrupteur « Voix ».
param(
    [Parameter(Mandatory = $true)][ValidateSet('agent', 'ui', 'livekit', 'voice')][string]$Name
)
$ErrorActionPreference = 'Continue'
$Repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$Logs = Join-Path $env:USERPROFILE '.nova\logs'
New-Item -ItemType Directory -Force -Path $Logs | Out-Null
$LogName = @{ agent = 'backend.log'; ui = 'ui.log'; livekit = 'livekit.log'; voice = 'voice.log' }[$Name]
$Log = Join-Path $Logs $LogName
$env:PYTHONUNBUFFERED = '1'
$env:NOVA_UI_HOST = '127.0.0.1'
$env:Path = "$env:Path;$env:USERPROFILE\.local\bin"

# Lecture des documents par le backend (pdftotext, pdftoppm, tesseract) : l'installateur de Tesseract (UB Mannheim)
# ne touche pas au PATH, et Poppler peut rester dans le dossier des paquets winget. Même recherche que
# Find-DocToolDir de scripts\install.ps1 : le dossier trouvé est ajouté au PATH du backend.
if ($Name -eq 'agent') {
    foreach ($Exe in 'pdftotext.exe', 'pdftoppm.exe', 'tesseract.exe') {
        if (Get-Command $Exe -ErrorAction SilentlyContinue) { continue }
        $Dirs = @("$env:ProgramFiles\Tesseract-OCR", "$env:LOCALAPPDATA\Programs\Tesseract-OCR")
        $Dirs += @(Get-ChildItem -Path "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\oschwartz10612.Poppler_*", "$env:ProgramFiles\WinGet\Packages\oschwartz10612.Poppler_*" -Directory -ErrorAction SilentlyContinue |
                ForEach-Object { Get-ChildItem -LiteralPath $_.FullName -Recurse -Filter $Exe -ErrorAction SilentlyContinue } |
                Sort-Object FullName -Descending | ForEach-Object { $_.DirectoryName })
        $Dir = $Dirs | Where-Object { Test-Path -LiteralPath (Join-Path $_ $Exe) } | Select-Object -First 1
        if ($Dir) { $env:Path = "$env:Path;$Dir" }
    }
}

# Sortie d'un programme ajoutée au journal en texte (stderr compris, sans les enveloppes d'erreur de PowerShell).
# Une ligne à la fois, fichier refermé aussitôt : une cmdlet en fin de pipeline garderait le journal ouvert sans
# partage en lecture tant que le programme tourne, et l'état de santé (ou Bloc-notes) ne pourrait plus le lire.
$Utf8 = New-Object System.Text.UTF8Encoding($false)
function Write-ToLog([scriptblock]$Command) {
    & $Command 2>&1 | ForEach-Object { try { [IO.File]::AppendAllText($Log, "$_`r`n", $Utf8) } catch { } }
}

# Journal écrit en UTF-16 par une version précédente (redirection « *>> » de Windows PowerShell 5.1) : l'état de
# santé le lit en UTF-8 et n'y trouvait aucune erreur. On le met de côté une fois, la suite s'écrit en UTF-8.
try {
    $Head = New-Object byte[] 2
    $Fs = [IO.File]::OpenRead($Log)
    try { $Got = $Fs.Read($Head, 0, 2) } finally { $Fs.Close() }
    if ($Got -eq 2 -and $Head[0] -eq 0xFF -and $Head[1] -eq 0xFE) {
        Move-Item -LiteralPath $Log -Destination ($Log -replace '\.log$', '.utf16.log') -Force
    }
} catch { }

# Un lanceur précédent arrêté par « schtasks /End » a pu laisser son programme tourner seul (port occupé, voix
# allumée alors que l'interrupteur est éteint) : on l'arrête avant de relancer.
& (Join-Path $PSScriptRoot 'nova-stop.ps1') -Name $Name | ForEach-Object { Add-Content -Path $Log -Encoding UTF8 -Value "$(Get-Date -Format s) : $_" }

while ($true) {
    if ($Name -eq 'agent') {
        Set-Location $Repo
        Write-ToLog { & (Join-Path $Repo '.venv\Scripts\python.exe') -m uvicorn backend.main:app --host 127.0.0.1 --port 8420 --no-access-log }
    } elseif ($Name -eq 'ui') {
        Set-Location (Join-Path $Repo 'livekit_app')
        Write-ToLog { & node (Join-Path $Repo 'livekit_app\node_modules\next\dist\bin\next') start -H 127.0.0.1 -p 8430 }
    } elseif ($Name -eq 'livekit') {
        Set-Location $Repo
        $Server = Join-Path $env:LOCALAPPDATA 'Nova\bin\livekit-server.exe'
        # Clés propres à la machine (~/.nova/livekit.yaml, écrit par install.ps1 -Voice). Le mode --dev, aux clés
        # publiques, ne sert plus qu'à une voix installée avant : relancer install.ps1 -Voice la passe aux clés.
        $Conf = Join-Path $env:USERPROFILE '.nova\livekit.yaml'
        if (Test-Path -LiteralPath $Conf) { Write-ToLog { & $Server --config $Conf } }
        else { Write-ToLog { & $Server --dev --bind 127.0.0.1 --node-ip 127.0.0.1 } }
    } else {
        Set-Location (Join-Path $Repo 'voice_agent')
        # Chemin complet de agent.py : nova-stop.ps1 reconnaît ainsi l'agent de ce dépôt, et lui seul.
        $AgentPy = Join-Path $Repo 'voice_agent\agent.py'
        $Uv = Get-Command uv -ErrorAction SilentlyContinue
        if ($Uv) {
            Write-ToLog { & $Uv.Source run --frozen python $AgentPy start }
        } else {
            Write-ToLog { & (Join-Path $Repo 'voice_agent\.venv\Scripts\python.exe') $AgentPy start }
        }
    }
    Add-Content -Path $Log -Encoding UTF8 -Value "$(Get-Date -Format s) : $Name arrêté (code $LASTEXITCODE), relance dans 3 s"
    Start-Sleep -Seconds 3
}
