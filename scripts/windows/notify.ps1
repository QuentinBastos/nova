# Notification de Nova sous Windows, lancée par le backend (backend/oskit.py) avec -File.
# Les textes (titre, message, lien) arrivent UNIQUEMENT par les variables d'environnement NOVA_* : rien n'est
# interprété comme du code. Le XML du toast est construit par l'API DOM (CreateTextNode, SetAttribute) : un titre
# contenant < > & " ' ou $() reste du texte.
#   -Mode toast   : notification du Centre de notifications, au nom de « Nova » avec la planète. Codes de sortie :
#                   0 montrée, 3 notifications de Nova coupées par l'utilisateur (pas de repli), autre : échec.
#   -Mode balloon : repli, bulle de la zone de notification (Windows sans Centre de notifications, WinRT absent).
param(
    [Parameter(Mandatory = $true)][ValidateSet('toast', 'balloon')][string]$Mode
)

if ($Mode -eq 'toast') {
    $ErrorActionPreference = 'Stop'
    try {
        $null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
        $null = [Windows.UI.Notifications.ToastNotification, Windows.UI.Notifications, ContentType = WindowsRuntime]
        $null = [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]
        $notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier([string]$env:NOVA_AUMID)
        $setting = ''
        try { $setting = [string]$notifier.Setting } catch { $setting = '' }
        if ($setting -eq 'DisabledForApplication' -or $setting -eq 'DisabledForUser' -or $setting -eq 'DisabledByGroupPolicy') {
            [Console]::Error.WriteLine("notifications coupees : $setting")
            exit 3
        }
        if ($setting -eq 'DisabledByManifest') { throw 'identite Nova.Studio non reconnue' }
        $xml = [Windows.Data.Xml.Dom.XmlDocument]::new()
        $toast = $xml.CreateElement('toast')
        $null = $xml.AppendChild($toast)
        if ($env:NOVA_URL) {
            $toast.SetAttribute('activationType', 'protocol')
            $toast.SetAttribute('launch', [string]$env:NOVA_URL)
        }
        $visual = $xml.CreateElement('visual')
        $null = $toast.AppendChild($visual)
        $binding = $xml.CreateElement('binding')
        $binding.SetAttribute('template', 'ToastGeneric')
        $null = $visual.AppendChild($binding)
        foreach ($value in @([string]$env:NOVA_TITLE, [string]$env:NOVA_TEXT)) {
            $line = $xml.CreateElement('text')
            $null = $line.AppendChild($xml.CreateTextNode($value))
            $null = $binding.AppendChild($line)
        }
        if ($env:NOVA_ICON_URI) {
            $image = $xml.CreateElement('image')
            $image.SetAttribute('placement', 'appLogoOverride')
            $image.SetAttribute('src', [string]$env:NOVA_ICON_URI)
            $null = $binding.AppendChild($image)
        }
        $audio = $xml.CreateElement('audio')
        if ($env:NOVA_SILENT -eq '1') { $audio.SetAttribute('silent', 'true') }
        else { $audio.SetAttribute('src', 'ms-winsoundevent:Notification.Default') }
        $null = $toast.AppendChild($audio)
        $notifier.Show([Windows.UI.Notifications.ToastNotification]::new($xml))
        exit 0
    } catch {
        [Console]::Error.WriteLine("toast impossible : $($_.Exception.Message)")
        exit 1
    }
}

$ErrorActionPreference = 'Stop'
try {
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    $icon = [System.Drawing.SystemIcons]::Information
    if ($env:NOVA_ICON_PATH -and (Test-Path -LiteralPath $env:NOVA_ICON_PATH)) {
        try {
            $source = New-Object System.Drawing.Bitmap -ArgumentList ([string]$env:NOVA_ICON_PATH)
            $small = New-Object System.Drawing.Bitmap -ArgumentList $source, 32, 32
            $icon = [System.Drawing.Icon]::FromHandle($small.GetHicon())
        } catch { $icon = [System.Drawing.SystemIcons]::Information }
    }
    $text = [string]$env:NOVA_TEXT
    if (-not $text) { $text = ' ' }
    $tray = New-Object System.Windows.Forms.NotifyIcon
    $tray.Icon = $icon
    $tray.Text = 'Nova'
    $tray.Visible = $true
    $tray.ShowBalloonTip(8000, [string]$env:NOVA_TITLE, $text, [System.Windows.Forms.ToolTipIcon]::None)
    Start-Sleep -Seconds 9
    $tray.Dispose()
    exit 0
} catch {
    [Console]::Error.WriteLine("bulle impossible : $($_.Exception.Message)")
    exit 1
}
