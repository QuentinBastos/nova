#!/usr/bin/env bash
# Installation complète de Nova sur macOS (Apple Silicon) : voix, app de la barre des menus Nova.app.
# Installation générique (macOS, Linux) : scripts/install.sh.
#   ./scripts/install_mac.sh              installation complète
#   ./scripts/install_mac.sh --no-voice   sans faster-whisper / kokoro
#   ./scripts/install_mac.sh --no-models  sans téléchargement des modèles Ollama
#   ./scripts/install_mac.sh --app-only   recompile seulement Nova.app (barre des menus)
# « A && ok || warn » : ok() ne peut pas échouer, la forme courte est voulue.
# shellcheck disable=SC2015
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_DIR="$HOME/Applications/Nova.app"
AGENTS="$HOME/Library/LaunchAgents"
LOGS="$HOME/Library/Logs/Nova"
DATA="$HOME/.nova"
UID_NUM="$(id -u)"
WITH_VOICE=1; WITH_MODELS=1; APP_ONLY=0
for arg in "$@"; do
  case "$arg" in
    --no-voice) WITH_VOICE=0 ;;
    --no-models) WITH_MODELS=0 ;;
    --app-only) APP_ONLY=1 ;;
    *) echo "Option inconnue : $arg" >&2; exit 2 ;;
  esac
done

step() { printf '\n\033[1;35m▸ %s\033[0m\n' "$*"; }
ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
# /usr/bin/swiftc existe toujours : c'est un relais de xcrun, présent même sans Outils Xcode (il ouvrirait alors la
# fenêtre d'installation de macOS). On vérifie le vrai compilateur, sans rien déclencher.
swift_ok() { xcode-select -p >/dev/null 2>&1 && xcrun --find swiftc >/dev/null 2>&1; }
# uv sync --frozen : installe exactement le uv.lock du dépôt sans le réécrire (un uv.lock modifié hors de git
# bloquerait toutes les mises à jour). Repli sur uv sync, qui peut le réécrire, seulement si --frozen échoue.
uv_sync() {
  uv sync --frozen "$@" && return 0
  warn "uv sync --frozen a échoué ($PWD) : nouvel essai avec uv sync, qui peut réécrire uv.lock (git checkout -- uv.lock le remet)"
  uv sync "$@"
}

reload_agent() { # $1 = label
  launchctl bootout "gui/$UID_NUM/$1" 2>/dev/null || true
  # bootout est asynchrone : on attend que le service ait vraiment disparu avant de le recharger.
  for _ in $(seq 1 20); do launchctl print "gui/$UID_NUM/$1" >/dev/null 2>&1 || break; sleep 0.5; done
  # Un passage précédent (nova_power.sh off, interrupteur de Nova.app) a pu désactiver le service : bootstrap
  # échouerait. La fin du script remet les serveurs en veille (nova_power.sh off all).
  launchctl enable "gui/$UID_NUM/$1" 2>/dev/null || true
  for _ in 1 2 3; do launchctl bootstrap "gui/$UID_NUM" "$AGENTS/$1.plist" 2>/dev/null && return 0; sleep 1; done
  launchctl bootstrap "gui/$UID_NUM" "$AGENTS/$1.plist"
}

build_app() {
  step "Compilation de Nova.app"
  local build; build="$(mktemp -d)"
  swiftc -parse-as-library -O "$REPO/macos_app/NovaApp.swift" \
    -framework Cocoa -framework Carbon -framework UserNotifications -o "$build/Nova" 2> >(grep -v DVTFilePath >&2)
  # Signature : sans elle, macOS refuse la demande d'accès au micro (TCC). Identité stable si elle est là
  # (scripts/mac_signing_identity.sh), sinon ad hoc : celle-ci change à chaque compilation et le micro est redemandé.
  # Identité présente mais inutilisable : arrêt avant de toucher à l'app en place.
  local sign rc=0
  sign="$(bash "$REPO/scripts/mac_signing_identity.sh" --hash)" || rc=$?
  case $rc in
    0) ;;
    2) rm -rf "$build"
       echo "Identité de signature inutilisable : $REPO/scripts/mac_signing_identity.sh --check" >&2
       return 1 ;;
    *) sign="-" ;;
  esac
  # Nova.app relancée juste après (login_item) : elle ne ferme pas la fenêtre du Studio ouverte, celle qui suit
  # peut-être une mise à jour (update.sh). Au démarrage de session, sans ce marqueur, elle ferme les orphelines.
  touch "$DATA/app-relaunch"
  # Fermée par le chemin de son exécutable, pas par son nom : pkill -x Nova fermerait aussi, sans lui laisser
  # enregistrer, toute autre app nommée Nova (l'éditeur de Panic, par exemple).
  pkill -f "^$APP_DIR/Contents/MacOS/Nova" 2>/dev/null || true
  rm -rf "$APP_DIR"
  mkdir -p "$APP_DIR/Contents/MacOS" "$APP_DIR/Contents/Resources"
  cp "$build/Nova" "$APP_DIR/Contents/MacOS/Nova"
  cp "$REPO/macos_app/Info.plist" "$APP_DIR/Contents/Info.plist"
  # Icône de l'app et icônes de la barre des menus (régénérées par brand/build_icons.sh)
  cp "$REPO/macos_app/AppIcon.icns" "$REPO"/macos_app/Menubar*Template*.png "$APP_DIR/Contents/Resources/"
  # Empreinte des sources compilées : update.sh et install.sh la comparent à l'arbre courant (app à recompiler ?).
  # Pas d'empreinte si macos_app/ a des modifications non commitées : l'app ne correspond pas à HEAD, elle sera
  # recompilée à la mise à jour suivante.
  local tree=""
  if [[ -z "$(git -C "$REPO" status --porcelain -- macos_app 2>/dev/null)" ]]; then
    tree="$(git -C "$REPO" rev-parse HEAD:macos_app 2>/dev/null || true)"
  fi
  if [[ -n "$tree" ]]; then printf '%s\n' "$tree" > "$APP_DIR/Contents/Resources/source-tree"; fi
  # Identité de signature (« - » : ad hoc) : update.sh recompile l'app quand elle change.
  printf '%s\n' "$sign" > "$APP_DIR/Contents/Resources/signature"
  codesign --force --deep --sign "$sign" "$APP_DIR"
  rm -rf "$build"
  ok "$APP_DIR"
}

login_item() {  # ouvre Nova.app à la connexion (étiquette com.nova.app gardée : services et permissions)
  cat > "$AGENTS/com.nova.app.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.nova.app</string>
  <key>ProgramArguments</key><array><string>/usr/bin/open</string><string>-g</string><string>$APP_DIR</string></array>
  <key>RunAtLoad</key><true/>
</dict></plist>
PLIST
  reload_agent com.nova.app || open "$APP_DIR"
  ok "com.nova.app (ouvre Nova.app à la connexion)"
}

case "$REPO" in
  "$HOME/Desktop"*|"$HOME/Documents"*|"$HOME/Downloads"*)
    echo "Le dépôt est dans un dossier protégé par macOS ($REPO)." >&2
    echo "Un service launchd y reste bloqué sur une autorisation invisible : déplace-le, ex. ~/Developer/nova." >&2
    exit 1 ;;
esac

mkdir -p "$AGENTS" "$LOGS" "$DATA" "$HOME/NovaMemory" "$HOME/Applications"
chmod 700 "$DATA"

if [[ $APP_ONLY == 1 ]]; then
  swift_ok || { echo "Outils Xcode requis : xcode-select --install" >&2; exit 1; }
  build_app; login_item; exit 0
fi

step "Prérequis"
[[ "$(uname -m)" == "arm64" ]] || warn "Mac non Apple Silicon : non testé"
command -v brew >/dev/null || { echo "Homebrew requis : https://brew.sh" >&2; exit 1; }
command -v uv   >/dev/null || brew install uv
command -v node >/dev/null || brew install node
swift_ok || { echo "Outils Xcode requis : xcode-select --install" >&2; exit 1; }
command -v claude >/dev/null || [[ -x "$HOME/.local/bin/claude" ]] || warn "CLI claude absente : le mode Claude Code sera indisponible"
[[ -d /Applications/Tailscale.app ]] || command -v tailscale >/dev/null || warn "Tailscale absent : brew install --cask tailscale (pour le téléphone et un éventuel PC à GPU)"
ok "brew, uv, node, swiftc"
# PATH des services : le dossier de node (nvm, fnm, volta, Homebrew) et /usr/local/bin (Mac Intel), comme install.sh.
NODE_BIN="$(command -v node)"
SVC_PATH="$HOME/.local/bin:$(dirname "$NODE_BIN"):/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
# Lecteurs de documents (PDF, scans) : facultatifs, Nova dit seulement qu'elle ne peut pas les lire sans eux.
if command -v pdftotext >/dev/null && command -v pdftoppm >/dev/null && command -v tesseract >/dev/null \
  && tesseract --list-langs 2>/dev/null | grep -x fra >/dev/null; then
  ok "poppler et tesseract (lecture des PDF et des scans)"
else
  ok "lecteurs de documents : brew install poppler tesseract tesseract-lang (toutes les langues de Tesseract, plusieurs centaines de Mo)"
  brew install poppler tesseract tesseract-lang && ok "poppler et tesseract (lecture des PDF et des scans)" \
    || warn "poppler et tesseract non installés : les PDF et les scans resteront illisibles (brew install poppler tesseract tesseract-lang)"
fi

step "Ollama (service launchd avec flash attention + cache KV q8_0)"
if [[ -d /Applications/Ollama.app ]]; then
  # App officielle : elle lit l'environnement de launchd ; un agent le repose à chaque ouverture de session.
  cat > "$AGENTS/com.nova.ollama-env.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.nova.ollama-env</string>
  <key>ProgramArguments</key><array><string>/bin/sh</string><string>-c</string>
    <string>launchctl setenv OLLAMA_FLASH_ATTENTION 1; launchctl setenv OLLAMA_KV_CACHE_TYPE q8_0; launchctl setenv OLLAMA_KEEP_ALIVE 10m</string></array>
  <key>RunAtLoad</key><true/>
</dict></plist>
PLIST
  reload_agent com.nova.ollama-env
  osascript -e 'quit app "Ollama"' 2>/dev/null || true; sleep 2; open -a Ollama
  ok "Ollama.app relancée avec les variables"
else
  command -v ollama >/dev/null || brew install ollama
  if brew services list 2>/dev/null | grep -E '^ollama[[:space:]]+started' >/dev/null; then
    brew services stop ollama >/dev/null 2>&1 || true   # un seul serveur sur le port 11434
    warn "service Homebrew « ollama » arrêté : com.nova.ollama le remplace"
  fi
  OLLAMA_BIN="$(command -v ollama)"
  cat > "$AGENTS/com.nova.ollama.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.nova.ollama</string>
  <key>ProgramArguments</key><array><string>$OLLAMA_BIN</string><string>serve</string></array>
  <key>EnvironmentVariables</key><dict>
    <key>OLLAMA_HOST</key><string>127.0.0.1:11434</string>
    <key>OLLAMA_FLASH_ATTENTION</key><string>1</string>
    <key>OLLAMA_KV_CACHE_TYPE</key><string>q8_0</string>
    <key>OLLAMA_KEEP_ALIVE</key><string>10m</string>
    <key>OLLAMA_MAX_LOADED_MODELS</key><string>2</string>
  </dict>
  <key>RunAtLoad</key><false/><key>KeepAlive</key><true/>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>$LOGS/ollama.log</string>
  <key>StandardErrorPath</key><string>$LOGS/ollama.log</string>
</dict></plist>
PLIST
  reload_agent com.nova.ollama
  ok "Service com.nova.ollama ($OLLAMA_BIN)"
fi
for _ in $(seq 1 30); do curl -sf http://127.0.0.1:11434/api/tags >/dev/null && break; sleep 1; done
curl -sf http://127.0.0.1:11434/api/tags >/dev/null && ok "Ollama répond" || warn "Ollama ne répond pas encore"

step "Environnement Python (uv, Python 3.12)"
cd "$REPO"
if [[ $WITH_VOICE == 1 ]]; then uv_sync --extra voice; else uv_sync; fi
ok ".venv prêt"

if [[ $WITH_MODELS == 1 ]]; then
  step "Modèles Ollama du Mac"
  # Celui de la configuration si l'assistant a déjà tourné, sinon celui conseillé pour ce Mac (comme install.sh).
  MODEL="$(.venv/bin/python -c 'from backend.config import LOCAL_CONFIG_PATH, settings
print(settings.mac.model if LOCAL_CONFIG_PATH.is_file() else "")' 2>/dev/null || true)"
  [[ -n "$MODEL" ]] || MODEL="$(.venv/bin/python -m backend.hardware --model 2>/dev/null || echo gemma4:12b)"
  for model in "$MODEL" bge-m3; do
    [[ "$model" == none ]] && { warn "Pas assez de mémoire pour un modèle local confortable : choisis l'IA cloud dans l'assistant"; continue; }
    ollama pull "$model" && ok "$model" || warn "Échec du téléchargement de $model"
  done
fi

if [[ $WITH_VOICE == 1 ]]; then
  step "Modèles vocaux Kokoro"
  KDIR="$DATA/models/kokoro"; mkdir -p "$KDIR"
  BASE="https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
  for f in kokoro-v1.0.onnx voices-v1.0.bin; do
    if [[ ! -s "$KDIR/$f" ]]; then
      if curl -fL --progress-bar -o "$KDIR/$f.part" "$BASE/$f"; then mv -f "$KDIR/$f.part" "$KDIR/$f"; else rm -f "$KDIR/$f.part"; fi
    fi
    if [[ -s "$KDIR/$f" ]]; then ok "$f"; else warn "$f absent (TTS désactivée)"; fi
  done
  # Préchargement de Whisper (le modèle de la configuration, voice.stt_model) : le premier Push-to-Talk ne
  # télécharge rien.
  STT="$(.venv/bin/python -c 'from backend.config import settings; print(settings.voice.stt_model)' 2>/dev/null || true)"
  STT="${STT:-small}"
  .venv/bin/python -c "import sys; from faster_whisper import WhisperModel; WhisperModel(sys.argv[1], device='cpu', compute_type='int8')" \
    "$STT" && ok "Whisper $STT en cache" || warn "Whisper non préchargé (il se téléchargera au premier usage)"
fi

step "Jeton de veille du PC à GPU (seulement si tu en as un)"
if [[ -s "$DATA/power_token" ]]; then
  ok "déjà présent ($DATA/power_token)"
else
  ok "aucun ; avec un PC à GPU, colle le jeton affiché par setup_windows.ps1 dans $DATA/power_token (chmod 600), puis : $REPO/scripts/nova_power.sh off studio && $REPO/scripts/nova_power.sh on studio"
fi

step "Service backend com.nova.agent"
cat > "$AGENTS/com.nova.agent.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.nova.agent</string>
  <key>WorkingDirectory</key><string>$REPO</string>
  <key>ProgramArguments</key><array>
    <string>$REPO/.venv/bin/python</string><string>-m</string><string>uvicorn</string>
    <string>backend.main:app</string><string>--host</string><string>127.0.0.1</string>
    <string>--port</string><string>8420</string><string>--no-access-log</string>
  </array>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>$SVC_PATH</string>
    <key>PYTHONUNBUFFERED</key><string>1</string>
  </dict>
  <key>RunAtLoad</key><false/><key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>5</integer>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>$LOGS/backend.log</string>
  <key>StandardErrorPath</key><string>$LOGS/backend.log</string>
</dict></plist>
PLIST
reload_agent com.nova.agent
ok "logs : $LOGS/backend.log"

# Clés LiveKit propres à la machine, jamais les clés publiques « devkey/secret » du mode --dev (n'importe quel
# programme de la machine ouvrirait une salle où l'agent vocal le suit). Gardées si déjà là : celles de
# ~/.nova/livekit.yaml (écrit par une installation précédente), sinon ~/.nova/livekit.keys, sinon tirées au
# hasard. Le serveur lit livekit.yaml, l'agent vocal voice_agent/.env (ou livekit.keys) ; AGENT_NAME=nova :
# l'agent ne rejoint que les salles dont le jeton le demande. L'interface (livekit_app) ne parle pas à LiveKit :
# elle n'a pas besoin des clés.
set_env() {  # fichier, clé, valeur : remplace la ligne « clé=… » (fichier en 600)
  local tmp
  touch "$1"; chmod 600 "$1"; tmp="$(mktemp)"
  grep -v "^$2=" "$1" > "$tmp" || true
  printf '%s=%s\n' "$2" "$3" >> "$tmp"; cat "$tmp" > "$1"; rm -f "$tmp"
}
livekit_keys() {
  local keys="$DATA/livekit.keys" conf="$DATA/livekit.yaml" key="" secret="" name
  mkdir -p "$DATA"; chmod 700 "$DATA"
  if [[ -s "$conf" ]]; then
    read -r key secret < <(awk '/^keys:/{k=1;next} k&&/^[^ ]/{exit} k&&NF{sub(/:$/,"",$1); print $1, $2; exit}' "$conf")
    [[ -n "$key" && -n "$secret" ]] || { warn "clés illisibles dans $conf : rien n'est changé"; return 0; }
    [[ -s "$keys" ]] || (umask 077; printf '%s %s\n' "$key" "$secret" > "$keys")
  else
    [[ -s "$keys" ]] || (umask 077; printf 'API%s %s\n' "$(od -An -N6 -tx1 /dev/urandom | tr -d ' \n')" \
      "$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')" > "$keys")
    read -r key secret < "$keys"
    (umask 077; cat > "$conf" <<YAML
# Écrit par scripts/install_mac.sh : serveur LiveKit de la machine seule, clés propres à la machine.
port: 7880
bind_addresses: ["127.0.0.1"]
rtc:
  tcp_port: 7881
  port_range_start: 50000
  port_range_end: 60000
  use_external_ip: false
  node_ip: 127.0.0.1
keys:
  $key: $secret
logging:
  level: info
YAML
    )
  fi
  chmod 600 "$keys" "$conf"
  # Nom de l'agent : celui déjà choisi dans voice_agent/.env (même vide) ; vide pour un .env d'avant sans nom
  # (son client LiveKit compte sur l'envoi automatique de l'agent) ; « nova » pour une nouvelle installation.
  name="$(sed -n 's/^AGENT_NAME=//p' "$REPO/voice_agent/.env" 2>/dev/null | tail -1)"
  [[ -s "$REPO/voice_agent/.env" ]] || name=nova
  set_env "$REPO/voice_agent/.env" LIVEKIT_URL ws://127.0.0.1:7880
  set_env "$REPO/voice_agent/.env" LIVEKIT_API_KEY "$key"
  set_env "$REPO/voice_agent/.env" LIVEKIT_API_SECRET "$secret"
  set_env "$REPO/voice_agent/.env" AGENT_NAME "$name"
  ok "clés LiveKit : $keys (agent vocal : AGENT_NAME=${name:-vide, toutes les salles})"
}

step "Interface vocale LiveKit (serveur local, agent vocal, interface)"
command -v livekit-server >/dev/null || brew install livekit
command -v pnpm >/dev/null || brew install pnpm
cd "$REPO/livekit_app"
livekit_keys
# Pas de « a && b && ok » : sous set -e, l'échec d'une commande en tête de liste n'arrête pas le script, qui
# installait alors un service sur une interface jamais construite.
pnpm install --frozen-lockfile
pnpm build
ok "livekit_app/.next"
cd "$REPO/voice_agent"
# Agent vocal : son propre environnement et ses modèles (détection de la parole). Un échec (hors ligne) ne
# bloque pas la suite : services, Nova.app et le reste s'installent quand même.
VOICE_PY="$REPO/voice_agent/.venv/bin/python"
if uv_sync; then
  if "$VOICE_PY" agent.py download-files > "$LOGS/voice-download.log" 2>&1; then
    ok "voice_agent/.venv (modèles de l'agent vocal prêts)"
  else
    warn "modèles de l'agent vocal non téléchargés (hors ligne ?) : voir $LOGS/voice-download.log, puis relance le script"
  fi
else
  warn "voice_agent : uv sync a échoué, agent vocal indisponible (relance le script)"
fi

service_plist() {  # label, dossier, journal, programme et arguments…
  local label=$1 dir=$2 log=$3; shift 3
  local args=""; for a in "$@"; do args+="<string>$a</string>"; done
  cat > "$AGENTS/$label.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$label</string>
  <key>WorkingDirectory</key><string>$dir</string>
  <key>ProgramArguments</key><array>$args</array>
  <key>EnvironmentVariables</key><dict><key>PATH</key><string>$SVC_PATH</string><key>NOVA_UI_HOST</key><string>127.0.0.1</string></dict>
  <key>RunAtLoad</key><false/><key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$LOGS/$log.log</string>
  <key>StandardErrorPath</key><string>$LOGS/$log.log</string>
</dict></plist>
PLIST
  reload_agent "$label"
}
# Le port 3000 est souvent pris (Docker) : l'interface écoute sur 127.0.0.1:8430, jamais au-delà du Mac.
# LiveKit : toujours ~/.nova/livekit.yaml (clés propres à la machine, livekit_keys), jamais le mode --dev.
LK_ARGS=(--config "$DATA/livekit.yaml")
service_plist com.nova.livekit "$REPO" livekit "$(command -v livekit-server)" "${LK_ARGS[@]}"
# Agent vocal lancé par le Python de son environnement, pas par uv run (qui peut réécrire uv.lock), comme install.sh.
service_plist com.nova.voice "$REPO/voice_agent" voice "$VOICE_PY" agent.py start
# Interface lancée par node lui-même (comme install.sh) : rien ne dépend du PATH du service pour le trouver.
service_plist com.nova.ui "$REPO/livekit_app" ui "$NODE_BIN" "$REPO/livekit_app/node_modules/next/dist/bin/next" start -H 127.0.0.1 -p 8430
ok "interface : http://127.0.0.1:8430 (⌥Espace)"

build_app

step "Ouverture de Nova à la connexion"
login_item

step "Mise en veille initiale des serveurs (pilotage par switch dans Nova.app)"
"$REPO/scripts/nova_power.sh" off all >/dev/null || true
ok "Serveurs arrêtés et désactivés au boot (démarrent via Nova.app ou ⌥Espace)"
printf "\n\033[1;32mNova.app est installée. ⌥Espace pour ouvrir Nova, clic droit sur l'icône pour les interrupteurs.\033[0m\n"
