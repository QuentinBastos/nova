#!/usr/bin/env bash
# Accès à Nova depuis le téléphone (ou tout appareil du réseau Tailscale), en HTTPS, sans rien ouvrir
# sur Internet ni sur le Wi-Fi :
#   https://<machine>.<tailnet>.ts.net:8430/   Nova (appli installable sur le téléphone)
# Même chose que scripts/install.sh --tailscale, sans rien réinstaller : publie seulement l'interface
# (127.0.0.1:8430) sur le tailnet. Ne touche ni aux services ni à la voix.
# Prérequis : Tailscale connecté sur la machine et le téléphone (même compte), MagicDNS et certificats HTTPS
# activés (https://login.tailscale.com/admin/dns). Relançable sans risque.
set -euo pipefail

TS="$(command -v tailscale || echo /Applications/Tailscale.app/Contents/MacOS/Tailscale)"
[[ -x "$TS" ]] || { echo "Tailscale absent : https://tailscale.com/download" >&2; exit 1; }
TS_IP="$("$TS" ip -4 2>/dev/null | head -1)" || true
[[ -n "${TS_IP:-}" ]] || { echo "Tailscale n'est pas connecté : ouvre l'appli Tailscale et connecte-toi." >&2; exit 1; }
DNS="$("$TS" status --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')"
[[ "$DNS" == *.ts.net ]] || { echo "MagicDNS inactif : active-le sur https://login.tailscale.com/admin/dns" >&2; exit 1; }

# Sous Linux, « tailscale serve » demande root, ou d'être l'opérateur de Tailscale (tailscale set --operator).
if ! "$TS" serve --bg --https=8430 http://127.0.0.1:8430 >/dev/null; then
  echo "tailscale serve refusé : sudo tailscale set --operator=\$USER puis relance ce script," >&2
  echo "ou publie à la main : sudo tailscale serve --bg --https=8430 http://127.0.0.1:8430" >&2
  exit 1
fi

cat <<MSG

Nova est joignable depuis tes appareils Tailscale :
  https://$DNS:8430/

Sur le téléphone : ouvre cette adresse, entre le code d'appairage (Réglages > Appareils), puis menu ⋮ >
« Ajouter à l'écran d'accueil » (ou « Installer l'appli »).
MSG
