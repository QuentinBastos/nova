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
function Write-ToLog([scriptblock]$Command) {
    & $Command 2>&1 | ForEach-Object { "$_" } | Add-Content -LiteralPath $Log -Encoding UTF8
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

# Voix : ce lanceur entre dans un objet tâche (job) « tuer à la fermeture ». Quand l'interrupteur arrête la tâche
# planifiée (schtasks /End ne termine que ce processus), livekit-server ou l'agent vocal s'arrêtent avec lui au
# lieu de rester orphelins. Réservé à la voix : le backend doit pouvoir lancer des processus qui lui survivent.
if ($Name -eq 'livekit' -or $Name -eq 'voice') {
    try {
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class NovaJob {
    [StructLayout(LayoutKind.Sequential)]
    struct BasicLimits {
        public long PerProcessUserTimeLimit; public long PerJobUserTimeLimit; public uint LimitFlags;
        public UIntPtr MinimumWorkingSetSize; public UIntPtr MaximumWorkingSetSize; public uint ActiveProcessLimit;
        public UIntPtr Affinity; public uint PriorityClass; public uint SchedulingClass;
    }
    [StructLayout(LayoutKind.Sequential)]
    struct IoCounters { public ulong R; public ulong W; public ulong O; public ulong RB; public ulong WB; public ulong OB; }
    [StructLayout(LayoutKind.Sequential)]
    struct ExtendedLimits {
        public BasicLimits Basic; public IoCounters Io; public UIntPtr ProcessMemoryLimit; public UIntPtr JobMemoryLimit;
        public UIntPtr PeakProcessMemoryUsed; public UIntPtr PeakJobMemoryUsed;
    }
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr CreateJobObject(IntPtr attributes, string name);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool SetInformationJobObject(IntPtr job, int infoClass, ref ExtendedLimits info, uint length);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
    [DllImport("kernel32.dll")]
    static extern IntPtr GetCurrentProcess();
    static IntPtr handle = IntPtr.Zero;
    public static bool Enter() {
        handle = CreateJobObject(IntPtr.Zero, null);
        if (handle == IntPtr.Zero) return false;
        ExtendedLimits info = new ExtendedLimits();
        info.Basic.LimitFlags = 0x2000; // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if (!SetInformationJobObject(handle, 9, ref info, (uint)Marshal.SizeOf(typeof(ExtendedLimits)))) return false;
        return AssignProcessToJobObject(handle, GetCurrentProcess());
    }
}
'@
        if (-not [NovaJob]::Enter()) { Add-Content -Path $Log -Encoding UTF8 -Value "$(Get-Date -Format s) : objet tâche indisponible, arrêt des processus enfants non garanti" }
    } catch {
        Add-Content -Path $Log -Encoding UTF8 -Value "$(Get-Date -Format s) : objet tâche indisponible ($($_.Exception.Message))"
    }
}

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
        Write-ToLog { & $Server --dev --bind 127.0.0.1 --node-ip 127.0.0.1 }
    } else {
        Set-Location (Join-Path $Repo 'voice_agent')
        $Uv = Get-Command uv -ErrorAction SilentlyContinue
        if ($Uv) {
            Write-ToLog { & $Uv.Source run python agent.py start }
        } else {
            Write-ToLog { & (Join-Path $Repo 'voice_agent\.venv\Scripts\python.exe') agent.py start }
        }
    }
    Add-Content -Path $Log -Encoding UTF8 -Value "$(Get-Date -Format s) : $Name arrêté (code $LASTEXITCODE), relance dans 3 s"
    Start-Sleep -Seconds 3
}
