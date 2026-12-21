#Requires -RunAsAdministrator
<#
.SYNOPSIS
  Prépare le PC fixe Windows comme nœud de calcul Nova (Ollama sur RX 7900 XT + agent d'alimentation).

.DESCRIPTION
  - détecte l'IP Tailscale, coupe l'hibernation, active le Wake-on-LAN de la carte Ethernet ;
  - installe NSSM et enregistre deux services démarrés au boot (avant ouverture de session) :
      OllamaService     : ollama serve sur <IP Tailscale>:11434 (flash attention, KV q8_0, RX 7900 XT seule)
      NovaPowerAgent  : windows_node\power_agent.py sur <IP Tailscale>:8421, jeton Bearer
  - pare-feu : 11434 et 8421 ouverts au seul sous-réseau Tailscale 100.64.0.0/10, ping (ICMPv4 echo) autorisé
    depuis le seul réseau local (règle « Nova Présence (LAN) », présence du PC vue du relais) ;
  - télécharge les modèles et affiche les valeurs à reporter sur la machine maison (assistant de Nova, étape
    « PC à GPU », ou config.local.yaml ; jamais config.yaml, suivi par git).
  - les services tournent en SYSTEM : leurs fichiers sont dans des dossiers modifiables par les seuls
    administrateurs (ProgramData verrouillé, copie d'Ollama et de NSSM sous Program Files\NovaNode).

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\windows_node\setup_windows.ps1
  powershell -ExecutionPolicy Bypass -File .\windows_node\setup_windows.ps1 -SkipModels -RotateToken
#>
[CmdletBinding()]
param(
    [string[]]$Models = @('gemma4:26b', 'bge-m3'),
    [switch]$SkipModels,
    [switch]$RotateToken,
    [int]$OllamaPort = 11434,
    [int]$PowerPort = 8421
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$RepoNode = $PSScriptRoot
$DataDir = Join-Path $env:ProgramData 'NovaPowerAgent'
$OllamaLogDir = Join-Path $env:ProgramData 'OllamaService'
$TokenFile = Join-Path $DataDir 'power_token'
$TailscaleCidr = '100.64.0.0/10'

function Step($msg) { Write-Host "`n▸ $msg" -ForegroundColor Magenta }
function Ok($msg) { Write-Host "  ✓ $msg" -ForegroundColor Green }
function Warn($msg) { Write-Host "  ! $msg" -ForegroundColor Yellow }
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
}

# L'utilisateur interactif (celui qui a lancé la console admin), pour le dossier des modèles.
$InteractiveUser = (Get-CimInstance Win32_ComputerSystem).UserName
$UserName = if ($InteractiveUser) { ($InteractiveUser -split '\\')[-1] } else { $env:USERNAME }
$UserProfile = (Get-CimInstance Win32_UserProfile | Where-Object { $_.LocalPath -like "*\$UserName" } | Select-Object -First 1).LocalPath
if (-not $UserProfile) { $UserProfile = "C:\Users\$UserName" }
$ModelsDir = Join-Path $UserProfile '.ollama\models'

New-Item -ItemType Directory -Force -Path $DataDir, $OllamaLogDir, $ModelsDir | Out-Null
# Sous ProgramData, le groupe Users peut créer des fichiers dans tout sous-dossier (droit hérité). Or les services
# tournent en SYSTEM : un hmac.py posé à côté de power_agent.py, ou un .pth dans le venv, s'exécuterait en SYSTEM.
# Accès réservé à SYSTEM et aux administrateurs (SID : les noms changent avec la langue de Windows) ; l'héritage
# propage ces droits aux sous-dossiers déjà là (venv, python). power_token garde ses droits explicites.
foreach ($d in @($DataDir, $OllamaLogDir)) {
    icacls $d /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "icacls a échoué sur $d" }
}

# ------------------------------------------------------------------ Tailscale
Step 'Adresse Tailscale'
$TailscaleIp = $null
$tsExe = Join-Path $env:ProgramFiles 'Tailscale\tailscale.exe'
# & { $ErrorActionPreference = 'Continue'; ... } : sous 5.1, avec 'Stop', le stderr redirigé d'un exe devient une
# exception qui arrêterait le script (voir Install-NssmService). Le code de sortie reste dans $LASTEXITCODE.
if (Test-Path $tsExe) { $TailscaleIp = & { $ErrorActionPreference = 'Continue'; & $tsExe ip -4 2>$null | Select-Object -First 1 } }
if (-not $TailscaleIp) {
    $TailscaleIp = (Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.InterfaceAlias -like '*Tailscale*' -or $_.IPAddress -like '100.*' } |
        Select-Object -First 1).IPAddress
}
if (-not $TailscaleIp -or $TailscaleIp -notlike '100.*') {
    throw 'IP Tailscale introuvable. Installe Tailscale (winget install Tailscale.Tailscale), connecte-toi, puis relance.'
}
$TailscaleIp = $TailscaleIp.Trim()
Ok "IP Tailscale : $TailscaleIp"
# Mode sans session : Tailscale reste connecté sans session Windows ouverte. Sans lui, après un redémarrage
# (mise à jour de Windows la nuit), le PC est allumé mais absent du tailnet : Ollama et l'agent d'alimentation,
# qui écoutent sur l'adresse Tailscale, ne démarrent pas et Nova croit le PC éteint.
if (Test-Path $tsExe) {
    & { $ErrorActionPreference = 'Continue'; & $tsExe set --unattended=true 2>$null | Out-Null }
    if ($LASTEXITCODE -eq 0) { Ok 'Tailscale reste connecté sans session ouverte (mode unattended)' }
    else { Warn 'Mode unattended de Tailscale non activé : lance « tailscale set --unattended » sur ce PC' }
}

# ------------------------------------------------------------------ alimentation et Wake-on-LAN
Step 'Alimentation : hibernation coupée, veille S3, Wake-on-LAN'
powercfg -h off | Out-Null   # coupe aussi le démarrage rapide, qui empêche souvent le WoL
# Minuteurs de réveil coupés : sinon Windows Update ou une tâche planifiée rallume le PC la nuit,
# et la VRAM / le courant partent sans que Nova l'ait demandé. Seul le WoL (le switch du Studio) le réveille.
powercfg /SETACVALUEINDEX SCHEME_CURRENT SUB_SLEEP RTCWAKE 0 | Out-Null
powercfg /SETACTIVE SCHEME_CURRENT | Out-Null
Ok 'Hibernation désactivée'
$sleepStates = (powercfg /a) -join "`n"
if ($sleepStates -match 'Standby \(S3\)' -or $sleepStates -match 'Veille \(S3\)') { Ok 'Veille S3 disponible' }
else { Warn "Veille S3 non listée par 'powercfg /a' (Modern Standby ?) : le WoL depuis la veille peut échouer." }

$eth = Get-NetAdapter -Physical | Where-Object { $_.Status -eq 'Up' -and $_.MediaType -eq '802.3' } | Select-Object -First 1
if (-not $eth) { $eth = Get-NetAdapter -Physical | Where-Object { $_.MediaType -eq '802.3' } | Select-Object -First 1 }
$MacAddress = $null
if ($eth) {
    $MacAddress = $eth.MacAddress.Replace('-', ':')
    foreach ($prop in @('Wake on Magic Packet', 'Réveil sur paquet magique', 'Wake on magic packet')) {
        Set-NetAdapterAdvancedProperty -Name $eth.Name -DisplayName $prop -DisplayValue 'Enabled' -ErrorAction SilentlyContinue
        Set-NetAdapterAdvancedProperty -Name $eth.Name -DisplayName $prop -DisplayValue 'Activé' -ErrorAction SilentlyContinue
    }
    Set-NetAdapterPowerManagement -Name $eth.Name -WakeOnMagicPacket Enabled -ErrorAction SilentlyContinue
    & { $ErrorActionPreference = 'Continue'; powercfg /deviceenablewake "$($eth.InterfaceDescription)" 2>$null | Out-Null }
    Ok "Carte Ethernet $($eth.Name) ($MacAddress) : réveil par paquet magique activé"
    Warn 'Vérifie aussi dans le BIOS : Wake on LAN / Power On By PCI-E = Enabled, ErP = Disabled.'
} else {
    Warn 'Aucune carte Ethernet : le Wake-on-LAN exige un câble (le Wi-Fi ne réveille pas une machine en veille).'
}

# ------------------------------------------------------------------ outils
Step 'Outils : Ollama, NSSM, uv'
Refresh-Path
function Ensure-Winget($id, $exe, [switch]$NoMachineScope) {
    if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) {
        $code = 1
        if (-not $NoMachineScope) {
            & { $ErrorActionPreference = 'Continue'; winget install --id $id -e --accept-source-agreements --accept-package-agreements --silent --scope machine 2>$null }
            $code = $LASTEXITCODE
        }
        if ($code -ne 0) { winget install --id $id -e --accept-source-agreements --accept-package-agreements --silent }
        Refresh-Path
    }
}
# Ollama : jamais en portée machine. winget y résout un vieux manifeste 0.1.42 « portable » dont l'ollama.exe
# est en réalité l'archive zip renommée (CreateProcess échoue). L'installeur normal va dans AppData\Local\Programs.
$MinOllama = [version]'0.40.25'
$OllamaExe = Join-Path $UserProfile 'AppData\Local\Programs\Ollama\ollama.exe'
function Test-PeExe($path) {
    if (-not (Test-Path $path)) { return $false }
    $fs = [IO.File]::OpenRead($path); try { $b = New-Object byte[] 2; [void]$fs.Read($b, 0, 2) } finally { $fs.Close() }
    return ($b[0] -eq 0x4D -and $b[1] -eq 0x5A)   # « MZ »
}
$ollamaVersion = $null
if (Test-PeExe $OllamaExe) {
    $ollamaVersion = (& $OllamaExe -v 2>&1 | Out-String) -replace '(?s).*?(\d+\.\d+\.\d+).*', '$1'
}
if (-not $ollamaVersion -or [version]$ollamaVersion -lt $MinOllama) {
    if ((& { $ErrorActionPreference = 'Continue'; winget list --id Ollama.Ollama -e 2>$null } | Out-String) -match '0\.1\.42') {
        winget uninstall --id Ollama.Ollama -e --silent --disable-interactivity | Out-Null
    }
    winget install --id Ollama.Ollama -e --version $MinOllama --accept-source-agreements --accept-package-agreements --silent --disable-interactivity
    if (-not (Test-PeExe $OllamaExe)) {
        winget upgrade --id Ollama.Ollama -e --accept-source-agreements --accept-package-agreements --silent --disable-interactivity
    }
    Refresh-Path
}
Ensure-Winget 'NSSM.NSSM' 'nssm'
Ensure-Winget 'astral-sh.uv' 'uv'

if (-not (Test-PeExe $OllamaExe)) { throw "ollama.exe introuvable ou invalide ($OllamaExe)" }
$ollamaVersion = (& $OllamaExe -v 2>&1 | Out-String) -replace '(?s).*?(\d+\.\d+\.\d+).*', '$1'
if ([version]$ollamaVersion -lt $MinOllama) { throw "Ollama $ollamaVersion < $MinOllama (exigé par gemma4 et Qwen4)" }
Ok "Ollama $ollamaVersion"
$Nssm = (Get-Command nssm -ErrorAction SilentlyContinue).Source
if (-not $Nssm) {
    $Nssm = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages", "$env:ProgramFiles\WinGet\Packages" -Recurse -Filter nssm.exe -ErrorAction SilentlyContinue |
        Where-Object { $_.FullName -like '*win64*' } | Select-Object -First 1 -ExpandProperty FullName
}
if (-not $Nssm) { throw 'nssm.exe introuvable après installation' }
$Uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
if (-not $Uv) { throw 'uv introuvable après installation' }
Ok "ollama : $OllamaExe"
Ok "nssm   : $Nssm"

# L'appli de la barre des tâches d'Ollama lance son propre serveur : deux serveurs = deux fois la VRAM.
Get-Process 'ollama app', 'ollama' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
$startup = Join-Path $UserProfile 'AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup\Ollama.lnk'
if (Test-Path $startup) { Remove-Item $startup -Force; Ok "Démarrage automatique de l'appli Ollama retiré" }
Get-NetFirewallRule -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -like '*ollama*' -and $_.DisplayName -notlike 'Nova*' } |
    ForEach-Object { Disable-NetFirewallRule -Name $_.Name; Warn "Règle pare-feu « $($_.DisplayName) » désactivée (trop large)" }

# Les services tournent en SYSTEM : leurs exécutables ne doivent pas rester là où l'utilisateur, ou un programme
# lancé sans élévation, peut les remplacer (ollama.exe est dans son profil, nssm.exe parfois sous %LOCALAPPDATA%).
# Copies dans Program Files\NovaNode, modifiable par les seuls administrateurs. Une mise à jour d'Ollama demande
# donc de relancer ce script.
$SvcDir = Join-Path $env:ProgramFiles 'NovaNode'
foreach ($svc in 'OllamaService', 'NovaPowerAgent') {
    if (Get-Service $svc -ErrorAction SilentlyContinue) { Stop-Service $svc -Force -ErrorAction SilentlyContinue }
}
$OllamaSvcDir = Join-Path $SvcDir 'ollama'
New-Item -ItemType Directory -Force -Path $OllamaSvcDir | Out-Null
robocopy (Split-Path $OllamaExe) $OllamaSvcDir /MIR /R:2 /W:2 /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "copie d'Ollama vers $OllamaSvcDir échouée (robocopy, code $LASTEXITCODE)" }
$OllamaSvcExe = Join-Path $OllamaSvcDir 'ollama.exe'
if (-not (Test-PeExe $OllamaSvcExe)) { throw "ollama.exe absent de $OllamaSvcDir après la copie" }
$NssmSvc = Join-Path $SvcDir 'nssm.exe'
if (-not (Test-Path $NssmSvc) -or (Get-FileHash $Nssm).Hash -ne (Get-FileHash $NssmSvc).Hash) {
    Copy-Item -LiteralPath $Nssm -Destination $NssmSvc -Force
}
$Nssm = $NssmSvc
Ok "Ollama et NSSM des services : $SvcDir"

# ------------------------------------------------------------------ ancienne installation (« Jarvis »)
# Le PC installé avant le renommage garde le service JarvisPowerAgent sur le même port, son dossier et ses règles de
# pare-feu. Le jeton est repris tel quel : celui de la machine maison (~/.nova/power_token) reste valable.
$OldDataDir = Join-Path $env:ProgramData 'JarvisPowerAgent'
if (Get-Service JarvisPowerAgent -ErrorAction SilentlyContinue) {
    Step 'Ancien service JarvisPowerAgent'
    $ErrorActionPreference = 'Continue'
    & $Nssm stop JarvisPowerAgent confirm 2>$null | Out-Null
    & $Nssm remove JarvisPowerAgent confirm 2>$null | Out-Null
    if (Get-Service JarvisPowerAgent -ErrorAction SilentlyContinue) { sc.exe delete JarvisPowerAgent | Out-Null }
    $ErrorActionPreference = 'Stop'
    Ok 'JarvisPowerAgent arrêté et retiré'
}
$OldToken = Join-Path $OldDataDir 'power_token'
if ((Test-Path $OldToken) -and -not (Test-Path $TokenFile) -and -not $RotateToken) {
    Copy-Item -LiteralPath $OldToken -Destination $TokenFile -Force
    Ok "Jeton repris de $OldDataDir"
}
foreach ($name in 'Jarvis Ollama (Tailscale)', 'Jarvis Power Agent (Tailscale)', 'Jarvis Présence (LAN)') {
    Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
}
if (Test-Path $OldDataDir) {
    Get-Process python -ErrorAction SilentlyContinue | Where-Object { $_.Path -like "$OldDataDir*" } |
        Stop-Process -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $OldDataDir -Recurse -Force -ErrorAction SilentlyContinue
    if (Test-Path $OldDataDir) { Warn "$OldDataDir n'a pas pu être supprimé entièrement" } else { Ok "$OldDataDir supprimé" }
}

function Install-NssmService($name, $exe, $arguments, [hashtable]$envVars, $logDir, $displayName) {
    # PowerShell 5.1 : avec 'Stop', le stderr d'un exe redirigé devient une exception
    # (ex. « nssm stop » d'un service déjà arrêté). Portée locale à la fonction.
    $ErrorActionPreference = 'Continue'
    if (Get-Service $name -ErrorAction SilentlyContinue) {
        & $Nssm stop $name confirm 2>$null | Out-Null
        & $Nssm remove $name confirm | Out-Null
    }
    & $Nssm install $name $exe $arguments | Out-Null
    & $Nssm set $name DisplayName $displayName | Out-Null
    & $Nssm set $name Start SERVICE_AUTO_START | Out-Null
    & $Nssm set $name AppDirectory (Split-Path $exe) | Out-Null
    & $Nssm set $name AppStdout (Join-Path $logDir "$name.log") | Out-Null
    & $Nssm set $name AppStderr (Join-Path $logDir "$name.log") | Out-Null
    & $Nssm set $name AppRotateFiles 1 | Out-Null
    & $Nssm set $name AppRotateBytes 10485760 | Out-Null
    & $Nssm set $name AppExit Default Restart | Out-Null
    & $Nssm set $name AppRestartDelay 5000 | Out-Null
    $pairs = $envVars.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" }
    & $Nssm set $name AppEnvironmentExtra @pairs | Out-Null
    if (Get-Service Tailscale -ErrorAction SilentlyContinue) { & $Nssm set $name DependOnService Tailscale | Out-Null }
    & $Nssm start $name | Out-Null
}

# ------------------------------------------------------------------ service Ollama
Step 'Service OllamaService'
Install-NssmService 'OllamaService' $OllamaSvcExe 'serve' @{
    OLLAMA_HOST            = "${TailscaleIp}:$OllamaPort"
    OLLAMA_MODELS          = $ModelsDir
    OLLAMA_FLASH_ATTENTION = '1'
    OLLAMA_KV_CACHE_TYPE   = 'q8_0'
    OLLAMA_KEEP_ALIVE      = '30m'
    OLLAMA_MAX_LOADED_MODELS = '1'
    # Pas de HIP_VISIBLE_DEVICES : sur le 7800X3D, le périphérique ROCm 0 est l'iGPU (gfx1036), et « 0 » masquait
    # la RX 7900 XT (repli Vulkan). Ollama écarte seul l'iGPU (pas de rocBLAS pour gfx1036, iGPU ignoré par défaut).
} $OllamaLogDir 'Ollama (Nova, RX 7900 XT)'
# La CLI de l'utilisateur doit viser le service, pas 127.0.0.1.
[Environment]::SetEnvironmentVariable('OLLAMA_HOST', "${TailscaleIp}:$OllamaPort", 'Machine')
$env:OLLAMA_HOST = "${TailscaleIp}:$OllamaPort"
$ollamaUrl = "http://${TailscaleIp}:$OllamaPort"
$up = $false
foreach ($i in 1..40) {
    try { Invoke-RestMethod "$ollamaUrl/api/tags" -TimeoutSec 2 | Out-Null; $up = $true; break } catch { Start-Sleep 1 }
}
if ($up) { Ok "Ollama répond sur $ollamaUrl" } else { Warn "Ollama ne répond pas : voir $OllamaLogDir\OllamaService.log" }
$gpuLine = Select-String -Path (Join-Path $OllamaLogDir 'OllamaService.log') -Pattern 'gfx1100|7900|rocm|inference compute' -ErrorAction SilentlyContinue | Select-Object -Last 1
if ($gpuLine) { Ok "GPU : $($gpuLine.Line.Trim())" } else { Warn 'RX 7900 XT pas encore visible dans le journal (normal avant le premier chargement de modèle).' }

# ------------------------------------------------------------------ agent d'alimentation
Step 'Service NovaPowerAgent'
if ($RotateToken -or -not (Test-Path $TokenFile)) {
    $bytes = New-Object byte[] 32
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $token = -join ($bytes | ForEach-Object { $_.ToString('x2') })
    Set-Content -Path $TokenFile -Value $token -NoNewline -Encoding ascii
}
$token = (Get-Content $TokenFile -Raw).Trim()
# SID et non noms : sur un Windows en français, « Administrators » n'existe pas (c'est « Administrateurs »).
icacls $TokenFile /inheritance:r /grant:r '*S-1-5-18:(R)' '*S-1-5-32-544:(F)' | Out-Null
if ($LASTEXITCODE -ne 0) { throw "icacls a échoué sur $TokenFile" }
Ok "Jeton dans $TokenFile (lisible par SYSTEM et les administrateurs seulement)"

$env:UV_PYTHON_INSTALL_DIR = Join-Path $DataDir 'python'
# Sous Windows, uv relie par défaut les fichiers du venv à son cache (liens physiques) : un lien partage l'ACL du
# fichier du cache, que l'utilisateur peut modifier, et ce code tournerait en SYSTEM. De vraies copies héritent
# au contraire de l'ACL de $DataDir.
$env:UV_LINK_MODE = 'copy'
$venv = Join-Path $DataDir 'venv'
# Sinon python.exe du venv est verrouillé par le service en cours et uv échoue (accès refusé) à la réinstallation.
if (Get-Service NovaPowerAgent -ErrorAction SilentlyContinue) {
    Stop-Service NovaPowerAgent -Force -ErrorAction SilentlyContinue
    Get-Process python -ErrorAction SilentlyContinue | Where-Object { $_.Path -like "$venv*" } | Stop-Process -Force -ErrorAction SilentlyContinue
}
& $Uv venv --python 3.12 $venv --allow-existing | Out-Null
& $Uv pip install --python (Join-Path $venv 'Scripts\python.exe') -r (Join-Path $RepoNode 'requirements.txt') | Out-Null
$agentPy = Join-Path $DataDir 'power_agent.py'
Copy-Item (Join-Path $RepoNode 'power_agent.py') $agentPy -Force
# -I : le dossier du script n'entre pas dans sys.path et les variables PYTHON* sont ignorées.
Install-NssmService 'NovaPowerAgent' (Join-Path $venv 'Scripts\python.exe') "-I `"$agentPy`"" @{
    NOVA_TAILSCALE_IP     = $TailscaleIp
    NOVA_POWER_PORT       = "$PowerPort"
    NOVA_POWER_TOKEN_FILE = $TokenFile
    NOVA_OLLAMA_URL       = $ollamaUrl
} $DataDir 'Nova Power Agent'
$agentUp = $false
foreach ($i in 1..20) {
    try { Invoke-RestMethod "http://${TailscaleIp}:$PowerPort/health" -TimeoutSec 2 | Out-Null; $agentUp = $true; break } catch { Start-Sleep 1 }
}
if ($agentUp) { Ok "Agent d'alimentation sur http://${TailscaleIp}:$PowerPort" } else { Warn "Agent muet : voir $DataDir\NovaPowerAgent.log" }

# ------------------------------------------------------------------ pare-feu
Step 'Pare-feu : Tailscale, plus le ping du réseau local'
foreach ($rule in @(@{Name = 'Nova Ollama (Tailscale)'; Port = $OllamaPort }, @{Name = 'Nova Power Agent (Tailscale)'; Port = $PowerPort })) {
    Get-NetFirewallRule -DisplayName $rule.Name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    New-NetFirewallRule -DisplayName $rule.Name -Direction Inbound -Protocol TCP -LocalPort $rule.Port `
        -RemoteAddress $TailscaleCidr -Action Allow -Profile Any | Out-Null
    Ok "$($rule.Name) : TCP $($rule.Port) depuis $TailscaleCidr"
}
# Ping depuis le réseau local seulement : le relais de réveil (machine allumée sur ce LAN) distingue ainsi
# « allumé mais absent de Tailscale » (session fermée après une mise à jour) de « éteint », même quand le pare-feu
# jette le reste sans répondre (profil Public).
Get-NetFirewallRule -DisplayName 'Nova Présence (LAN)' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName 'Nova Présence (LAN)' -Direction Inbound -Protocol ICMPv4 -IcmpType 8 `
    -RemoteAddress LocalSubnet -Action Allow -Profile Any | Out-Null
Ok 'Ping autorisé depuis le réseau local (présence vue du relais)'

# ------------------------------------------------------------------ modèles
if (-not $SkipModels -and $up) {
    Step 'Modèles'
    foreach ($m in $Models) {
        & $OllamaSvcExe pull $m
        if ($LASTEXITCODE -eq 0) { Ok $m } else { Warn "Échec : $m (nom de tag à vérifier sur ollama.com/library)" }
    }
}

# ------------------------------------------------------------------ récapitulatif
Step 'À reporter sur la machine maison'
Write-Host @"

  Assistant de Nova, étape « PC à GPU » (ou config.local.yaml, jamais config.yaml qui est suivi par git) :
    desktop:
      tailscale_ip: "$TailscaleIp"
      wol:
        mac_address: "$MacAddress"

  Jeton de veille (une seule ligne, dans ~/.nova/power_token, chmod 600) :
    $token

  Test depuis la machine maison :
    curl -s http://${TailscaleIp}:$OllamaPort/api/tags
    curl -s -H "Authorization: Bearer <jeton>" http://${TailscaleIp}:$PowerPort/status
"@ -ForegroundColor Cyan
