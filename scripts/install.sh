#!/usr/bin/env bash
# Installation de Nova sur la machine maison (macOS ou Linux), en une ligne :
#
#   curl -fsSL https://raw.githubusercontent.com/QuentinBastos/nova/main/scripts/install.sh | bash
#
# ou depuis un dépôt cloné :  ./scripts/install.sh [options]
#
# Options :
#   --dir DOSSIER    où cloner Nova (défaut : ~/nova) quand le script est lancé hors d'un dépôt
#   --ollama         installe aussi Ollama (IA locale) et télécharge le modèle conseillé pour la machine
#   --model NOM      modèle Ollama à télécharger (sinon celui conseillé selon la RAM / VRAM)
#   --tailscale      publie l'interface sur le tailnet (tailscale serve, HTTPS) pour le téléphone
#   --no-open        n'ouvre pas le navigateur à la fin
#   --no-service     n'enregistre pas les services (lancement à la main)
#
# Ce que fait le script, sans sudo (sauf l'installateur officiel d'Ollama sous Linux) :
#   uv (Python), Node.js 24 (dans ~/.local/share/nova/node si absent ou trop ancien), dépendances Python,
#   construction de l'interface, services (launchd sur macOS, systemd utilisateur sous Linux), puis ouverture de
#   l'assistant de premier lancement sur http://127.0.0.1:8430.
# Relançable sans risque : il met à jour ce qui existe.
# « A && ok || warn » : ok() ne peut pas échouer, la forme courte est voulue.
# shellcheck disable=SC2015
set -euo pipefail

REPO_URL="${NOVA_REPO:-https://github.com/QuentinBastos/nova.git}"
TARGET_DIR="${NOVA_DIR:-$HOME/nova}"
WITH_OLLAMA=0; MODEL=""; WITH_TAILSCALE=0; OPEN=1; SERVICES=1
NODE_MAJOR=24
PNPM="pnpm@9.15.9"
UI_PORT=8430; API_PORT=8420

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dir) TARGET_DIR="$2"; shift ;;
    --ollama) WITH_OLLAMA=1 ;;
    --model) MODEL="$2"; WITH_OLLAMA=1; shift ;;
    --tailscale) WITH_TAILSCALE=1 ;;
    --no-open) OPEN=0 ;;
    --no-service) SERVICES=0 ;;
    -h|--help) sed -n '2,22p' "${BASH_SOURCE[0]:-/dev/null}" 2>/dev/null || true; exit 0 ;;
    *) echo "Option inconnue : $1" >&2; exit 2 ;;
  esac
  shift
done

step() { printf '\n\033[1;35m▸ %s\033[0m\n' "$*"; }
ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
die()  { printf '\n\033[31m✗ %s\033[0m\n' "$*" >&2; exit 1; }

OS="$(uname -s)"
case "$OS" in
  Darwin) OS=macos ;;
  Linux) OS=linux ;;
  *) die "Système non pris en charge ($OS). Sous Windows : scripts/install.ps1." ;;
esac
ARCH="$(uname -m)"
case "$ARCH" in
  x86_64|amd64) NODE_ARCH=x64 ;;
  arm64|aarch64) NODE_ARCH=arm64 ;;
  *) die "Processeur non pris en charge ($ARCH)" ;;
esac

export PATH="$HOME/.local/bin:$HOME/.local/share/nova/node/bin:$PATH"
[[ "$OS" == macos ]] && export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

# ---------------------------------------------------------------- dépôt
step "Dépôt Nova"
SCRIPT_DIR=""
if [[ -n "${BASH_SOURCE[0]:-}" && -f "${BASH_SOURCE[0]}" ]]; then
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi
if [[ -n "$SCRIPT_DIR" && -f "$SCRIPT_DIR/../backend/main.py" ]]; then
  REPO="$(cd "$SCRIPT_DIR/.." && pwd)"
  ok "dépôt local : $REPO"
else
  command -v git >/dev/null || die "git est requis (macOS : xcode-select --install ; Linux : paquet git)"
  if [[ -d "$TARGET_DIR/.git" ]]; then
    git -C "$TARGET_DIR" pull --ff-only || warn "mise à jour du dépôt impossible, on garde la version présente"
  else
    git clone --depth 1 "$REPO_URL" "$TARGET_DIR"
  fi
  REPO="$(cd "$TARGET_DIR" && pwd)"
  ok "cloné dans $REPO"
fi
if [[ "$OS" == macos ]]; then
  case "$REPO" in
    "$HOME/Desktop"*|"$HOME/Documents"*|"$HOME/Downloads"*)
      die "Le dépôt est dans un dossier protégé par macOS ($REPO) : un service y reste bloqué. Déplace-le (ex. ~/nova)." ;;
  esac
fi
cd "$REPO"

# ---------------------------------------------------------------- outils
step "Outils : curl, uv, Node.js $NODE_MAJOR"
command -v curl >/dev/null || die "curl est requis"
if ! command -v uv >/dev/null; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi
command -v uv >/dev/null || die "uv introuvable après installation"
ok "uv $(uv --version | awk '{print $2}')"

node_ok() { command -v node >/dev/null && [[ "$(node -p 'process.versions.node.split(".")[0]')" -ge 20 ]]; }
if ! node_ok; then
  NODE_HOME="$HOME/.local/share/nova/node"
  PLATFORM=$([[ "$OS" == macos ]] && echo darwin || echo linux)
  EXT=$([[ "$OS" == macos ]] && echo tar.gz || echo tar.xz)
  BASE="https://nodejs.org/dist/latest-v${NODE_MAJOR}.x"
  FILE="$(curl -fsSL "$BASE/SHASUMS256.txt" | awk -v f="-$PLATFORM-$NODE_ARCH.$EXT" '$2 ~ f"$" {print $2; exit}')"
  [[ -n "$FILE" ]] || die "Node.js $NODE_MAJOR introuvable pour $PLATFORM-$NODE_ARCH"
  SUM="$(curl -fsSL "$BASE/SHASUMS256.txt" | awk -v f="$FILE" '$2 == f {print $1}')"
  TMP="$(mktemp -d)"
  curl -fL --progress-bar -o "$TMP/$FILE" "$BASE/$FILE"
  if command -v sha256sum >/dev/null; then GOT="$(sha256sum "$TMP/$FILE" | awk '{print $1}')"; else GOT="$(shasum -a 256 "$TMP/$FILE" | awk '{print $1}')"; fi
  [[ "$GOT" == "$SUM" ]] || die "Somme de contrôle de Node.js incorrecte"
  rm -rf "$NODE_HOME"; mkdir -p "$NODE_HOME"
  tar -xf "$TMP/$FILE" -C "$NODE_HOME" --strip-components 1
  rm -rf "$TMP"
  export PATH="$NODE_HOME/bin:$PATH"
fi
node_ok || die "Node.js 20 ou plus requis"
NODE_BIN="$(command -v node)"
ok "node $(node --version) ($NODE_BIN)"
command -v gh >/dev/null && ok "gh (tickets GitHub)" || warn "gh absent : facultatif, seulement pour les tickets GitHub (https://cli.github.com)"
command -v claude >/dev/null && ok "claude (Claude Code)" || warn "claude absent : facultatif, pour l'IA cloud (voir docs/ia-locale.md)"
if [[ "$OS" == linux ]]; then
  # Facultatifs mais conseillés : bac à sable du shell en lecture seule, notifications sur la machine.
  PKG=""
  if command -v apt-get >/dev/null; then PKG="sudo apt-get install -y"; BW=bubblewrap; NS=libnotify-bin
  elif command -v dnf >/dev/null; then PKG="sudo dnf install -y"; BW=bubblewrap; NS=libnotify
  elif command -v pacman >/dev/null; then PKG="sudo pacman -S --needed"; BW=bubblewrap; NS=libnotify
  elif command -v zypper >/dev/null; then PKG="sudo zypper install -y"; BW=bubblewrap; NS=libnotify-tools
  fi
  command -v bwrap >/dev/null && ok "bubblewrap (bac à sable du shell)" \
    || warn "bubblewrap absent : les commandes de lecture tourneront sans bac à sable${PKG:+ (installe-le : $PKG $BW)}"
  command -v notify-send >/dev/null && ok "notify-send (notifications)" \
    || warn "notify-send absent : pas de notification sur cette machine${PKG:+ ($PKG $NS)}"
fi

# ---------------------------------------------------------------- Python
step "Environnement Python (uv, Python 3.12)"
uv sync --frozen 2>/dev/null || uv sync
ok ".venv prêt"
mkdir -p "$HOME/.jarvis" "$HOME/JarvisMemory"
chmod 700 "$HOME/.jarvis"

# ---------------------------------------------------------------- interface
step "Construction de l'interface"
cd "$REPO/livekit_app"
[[ -f .env.local ]] || printf 'LIVEKIT_URL=ws://127.0.0.1:7880\nLIVEKIT_API_KEY=devkey\nLIVEKIT_API_SECRET=secret\nAGENT_NAME=\n' > .env.local
npx --yes "$PNPM" install --frozen-lockfile
npx --yes "$PNPM" build
ok "livekit_app/.next"
cd "$REPO"

# ---------------------------------------------------------------- Ollama (facultatif)
if [[ $WITH_OLLAMA == 1 ]]; then
  step "Ollama (IA locale)"
  if ! command -v ollama >/dev/null; then
    if [[ "$OS" == macos ]]; then
      command -v brew >/dev/null || die "Homebrew requis pour Ollama sur macOS (https://brew.sh), ou installe Ollama.app depuis ollama.com"
      brew install ollama
    else
      warn "L'installateur officiel d'Ollama demande sudo (service système ollama)"
      curl -fsSL https://ollama.com/install.sh | sh
    fi
  fi
  ok "ollama $(ollama --version 2>/dev/null | awk '{print $NF}')"
fi

# ---------------------------------------------------------------- services
LOGS="$HOME/.jarvis/logs"; mkdir -p "$LOGS"
PY="$REPO/.venv/bin/python"
NEXT="$REPO/livekit_app/node_modules/next/dist/bin/next"
SVC_PATH="$HOME/.local/bin:$(dirname "$NODE_BIN"):/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"

if [[ $SERVICES == 1 && "$OS" == macos ]]; then
  step "Services launchd (com.jarvis.agent, com.jarvis.ui)"
  AGENTS="$HOME/Library/LaunchAgents"; mkdir -p "$AGENTS"; UIDN="$(id -u)"
  plist() {  # label, dossier, journal, variables (k=v;…), programme et arguments…
    local label=$1 dir=$2 log=$3 envs=$4; shift 4
    local args="" env=""
    for a in "$@"; do args+="<string>$a</string>"; done
    IFS=';' read -ra kv <<< "$envs"
    for pair in "${kv[@]}"; do [[ -n "$pair" ]] && env+="<key>${pair%%=*}</key><string>${pair#*=}</string>"; done
    cat > "$AGENTS/$label.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$label</string>
  <key>WorkingDirectory</key><string>$dir</string>
  <key>ProgramArguments</key><array>$args</array>
  <key>EnvironmentVariables</key><dict><key>PATH</key><string>$SVC_PATH</string>$env</dict>
  <key>RunAtLoad</key><true/><key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>5</integer>
  <key>StandardOutPath</key><string>$LOGS/$log.log</string>
  <key>StandardErrorPath</key><string>$LOGS/$log.log</string>
</dict></plist>
PLIST
    launchctl bootout "gui/$UIDN/$label" 2>/dev/null || true
    for _ in $(seq 1 20); do launchctl print "gui/$UIDN/$label" >/dev/null 2>&1 || break; sleep 0.5; done
    launchctl bootstrap "gui/$UIDN" "$AGENTS/$label.plist"
  }
  plist com.jarvis.agent "$REPO" backend "PYTHONUNBUFFERED=1" \
    "$PY" -m uvicorn backend.main:app --host 127.0.0.1 --port "$API_PORT" --no-access-log
  plist com.jarvis.ui "$REPO/livekit_app" ui "NOVA_UI_HOST=127.0.0.1" \
    "$NODE_BIN" "$NEXT" start -H 127.0.0.1 -p "$UI_PORT"
  ok "journaux : $LOGS"
elif [[ $SERVICES == 1 && "$OS" == linux ]]; then
  step "Services systemd utilisateur (nova-agent, nova-ui)"
  if command -v systemctl >/dev/null && systemctl --user show-environment >/dev/null 2>&1; then
    UNITS="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"; mkdir -p "$UNITS"
    cat > "$UNITS/nova-agent.service" <<UNIT
[Unit]
Description=Nova : backend (API, agent)
After=network-online.target

[Service]
WorkingDirectory=$REPO
Environment=PATH=$SVC_PATH
Environment=PYTHONUNBUFFERED=1
ExecStart=$PY -m uvicorn backend.main:app --host 127.0.0.1 --port $API_PORT --no-access-log
Restart=always
RestartSec=3
StandardOutput=append:$LOGS/backend.log
StandardError=append:$LOGS/backend.log

[Install]
WantedBy=default.target
UNIT
    cat > "$UNITS/nova-ui.service" <<UNIT
[Unit]
Description=Nova : interface (Studio, appli web installable)
After=nova-agent.service

[Service]
WorkingDirectory=$REPO/livekit_app
Environment=PATH=$SVC_PATH
Environment=NOVA_UI_HOST=127.0.0.1
ExecStart=$NODE_BIN $NEXT start -H 127.0.0.1 -p $UI_PORT
Restart=always
RestartSec=3
StandardOutput=append:$LOGS/ui.log
StandardError=append:$LOGS/ui.log

[Install]
WantedBy=default.target
UNIT
    systemctl --user daemon-reload
    systemctl --user enable nova-agent.service nova-ui.service >/dev/null
    systemctl --user restart nova-agent.service nova-ui.service
    ok "services actifs (journaux : $LOGS)"
    if command -v loginctl >/dev/null && [[ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null)" != "yes" ]]; then
      warn "Pour que Nova tourne sans session ouverte : loginctl enable-linger $USER"
    fi
  else
    warn "systemd utilisateur indisponible (WSL, conteneur ?) : lance Nova à la main :"
    echo "    cd $REPO && $PY -m uvicorn backend.main:app --host 127.0.0.1 --port $API_PORT &"
    echo "    cd $REPO/livekit_app && NOVA_UI_HOST=127.0.0.1 $NODE_BIN $NEXT start -H 127.0.0.1 -p $UI_PORT &"
    SERVICES=0
  fi
fi

# ---------------------------------------------------------------- démarrage
if [[ $SERVICES == 1 ]]; then
  step "Démarrage"
  for _ in $(seq 1 60); do curl -sf -o /dev/null "http://127.0.0.1:$API_PORT/api/health" && break; sleep 1; done
  curl -sf -o /dev/null "http://127.0.0.1:$API_PORT/api/health" && ok "backend prêt" || warn "le backend ne répond pas encore : $LOGS/backend.log"
  for _ in $(seq 1 60); do curl -sf -o /dev/null "http://127.0.0.1:$UI_PORT/" && break; sleep 1; done
  curl -sf -o /dev/null "http://127.0.0.1:$UI_PORT/" && ok "interface prête" || warn "l'interface ne répond pas encore : $LOGS/ui.log"
fi

if [[ $WITH_OLLAMA == 1 ]]; then
  step "Modèle local"
  if [[ -z "$MODEL" ]]; then
    MODEL="$("$PY" -m backend.hardware --model 2>/dev/null || echo gemma4:12b)"
  fi
  if [[ -n "$MODEL" && "$MODEL" != "none" ]]; then
    ollama pull "$MODEL" && ok "$MODEL" || warn "téléchargement de $MODEL impossible (Ollama démarré ?)"
    ollama pull bge-m3 >/dev/null 2>&1 && ok "bge-m3 (recherche dans la mémoire)" || warn "bge-m3 non téléchargé"
  else
    warn "Pas assez de mémoire pour un modèle local confortable : choisis l'IA cloud dans l'assistant"
  fi
fi

if [[ $WITH_TAILSCALE == 1 ]]; then
  step "Accès depuis le téléphone (Tailscale)"
  TS="$(command -v tailscale || true)"
  [[ -z "$TS" && -x /Applications/Tailscale.app/Contents/MacOS/Tailscale ]] && TS=/Applications/Tailscale.app/Contents/MacOS/Tailscale
  if [[ -n "$TS" ]] && "$TS" status >/dev/null 2>&1; then
    "$TS" serve --bg --https="$UI_PORT" "http://127.0.0.1:$UI_PORT" >/dev/null && ok "interface publiée sur le tailnet"
  else
    warn "Tailscale absent ou déconnecté : https://tailscale.com/download, puis relance avec --tailscale"
  fi
fi

URL="http://127.0.0.1:$UI_PORT/"
if [[ $OPEN == 1 && $SERVICES == 1 ]]; then
  if [[ "$OS" == macos ]]; then open "$URL" || true
  elif [[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]] && command -v xdg-open >/dev/null; then xdg-open "$URL" >/dev/null 2>&1 || true
  fi
fi

cat <<MSG

$(printf '\033[1;32m')Nova est installée.$(printf '\033[0m')
  Sur cette machine : $URL  (l'assistant de premier lancement s'ouvre)
  Téléphone et autres appareils : installe Tailscale des deux côtés, relance ce script avec --tailscale, puis
  ouvre https://<nom-de-la-machine>.<tailnet>.ts.net:$UI_PORT/ et entre le code d'appairage
  (Réglages > Appareils, ou : cd $REPO && $PY -m backend.devices code).
  Guide complet : $REPO/README.md
MSG
