#!/usr/bin/env bash
# Accès à Jarvis depuis le téléphone (ou tout appareil du réseau Tailscale), en HTTPS, sans rien ouvrir
# sur Internet ni sur le Wi-Fi :
#   https://<mac>.<tailnet>.ts.net:8430/   Nova (appli installable sur le téléphone)
# La signalisation LiveKit passe par :8443 ; le son (WebRTC) va directement à l'IP Tailscale du Mac.
# Prérequis : Tailscale connecté sur le Mac et le téléphone (même compte), MagicDNS et certificats HTTPS
# activés (https://login.tailscale.com/admin/dns). Relançable sans risque.
set -euo pipefail

TS="$(command -v tailscale || echo /Applications/Tailscale.app/Contents/MacOS/Tailscale)"
[[ -x "$TS" ]] || { echo "Tailscale absent : brew install --cask tailscale-app" >&2; exit 1; }
TS_IP="$("$TS" ip -4 | head -1)" || true
[[ -n "${TS_IP:-}" ]] || { echo "Tailscale n'est pas connecté : ouvre l'appli Tailscale et connecte-toi." >&2; exit 1; }
DNS="$("$TS" status --json | /usr/bin/python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')"
[[ "$DNS" == *.ts.net ]] || { echo "MagicDNS inactif : active-le sur https://login.tailscale.com/admin/dns" >&2; exit 1; }

REPO="$(cd "$(dirname "$0")/.." && pwd)"
DATA="$HOME/.jarvis"; UID_NUM="$(id -u)"
mkdir -p "$DATA"; chmod 700 "$DATA"

# Clés LiveKit robustes (les clés de développement « devkey/secret » ne servent qu'en local pur).
KEYS="$DATA/livekit.keys"
if [[ ! -s "$KEYS" ]]; then
  printf 'API%s %s\n' "$(openssl rand -hex 6)" "$(openssl rand -hex 32)" > "$KEYS"; chmod 600 "$KEYS"
fi
read -r LK_KEY LK_SECRET < "$KEYS"

cat > "$DATA/livekit.yaml" <<YAML
# Écrit par scripts/remote_access.sh
port: 7880
bind_addresses: ["127.0.0.1"]
rtc:
  tcp_port: 7881
  port_range_start: 50000
  port_range_end: 50200
  use_external_ip: false
  node_ip: $TS_IP
  ips:
    includes: ["127.0.0.0/8", "100.64.0.0/10"]
keys:
  $LK_KEY: $LK_SECRET
logging:
  level: info
YAML
chmod 600 "$DATA/livekit.yaml"

# Le serveur LiveKit lit ce fichier ; l'interface et l'agent vocal prennent les mêmes clés.
/usr/bin/sed -i '' "s|<string>--dev</string>.*</array>|<string>--config</string><string>$DATA/livekit.yaml</string></array>|" \
  "$HOME/Library/LaunchAgents/com.jarvis.livekit.plist"
set_env() {  # fichier, clé, valeur
  touch "$1"; /usr/bin/sed -i '' "/^$2=/d" "$1"; echo "$2=$3" >> "$1"
}
for f in "$REPO/livekit_app/.env.local" "$REPO/voice_agent/.env"; do
  set_env "$f" LIVEKIT_URL ws://127.0.0.1:7880
  set_env "$f" LIVEKIT_API_KEY "$LK_KEY"
  set_env "$f" LIVEKIT_API_SECRET "$LK_SECRET"
  chmod 600 "$f"
done

for label in com.jarvis.livekit com.jarvis.ui com.jarvis.voice; do
  launchctl bootout "gui/$UID_NUM/$label" 2>/dev/null || true
  for _ in $(seq 1 20); do launchctl print "gui/$UID_NUM/$label" >/dev/null 2>&1 || break; sleep 0.5; done
  launchctl bootstrap "gui/$UID_NUM" "$HOME/Library/LaunchAgents/$label.plist"
done

"$TS" serve --bg --https=8430 http://127.0.0.1:8430 >/dev/null
"$TS" serve --bg --https=8443 http://127.0.0.1:7880 >/dev/null
"$TS" serve --https=10000 off >/dev/null 2>&1 || true  # ancienne place d'Open WebUI

cat <<MSG

Jarvis est joignable depuis tes appareils Tailscale :
  Orbe        https://$DNS:8430/

Sur le téléphone : ouvre l'adresse de l'orbe dans Chrome, menu ⋮ > « Ajouter à l'écran d'accueil »
(ou « Installer l'appli »), puis autorise le micro au premier appel.
MSG
