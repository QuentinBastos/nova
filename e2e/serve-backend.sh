#!/usr/bin/env bash
# Backend jetable des tests de bout en bout : données vides dans un dossier temporaire, aucun connecteur, aucun
# dépôt de tickets, port à part (E2E_API_PORT, 8520 par défaut). Jamais les données ni le port du vrai Nova.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
root="$(dirname "$here")"
port="${E2E_API_PORT:-8520}"
ui_port="${E2E_UI_PORT:-8530}"
dir="${E2E_DIR:-$here/.data}"

rm -rf "$dir"
mkdir -p "$dir/data" "$dir/memoire" "$dir/disque"

cat > "$dir/defaults.yaml" <<EOF
data_dir: $dir/data
memory_dir: $dir/memoire
work:
  github_repo: ''
server:
  port: $port
  ui_url: http://127.0.0.1:$ui_port/
desktop:
  power_token_file: $dir/power_token
EOF

# Assistant de premier lancement déjà passé (sinon le Studio l'affiche au lieu des vues).
cat > "$dir/local.yaml" <<EOF
user:
  name: 'Léa'
mac:
  # Aucune IA locale joignable : le test ne dépend jamais d'un modèle (ni de celui de la machine qui le lance).
  base_url: http://127.0.0.1:9
router:
  default_mode: mac_only
  auto_task_routing: false
# Aucune IA de code non plus : jamais le Claude Code, Codex ou Antigravity (ni le compte) de la machine qui lance
# les tests. Chemins absents : chaque moteur se dit indisponible.
claude:
  binary: $dir/absent/claude
  config_dir: $dir/claude
codex:
  enabled: false
  binary: $dir/absent/codex
antigravity:
  enabled: false
  binary: $dir/absent/agy
gemini:
  enabled: false
desktop:
  tailscale_ip: ''
work:
  github_repo: ''
EOF

echo 'servers: {}' > "$dir/mcp.yaml"

# Chemin réduit et dossier personnel à part : une IA de code installée sur la machine (claude, codex, agy, cherchés
# aussi dans ~/.local/bin et Homebrew) n'est jamais trouvée, et rien n'est lu ni écrit dans le vrai ~/.nova.
export PATH="/usr/bin:/bin:/usr/sbin:/sbin"
export HOME="$dir/home"
mkdir -p "$HOME"
# À l'heure du navigateur des tests (timezoneId) : la CI tourne en UTC, et de minuit à 1 h ou 2 h à Paris son Nova en
# était encore à la veille. « En retard » et « demain » s'y décalaient d'un jour.
export TZ=Europe/Paris
# Jamais de mise à jour ni de relance des services depuis ce Nova de test : il tourne dans le vrai dépôt.
export NOVA_UPDATES_OFF=1 NOVA_UPDATE_NO_RESTART=1
export NOVA_CONFIG_DEFAULTS="$dir/defaults.yaml" NOVA_CONFIG_LOCAL="$dir/local.yaml" NOVA_MCP_CONFIG="$dir/mcp.yaml"
cd "$root"
exec "$root/.venv/bin/python" -m uvicorn backend.main:app --host 127.0.0.1 --port "$port"
