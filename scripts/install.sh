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
#   --voice          installe aussi la voix locale : Whisper (dictée du bouton micro), Kokoro (synthèse), serveur
#                    LiveKit et agent vocal (services nova-livekit et nova-voice, installés sans démarrage
#                    automatique, pour un client LiveKit : la conversation vocale du Studio n'en a pas besoin). Quelques
#                    centaines de Mo de modèles.
#   --tailscale      publie l'interface sur le tailnet (tailscale serve, HTTPS) pour le téléphone
#   --no-open        n'ouvre pas le navigateur à la fin
#   --no-service     n'enregistre pas les services (lancement à la main)
#
# Ce que fait le script, sans sudo (sauf l'installateur officiel d'Ollama sous Linux) :
#   uv (Python), Node.js 24 (dans ~/.local/share/nova/node si absent ou trop ancien), dépendances Python,
#   construction de l'interface, services (launchd sur macOS, systemd utilisateur sous Linux), puis ouverture de
#   l'assistant de premier lancement sur http://127.0.0.1:8430. Sur macOS avec Homebrew : poppler et tesseract
#   (lecture des PDF et des scans, toutes les langues de Tesseract : plusieurs centaines de Mo, annoncé avant) ; sous Linux, le script donne seulement la commande pour les installer.
#   Avec --voice : modèles Kokoro (dossier de voice.tts_model_path), Whisper en cache, livekit-server
#   (Linux : dernière version publiée sur GitHub, somme de contrôle vérifiée, dans ~/.local/bin ; macOS : Homebrew),
#   agent vocal (voice_agent/.venv). Ses services sont installés mais ne démarrent pas seuls.
# Relançable sans risque : il met à jour ce qui existe (et garde la voix si elle est déjà installée).
# « A && ok || warn » : ok() ne peut pas échouer, la forme courte est voulue.
# shellcheck disable=SC2015
set -Eeuo pipefail   # -E : le message d'échec (trap ERR) vaut aussi dans les fonctions

REPO_URL="${NOVA_REPO:-https://github.com/QuentinBastos/nova.git}"
TARGET_DIR="${NOVA_DIR:-$HOME/nova}"
WITH_OLLAMA=0; MODEL=""; WITH_VOICE=0; WITH_TAILSCALE=0; OPEN=1; SERVICES=1
NODE_MAJOR=24
PNPM="pnpm@9.15.9"
UI_PORT=8430; API_PORT=8420

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dir) [[ $# -ge 2 && -n "$2" ]] || { echo "--dir demande un dossier" >&2; exit 2; }; TARGET_DIR="$2"; shift ;;
    --ollama) WITH_OLLAMA=1 ;;
    --model) [[ $# -ge 2 && -n "$2" ]] || { echo "--model demande un nom de modèle" >&2; exit 2; }; MODEL="$2"; WITH_OLLAMA=1; shift ;;
    --voice) WITH_VOICE=1 ;;
    --tailscale) WITH_TAILSCALE=1 ;;
    --no-open) OPEN=0 ;;
    --no-service) SERVICES=0 ;;
    -h|--help)  # l'en-tête jusqu'à « Relançable… » ; lancé par « curl | bash », le script n'a pas de fichier à relire
      if [[ -f "${BASH_SOURCE[0]:-}" ]]; then sed -n '2,/^# Relançable/p' "${BASH_SOURCE[0]}"
      else echo "Options : --dir DOSSIER, --ollama, --model NOM, --voice, --tailscale, --no-open, --no-service (détail : en-tête de scripts/install.sh ou README)"; fi
      exit 0 ;;
    *) echo "Option inconnue : $1" >&2; exit 2 ;;
  esac
  shift
done

step() { printf '\n\033[1;35m▸ %s\033[0m\n' "$*"; }
ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
die()  { printf '\n\033[31m✗ %s\033[0m\n' "$*" >&2; exit 1; }
# Une commande qui échoue sous set -e (téléchargement, uv sync, build) arrêtait le script sur son seul message brut.
on_error() { printf '\n\033[31m✗ Installation interrompue (code %s). Relis le message juste au-dessus (souvent la connexion à Internet), puis relance la même commande : rien n%sest cassé.\033[0m\n' "$1" "'" >&2; }
trap 'on_error $?' ERR
# uv sync --frozen : installe exactement le uv.lock du dépôt sans le réécrire (un uv.lock modifié hors de git
# bloquerait toutes les mises à jour). Repli sur uv sync, qui peut le réécrire, seulement si --frozen échoue.
uv_sync() {
  uv sync --frozen "$@" && return 0
  warn "uv sync --frozen a échoué ($PWD) : nouvel essai avec uv sync, qui peut réécrire uv.lock (git checkout -- uv.lock le remet)"
  uv sync "$@"
}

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

node_ok() { command -v node >/dev/null && [[ "$(node -p 'process.versions.node.split(".")[0]')" -ge "$NODE_MAJOR" ]]; }
if ! node_ok; then
  # L'archive de Node pour Linux est en .tar.xz : sans xz, tar échouait après avoir effacé l'ancienne copie.
  [[ "$OS" == macos ]] || command -v xz >/dev/null || die "xz introuvable : installe-le (paquet xz-utils ou xz) puis relance"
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
node_ok || die "Node.js $NODE_MAJOR ou plus requis"
NODE_BIN="$(command -v node)"
ok "node $(node --version) ($NODE_BIN)"
if [[ "$NODE_BIN" == "$HOME/.local/share/nova/node/"* ]]; then
  # Node de Nova utilisable depuis le shell : sous Linux, ~/.local/bin est dans le PATH (~/.profile) à la prochaine
  # connexion ; sur macOS, zsh ne lit pas ~/.profile : il faut l'ajouter à ~/.zprofile (docs/ia-locale.md).
  # On ne remplace pas un node / npm / npx à soi déjà présent dans ~/.local/bin.
  mkdir -p "$HOME/.local/bin"
  for b in node npm npx; do
    link="$HOME/.local/bin/$b"
    if [[ ! -e "$link" && ! -L "$link" ]] || [[ "$(readlink "$link")" == "$HOME/.local/share/nova/node/"* ]]; then
      ln -sfn "$HOME/.local/share/nova/node/bin/$b" "$link"
    fi
  done
fi
command -v gh >/dev/null && ok "gh (tickets GitHub)" || warn "gh absent : facultatif, seulement pour les tickets GitHub (https://cli.github.com)"
if [[ "$OS" == linux ]]; then
  # --prefix ~/.local : sans sudo, et la commande claude arrive dans ~/.local/bin (que Nova regarde aussi).
  CLAUDE_HINT="reconnecte-toi (ou lance . ~/.profile dans le terminal), puis : npm install -g --prefix ~/.local @anthropic-ai/claude-code ; voir docs/ia-locale.md"
elif [[ "$NODE_BIN" == "$HOME/.local/share/nova/node/"* ]]; then
  # macOS avec le Node de Nova : zsh ne lit pas ~/.profile, ~/.local/bin est à ajouter à ~/.zprofile.
  CLAUDE_HINT="ajoute ~/.local/bin au PATH (echo 'export PATH=\"\$HOME/.local/bin:\$PATH\"' >> ~/.zprofile), ouvre un nouveau terminal, puis : npm install -g --prefix ~/.local @anthropic-ai/claude-code ; voir docs/ia-locale.md"
else
  CLAUDE_HINT="voir docs/ia-locale.md"
fi
command -v claude >/dev/null || [[ -x "$HOME/.local/bin/claude" ]] && ok "claude (Claude Code)" \
  || warn "claude absent : facultatif, pour l'IA cloud ($CLAUDE_HINT)"
if [[ "$OS" == linux ]]; then
  # Facultatifs mais conseillés : bac à sable du shell en lecture seule, notifications sur la machine.
  PKG=""
  if command -v apt-get >/dev/null; then PKG="sudo apt-get install -y"; BW=bubblewrap; NS=libnotify-bin
  elif command -v dnf >/dev/null; then PKG="sudo dnf install -y"; BW=bubblewrap; NS=libnotify
  elif command -v pacman >/dev/null; then PKG="sudo pacman -S --needed"; BW=bubblewrap; NS=libnotify
  elif command -v zypper >/dev/null; then PKG="sudo zypper install -y"; BW=bubblewrap; NS=libnotify-tools
  fi
  # Essai réel : bwrap peut être installé mais refusé par le noyau (espaces de noms non privilégiés coupés,
  # conteneur). Le backend repasse alors de lui-même sans bac à sable. Mêmes options que lui (backend/oskit.py,
  # _bwrap_status) : un conteneur peut accepter --ro-bind et refuser le montage de /proc.
  if bwrap --ro-bind / / --dev /dev --proc /proc --tmpfs /tmp --die-with-parent true >/dev/null 2>&1; then ok "bubblewrap (bac à sable du shell)"
  elif command -v bwrap >/dev/null; then
    warn "bubblewrap refusé par le noyau (espaces de noms non privilégiés) : les commandes de lecture tourneront sans bac à sable"
  else
    warn "bubblewrap absent : les commandes de lecture tourneront sans bac à sable${PKG:+ (installe-le : $PKG $BW)}"
  fi
  command -v notify-send >/dev/null && ok "notify-send (notifications)" \
    || warn "notify-send absent : pas de notification sur cette machine${PKG:+ ($PKG $NS)}"
fi
# Lecteurs de documents (PDF, fiches de paie scannées) : poppler (pdftotext) et tesseract (OCR, français et
# anglais). Facultatifs : sans eux, Nova dit seulement qu'elle ne peut pas lire le PDF ou l'image.
DOCS_MISSING=0
command -v pdftotext >/dev/null && command -v pdftoppm >/dev/null || DOCS_MISSING=1
command -v tesseract >/dev/null || DOCS_MISSING=1
tesseract --list-langs 2>/dev/null | grep -x fra >/dev/null || DOCS_MISSING=1
if [[ $DOCS_MISSING == 0 ]]; then
  ok "poppler et tesseract (lecture des PDF et des scans)"
elif [[ "$OS" == macos ]]; then
  # Annoncé avant : tesseract-lang apporte toutes les langues de Tesseract (seules fra et eng servent), un gros téléchargement.
  if command -v brew >/dev/null \
    && printf '  … lecteurs de documents : brew install poppler tesseract tesseract-lang (toutes les langues de Tesseract, plusieurs centaines de Mo)\n' \
    && brew install poppler tesseract tesseract-lang; then
    ok "poppler et tesseract (lecture des PDF et des scans)"
  else
    warn "lecteurs de documents absents : facultatifs, pour lire les PDF et les scans (brew install poppler tesseract tesseract-lang)"
  fi
else
  # Sans sudo ici, comme bubblewrap : la commande est donnée, à lancer soi-même.
  case "$PKG" in
    *apt-get*) DOCS="poppler-utils tesseract-ocr tesseract-ocr-fra" ;;
    *dnf*) DOCS="poppler-utils tesseract tesseract-langpack-fra" ;;
    *pacman*) DOCS="poppler tesseract tesseract-data-eng tesseract-data-fra" ;;
    *zypper*) DOCS="poppler-tools tesseract-ocr tesseract-ocr-traineddata-english tesseract-ocr-traineddata-french" ;;
    *) DOCS="" ;;
  esac
  warn "lecteurs de documents absents : facultatifs, pour lire les PDF et les scans${PKG:+ ($PKG $DOCS)}"
fi

# ---------------------------------------------------------------- Python
step "Environnement Python (uv, Python 3.12)"
# Un uv sync sans l'extra « voice » désinstalle la voix : on la garde si elle est déjà là (comme scripts/update.sh).
if [[ $WITH_VOICE == 0 && -x .venv/bin/python ]] && .venv/bin/python -c "import faster_whisper" 2>/dev/null; then
  KEEP_VOICE=1
else
  KEEP_VOICE=0
fi
if [[ $WITH_VOICE == 1 || $KEEP_VOICE == 1 ]]; then
  uv_sync --extra voice
  ok ".venv prêt (avec la voix)"
  [[ $KEEP_VOICE == 1 ]] && ok "voix déjà installée : gardée (--voice pour la mettre à jour entièrement)"
else
  uv_sync
  ok ".venv prêt"
fi
mkdir -p "$HOME/.nova" "$HOME/NovaMemory"
chmod 700 "$HOME/.nova"
LOGS="$HOME/.nova/logs"; mkdir -p "$LOGS"
PY="$REPO/.venv/bin/python"

# ---------------------------------------------------------------- interface
step "Construction de l'interface"
cd "$REPO/livekit_app"
npx --yes "$PNPM" install --frozen-lockfile
npx --yes "$PNPM" build
ok "livekit_app/.next"
cd "$REPO"

# ---------------------------------------------------------------- Ollama (facultatif)
if [[ $WITH_OLLAMA == 1 ]]; then
  step "Ollama (IA locale)"
  if ! command -v ollama >/dev/null; then
    if [[ "$OS" == macos ]]; then
      # Pas d'arrêt ici : le reste (services, assistant) s'installe quand même, l'IA cloud reste possible.
      if command -v brew >/dev/null; then brew install ollama
      else warn "Homebrew absent : Ollama non installé (installe Ollama.app depuis https://ollama.com/download, ou Homebrew depuis https://brew.sh, puis relance avec --ollama)"; WITH_OLLAMA=0
      fi
    else
      warn "L'installateur officiel d'Ollama demande sudo (service système ollama)"
      curl -fsSL https://ollama.com/install.sh | sh
    fi
  fi
  if command -v ollama >/dev/null; then ok "ollama $(ollama --version 2>/dev/null | awk '{print $NF}')"; fi
fi

# ---------------------------------------------------------------- voix (facultatif)
VOICE_READY=0
LK=""
VOICE_PY="$REPO/voice_agent/.venv/bin/python"
fetch() {  # adresse, destination : téléchargement atomique (.part puis mv), reprend un .part interrompu
  local url=$1 dest=$2
  [[ -s "$dest" ]] && return 0
  mkdir -p "$(dirname "$dest")"
  if ! curl -fL -C - --retry 3 --progress-bar -o "$dest.part" "$url"; then
    rm -f "$dest.part"
    curl -fL --retry 3 --progress-bar -o "$dest.part" "$url" || { rm -f "$dest.part"; return 1; }
  fi
  mv -f "$dest.part" "$dest"
}
sha256() { if command -v sha256sum >/dev/null; then sha256sum "$1" | awk '{print $1}'; else shasum -a 256 "$1" | awk '{print $1}'; fi; }

livekit_linux() {  # livekit-server : archive officielle de la dernière version, dans ~/.local/bin (sans sudo)
  local arch tag ver have tmp file sum
  arch=$([[ "$NODE_ARCH" == x64 ]] && echo amd64 || echo arm64)
  LK="$(command -v livekit-server || true)"
  if [[ -n "$LK" && "$LK" != "$HOME/.local/bin/livekit-server" ]]; then
    ok "livekit-server déjà installé ($LK)"; return 0
  fi
  LK="$HOME/.local/bin/livekit-server"
  tag="$(curl -fsSLI -o /dev/null -w '%{url_effective}' https://github.com/livekit/livekit/releases/latest || true)"
  ver="${tag##*/v}"
  have="$("$LK" --version 2>/dev/null | awk '{print $NF}' || true)"
  if [[ ! "$ver" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    [[ -x "$LK" ]] && { warn "dernière version de LiveKit inconnue : on garde la $have"; return 0; }
    warn "dernière version de LiveKit introuvable (GitHub injoignable ?)"; return 1
  fi
  if [[ "$have" == "$ver" ]]; then ok "livekit-server $ver ($LK)"; return 0; fi
  file="livekit_${ver}_linux_${arch}.tar.gz"
  tmp="$(mktemp -d)"
  sum="$(curl -fsSL "https://github.com/livekit/livekit/releases/download/v$ver/checksums.txt" \
    | awk -v f="$file" '$2 == f {print $1}' || true)"
  if [[ -z "$sum" ]]; then warn "somme de contrôle de $file introuvable"; rm -rf "$tmp"; return 1; fi
  if ! curl -fL --retry 3 --progress-bar -o "$tmp/$file" "https://github.com/livekit/livekit/releases/download/v$ver/$file"; then
    warn "téléchargement de $file impossible"; rm -rf "$tmp"; return 1
  fi
  if [[ "$(sha256 "$tmp/$file")" != "$sum" ]]; then warn "somme de contrôle de $file incorrecte"; rm -rf "$tmp"; return 1; fi
  tar -xzf "$tmp/$file" -C "$tmp" livekit-server || { rm -rf "$tmp"; return 1; }
  mkdir -p "$HOME/.local/bin"
  if ! { install -m 755 "$tmp/livekit-server" "$LK.new" && mv -f "$LK.new" "$LK"; }; then
    warn "copie de livekit-server dans ~/.local/bin impossible"; rm -rf "$tmp" "$LK.new"; return 1
  fi
  rm -rf "$tmp"
  ok "livekit-server $ver ($LK)"
}

install_voice() {
  local paths kmodel kvoices stt base
  # Dossier des modèles Kokoro et modèle Whisper : ceux de la configuration (voice.tts_model_path…).
  paths="$("$PY" -c 'from backend.config import settings as s, expand as e; v = s.voice
print(e(v.tts_model_path)); print(e(v.tts_voices_path)); print(v.stt_model)' 2>/dev/null || true)"
  kmodel="$(sed -n 1p <<< "$paths")"; kvoices="$(sed -n 2p <<< "$paths")"; stt="$(sed -n 3p <<< "$paths")"
  kmodel="${kmodel:-$HOME/.nova/models/kokoro/kokoro-v1.0.onnx}"
  kvoices="${kvoices:-$HOME/.nova/models/kokoro/voices-v1.0.bin}"
  base="https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
  fetch "$base/kokoro-v1.0.onnx" "$kmodel" && ok "Kokoro : $kmodel" || { warn "modèle Kokoro non téléchargé"; return 1; }
  fetch "$base/voices-v1.0.bin" "$kvoices" && ok "Kokoro : $kvoices" || { warn "voix Kokoro non téléchargées"; return 1; }

  # Préchargement de Whisper : le premier Push-to-Talk ne télécharge rien.
  "$PY" -c "import sys; from faster_whisper import WhisperModel; WhisperModel(sys.argv[1], device='cpu', compute_type='int8')" \
    "${stt:-small}" && ok "Whisper ${stt:-small} en cache" || warn "Whisper non préchargé (il se téléchargera au premier usage)"
  local dev
  dev="$("$PY" -c 'from backend.config import settings as s; from backend.voice import stt_device
print(*stt_device(s.voice.stt_device, s.voice.stt_compute_type))' 2>/dev/null || true)"
  [[ -n "$dev" ]] && ok "transcription sur : $dev"
  if [[ "$dev" != cuda* ]] && command -v nvidia-smi >/dev/null && nvidia-smi -L >/dev/null 2>&1; then
    warn "GPU NVIDIA présent mais non vu par CTranslate2 : pilote et CUDA 12 requis, la transcription reste sur le processeur"
  elif [[ "$dev" == cuda* ]]; then
    ok "GPU NVIDIA : il faut aussi cuBLAS et cuDNN 9 pour CUDA 12, sinon Nova repasse sur le processeur"
  fi

  if [[ "$OS" == macos ]]; then
    if ! command -v livekit-server >/dev/null; then
      command -v brew >/dev/null || { warn "Homebrew requis pour livekit-server sur macOS (https://brew.sh)"; return 1; }
      brew install livekit || return 1
    fi
    LK="$(command -v livekit-server)"
    ok "livekit-server ($LK)"
  else
    livekit_linux || return 1
  fi

  # Agent vocal LiveKit : son propre environnement, et ses modèles (détection de la parole).
  (cd "$REPO/voice_agent" && uv_sync) || { warn "voice_agent : uv sync a échoué"; return 1; }
  # Python de l'environnement, pas uv run : il peut réécrire uv.lock.
  if (cd "$REPO/voice_agent" && "$VOICE_PY" agent.py download-files) > "$LOGS/voice-download.log" 2>&1; then
    ok "agent vocal prêt (voice_agent/.venv)"
  else
    warn "modèles de l'agent vocal non téléchargés : voir $LOGS/voice-download.log"; return 1
  fi
}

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
  local data="$HOME/.nova" key="" secret="" name
  local keys="$data/livekit.keys" conf="$data/livekit.yaml"
  mkdir -p "$data"; chmod 700 "$data"
  if [[ -s "$conf" ]]; then
    read -r key secret < <(awk '/^keys:/{k=1;next} k&&/^[^ ]/{exit} k&&NF{sub(/:$/,"",$1); print $1, $2; exit}' "$conf")
    [[ -n "$key" && -n "$secret" ]] || { warn "clés illisibles dans $conf : rien n'est changé"; return 0; }
    [[ -s "$keys" ]] || (umask 077; printf '%s %s\n' "$key" "$secret" > "$keys")
  else
    [[ -s "$keys" ]] || (umask 077; printf 'API%s %s\n' "$(od -An -N6 -tx1 /dev/urandom | tr -d ' \n')" \
      "$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')" > "$keys")
    read -r key secret < "$keys"
    (umask 077; cat > "$conf" <<YAML
# Écrit par scripts/install.sh : serveur LiveKit de la machine seule, clés propres à la machine.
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
  name="$(sed -n 's/^AGENT_NAME=//p' "$REPO/voice_agent/.env" 2>/dev/null | tail -1 || true)"   # pas de .env : vide
  [[ -s "$REPO/voice_agent/.env" ]] || name=nova
  set_env "$REPO/voice_agent/.env" LIVEKIT_URL ws://127.0.0.1:7880
  set_env "$REPO/voice_agent/.env" LIVEKIT_API_KEY "$key"
  set_env "$REPO/voice_agent/.env" LIVEKIT_API_SECRET "$secret"
  set_env "$REPO/voice_agent/.env" AGENT_NAME "$name"
  ok "clés LiveKit : $keys (agent vocal : AGENT_NAME=${name:-vide, toutes les salles})"
}

if [[ $WITH_VOICE == 1 ]]; then
  step "Voix locale (Whisper, Kokoro, LiveKit)"
  if install_voice && livekit_keys; then VOICE_READY=1
  else warn "voix incomplète : relance le script avec --voice (rien n'est cassé, le reste de Nova fonctionne)"
  fi
fi

# ---------------------------------------------------------------- services
NEXT="$REPO/livekit_app/node_modules/next/dist/bin/next"
SVC_PATH="$HOME/.local/bin:$(dirname "$NODE_BIN"):/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
# macOS, Ollama hors Ollama.app (Homebrew) : service com.nova.ollama, comme scripts/install_mac.sh, piloté par
# l'interrupteur IA locale du panneau Machines. Ollama.app se lance seule ; sous Linux, l'installateur officiel
# crée déjà le service système ollama.
OLLAMA_SVC=0; OLLAMA_WAS_OFF=0
if [[ $WITH_OLLAMA == 1 && "$OS" == macos && ! -d /Applications/Ollama.app ]] && command -v ollama >/dev/null; then
  OLLAMA_SVC=1
fi
# Serveur LiveKit : toujours ~/.nova/livekit.yaml (clés propres à la machine, livekit_keys), jamais le mode --dev.
LK_ARGS=(--config "$HOME/.nova/livekit.yaml")

if [[ $SERVICES == 1 && "$OS" == macos ]]; then
  step "Services launchd (com.nova.agent, com.nova.ui)"
  AGENTS="$HOME/Library/LaunchAgents"; mkdir -p "$AGENTS"; UIDN="$(id -u)"
  # ON_DEMAND=1 plist … : service lancé seulement par son interrupteur (panneau Machines), pas au démarrage.
  plist() {  # label, dossier, journal, variables (k=v;…), programme et arguments…
    local label=$1 dir=$2 log=$3 envs=$4; shift 4
    local args="" env="" was=0 demand="${ON_DEMAND:-0}"
    for a in "$@"; do args+="<string>$a</string>"; done
    IFS=';' read -ra kv <<< "$envs"
    for pair in ${kv[@]+"${kv[@]}"}; do [[ -n "$pair" ]] && env+="<key>${pair%%=*}</key><string>${pair#*=}</string>"; done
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
    launchctl print "gui/$UIDN/$label" >/dev/null 2>&1 && was=1
    launchctl bootout "gui/$UIDN/$label" 2>/dev/null || true
    for _ in $(seq 1 20); do launchctl print "gui/$UIDN/$label" >/dev/null 2>&1 || break; sleep 0.5; done
    if [[ $demand == 1 && $was == 0 ]]; then
      launchctl disable "gui/$UIDN/$label" 2>/dev/null || true   # l'interrupteur fait enable puis bootstrap
    else
      # « off » (Nova.app, nova_power.sh, install_mac.sh) laisse le service désactivé : bootstrap échouerait.
      launchctl enable "gui/$UIDN/$label" 2>/dev/null || true
      launchctl bootstrap "gui/$UIDN" "$AGENTS/$label.plist"
    fi
  }
  plist com.nova.agent "$REPO" backend "PYTHONUNBUFFERED=1" \
    "$PY" -m uvicorn backend.main:app --host 127.0.0.1 --port "$API_PORT" --no-access-log
  plist com.nova.ui "$REPO/livekit_app" ui "NOVA_UI_HOST=127.0.0.1" \
    "$NODE_BIN" "$NEXT" start -H 127.0.0.1 -p "$UI_PORT"
  if [[ $OLLAMA_SVC == 1 ]]; then
    # Allumé à la première installation (le modèle se télécharge plus bas), ensuite l'interrupteur IA locale décide.
    first=1; [[ -f "$AGENTS/com.nova.ollama.plist" ]] && first=0
    if command -v brew >/dev/null && brew services list 2>/dev/null | grep -E '^ollama[[:space:]]+started' >/dev/null; then
      brew services stop ollama >/dev/null 2>&1 || true
      warn "service Homebrew « ollama » arrêté : com.nova.ollama le remplace (un seul serveur sur le port 11434)"
    fi
    ON_DEMAND=$((1 - first)) plist com.nova.ollama "$HOME" ollama \
      "OLLAMA_HOST=127.0.0.1:11434;OLLAMA_FLASH_ATTENTION=1;OLLAMA_KV_CACHE_TYPE=q8_0;OLLAMA_KEEP_ALIVE=10m" \
      "$(command -v ollama)" serve
    # Coupé par l'interrupteur : allumé seulement le temps du téléchargement du modèle (plus bas), puis recoupé.
    launchctl print "gui/$UIDN/com.nova.ollama" >/dev/null 2>&1 || OLLAMA_WAS_OFF=1
    ok "Ollama : com.nova.ollama (interrupteur IA locale du panneau Machines)"
  fi
  if [[ $VOICE_READY == 1 ]]; then
    ON_DEMAND=1 plist com.nova.livekit "$REPO" livekit "" \
      "$LK" "${LK_ARGS[@]}"
    ON_DEMAND=1 plist com.nova.voice "$REPO/voice_agent" voice "PYTHONUNBUFFERED=1" \
      "$VOICE_PY" agent.py start
    ok "voix : com.nova.livekit, com.nova.voice, ne démarrent pas seuls (pour les allumer : ./scripts/nova_power.sh on voice)"
  fi
  ok "journaux : $LOGS"
elif [[ $SERVICES == 1 && "$OS" == linux ]]; then
  step "Services systemd utilisateur (nova-agent, nova-ui)"
  if command -v systemctl >/dev/null && systemctl --user show-environment >/dev/null 2>&1; then
    UNITS="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"; mkdir -p "$UNITS"
    # Chemins entre guillemets dans ExecStart et Environment : systemd y coupe aux espaces (dépôt « ~/mon nova »).
    cat > "$UNITS/nova-agent.service" <<UNIT
[Unit]
Description=Nova : backend (API, agent)
After=network-online.target

[Service]
WorkingDirectory=$REPO
Environment="PATH=$SVC_PATH"
Environment=PYTHONUNBUFFERED=1
ExecStart="$PY" -m uvicorn backend.main:app --host 127.0.0.1 --port $API_PORT --no-access-log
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
Environment="PATH=$SVC_PATH"
Environment=NOVA_UI_HOST=127.0.0.1
ExecStart="$NODE_BIN" "$NEXT" start -H 127.0.0.1 -p $UI_PORT
Restart=always
RestartSec=3
StandardOutput=append:$LOGS/ui.log
StandardError=append:$LOGS/ui.log

[Install]
WantedBy=default.target
UNIT
    if [[ $VOICE_READY == 1 ]]; then
      # Pas de « enable » ici : facultatifs, ils s'allument à la main (systemctl --user enable --now) ; allumés, le
      # panneau Machines les montre et peut les couper (disable --now).
      cat > "$UNITS/nova-livekit.service" <<UNIT
[Unit]
Description=Nova : serveur LiveKit local (voix)
After=network-online.target

[Service]
WorkingDirectory=$REPO
Environment="PATH=$SVC_PATH"
ExecStart="$LK" --config "$HOME/.nova/livekit.yaml"
Restart=always
RestartSec=3
StandardOutput=append:$LOGS/livekit.log
StandardError=append:$LOGS/livekit.log

[Install]
WantedBy=default.target
UNIT
      cat > "$UNITS/nova-voice.service" <<UNIT
[Unit]
Description=Nova : agent vocal LiveKit
Wants=nova-livekit.service
After=nova-livekit.service nova-agent.service

[Service]
WorkingDirectory=$REPO/voice_agent
Environment="PATH=$SVC_PATH"
Environment=PYTHONUNBUFFERED=1
ExecStart="$VOICE_PY" agent.py start
Restart=always
RestartSec=3
StandardOutput=append:$LOGS/voice.log
StandardError=append:$LOGS/voice.log

[Install]
WantedBy=default.target
UNIT
    fi
    systemctl --user daemon-reload
    systemctl --user enable nova-agent.service nova-ui.service >/dev/null
    systemctl --user restart nova-agent.service nova-ui.service
    ok "services actifs (journaux : $LOGS)"
    if [[ $VOICE_READY == 1 ]]; then
      # Relance seulement s'ils tournaient déjà (nouvelle version de l'agent ou de livekit-server).
      systemctl --user try-restart nova-livekit.service nova-voice.service || true
      ok "voix : nova-livekit, nova-voice installés, ne démarrent pas seuls (pour les allumer : systemctl --user enable --now nova-livekit nova-voice)"
    fi
    if command -v loginctl >/dev/null && [[ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null)" != "yes" ]]; then
      warn "Sans session ouverte (déconnexion SSH, machine sans écran), Nova s'arrête : lance « loginctl enable-linger $USER » pour qu'elle continue"
    fi
  else
    warn "systemd utilisateur indisponible (WSL, conteneur ?) : lance Nova à la main (voir plus bas)"
    SERVICES=0
  fi
fi
if [[ $SERVICES == 0 ]]; then
  step "Lancement à la main"
  [[ $OLLAMA_SVC == 1 ]] && echo "    ollama serve &"
  echo "    cd \"$REPO\" && \"$PY\" -m uvicorn backend.main:app --host 127.0.0.1 --port $API_PORT &"
  echo "    cd \"$REPO/livekit_app\" && NOVA_UI_HOST=127.0.0.1 \"$NODE_BIN\" \"$NEXT\" start -H 127.0.0.1 -p $UI_PORT &"
  echo "  Sans service, rien ne relance le backend : après l'assistant de premier lancement, il s'arrête pour relire"
  echo "  la configuration. Relance alors la commande du backend (uvicorn), puis recharge la page."
  if [[ $VOICE_READY == 1 ]]; then
    echo "  Voix (serveur LiveKit local, puis agent vocal) :"
    echo "    \"$LK\" ${LK_ARGS[*]} &"
    echo "    cd \"$REPO/voice_agent\" && \"$VOICE_PY\" agent.py start &"
    echo "  (sans service, le panneau Machines ne peut pas les couper)"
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
    if [[ $OLLAMA_WAS_OFF == 1 ]]; then
      launchctl enable "gui/$UIDN/com.nova.ollama" 2>/dev/null || true
      launchctl bootstrap "gui/$UIDN" "$AGENTS/com.nova.ollama.plist" 2>/dev/null || true
      ok "IA locale allumée le temps du téléchargement"
    fi
    # Le serveur Ollama vient peut-être d'être lancé (com.nova.ollama, service système sous Linux) : on l'attend.
    for _ in $(seq 1 30); do curl -sf -o /dev/null http://127.0.0.1:11434/api/tags && break; sleep 1; done
    ollama pull "$MODEL" && ok "$MODEL" || warn "téléchargement de $MODEL impossible (Ollama démarré ?)"
    ollama pull bge-m3 >/dev/null 2>&1 && ok "bge-m3 (recherche dans la mémoire)" || warn "bge-m3 non téléchargé"
    if [[ $OLLAMA_WAS_OFF == 1 ]]; then
      launchctl disable "gui/$UIDN/com.nova.ollama" 2>/dev/null || true
      launchctl bootout "gui/$UIDN/com.nova.ollama" 2>/dev/null || true
      ok "IA locale recoupée, comme avant (interrupteur IA locale du panneau Machines)"
    fi
  else
    warn "Pas assez de mémoire pour un modèle local confortable : choisis l'IA cloud dans l'assistant"
  fi
fi

if [[ $WITH_TAILSCALE == 1 ]]; then
  step "Accès depuis le téléphone (Tailscale)"
  TS="$(command -v tailscale || true)"
  [[ -z "$TS" && -x /Applications/Tailscale.app/Contents/MacOS/Tailscale ]] && TS=/Applications/Tailscale.app/Contents/MacOS/Tailscale
  if [[ -n "$TS" ]] && "$TS" status >/dev/null 2>&1; then
    # Sous Linux, « tailscale serve » demande root, ou d'être l'opérateur de Tailscale (tailscale set --operator).
    "$TS" serve --bg --https="$UI_PORT" "http://127.0.0.1:$UI_PORT" >/dev/null && ok "interface publiée sur le tailnet" \
      || warn "tailscale serve refusé : sudo tailscale set --operator=\$USER puis relance avec --tailscale, ou publie à la main : sudo tailscale serve --bg --https=$UI_PORT http://127.0.0.1:$UI_PORT"
  else
    warn "Tailscale absent ou déconnecté : https://tailscale.com/download, puis relance avec --tailscale"
  fi
fi

URL="http://127.0.0.1:$UI_PORT/"
if [[ $SERVICES == 1 ]]; then FIRST="(l'assistant de premier lancement s'ouvre)"
else FIRST="(une fois Nova lancée avec les commandes ci-dessus)"; fi
if [[ $OPEN == 1 && $SERVICES == 1 ]]; then
  if [[ "$OS" == macos ]]; then open "$URL" || true
  elif [[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]] && command -v xdg-open >/dev/null; then xdg-open "$URL" >/dev/null 2>&1 || true
  fi
fi

cat <<MSG

$(printf '\033[1;32m')Nova est installée.$(printf '\033[0m')
  Sur cette machine : $URL  $FIRST
  Téléphone et autres appareils : installe Tailscale des deux côtés, relance "$REPO/scripts/install.sh" --tailscale, puis
  ouvre https://<nom-de-la-machine>.<tailnet>.ts.net:$UI_PORT/ et entre le code d'appairage
  (Réglages > Appareils, ou : cd "$REPO" && "$PY" -m backend.devices code).
  Guide complet : $REPO/README.md
MSG
if [[ $VOICE_READY == 1 && $SERVICES == 1 ]]; then
  echo "  Voix : la dictée (bouton micro) et la conversation vocale marchent déjà. LiveKit et l'agent vocal ne"
  echo "  démarrent pas seuls : ils ne servent qu'à un client LiveKit que tu relies toi-même. Pour les allumer :"
  if [[ "$(uname -s)" == Darwin ]]; then
    echo "    \"$REPO/scripts/nova_power.sh\" on voice"
  else
    echo "    systemctl --user enable --now nova-livekit nova-voice"
  fi
  echo "  (le panneau Machines les montre alors, pour les couper)"
elif [[ $VOICE_READY == 1 ]]; then
  echo "  Voix : la dictée (bouton micro) marche déjà. LiveKit et l'agent vocal (commandes ci-dessus) ne servent"
  echo "  qu'à un client LiveKit que tu relies toi-même (la conversation vocale du Studio n'en a pas besoin)."
elif [[ $WITH_VOICE == 0 && $KEEP_VOICE == 0 ]]; then
  echo "  Voix (dictée du bouton micro) : relance \"$REPO/scripts/install.sh\" --voice."
fi
if [[ "$OS" == macos && ! -d "$HOME/Applications/Nova.app" ]]; then
  echo "  Notifications avec la planète (facultatif) : xcode-select --install, puis $REPO/scripts/install_mac.sh --app-only"
elif [[ "$OS" == macos ]]; then
  # Empreinte des sources écrite par install_mac.sh : install.sh ne recompile pas Nova.app, il le signale.
  APP_TREE="$(git -C "$REPO" rev-parse HEAD:macos_app 2>/dev/null || true)"
  if [[ -n "$APP_TREE" && "$APP_TREE" != "$(cat "$HOME/Applications/Nova.app/Contents/Resources/source-tree" 2>/dev/null || true)" ]]; then
    echo "  Nova.app (barre des menus) date d'une version précédente : $REPO/scripts/install_mac.sh --app-only la recompile"
  fi
fi
