#!/usr/bin/env bash
# Construit Nova Studio (native_app/) sur la machine maison et la publie pour les appareils :
#   ./scripts/build_native.sh            seulement si les sources de l'appli ont changé depuis la dernière fois
#   ./scripts/build_native.sh --force    même sans changement (ou avec des modifications non commitées)
# - Android : APK de version finale, signé par la clé de NOVA_ANDROID_KEYSTORE ou, sans elle, par la clé de
#   développement de cette machine (~/.android/debug.keystore) ; versionCode = 100000 + nombre de commits.
#   L'appli le télécharge et l'installe depuis Réglages > Entretien (backend/native.py, src/update.rs). Avec
#   <données>/firebase/google-services.json (ou NOVA_GOOGLE_SERVICES), l'APK reçoit les notifications (fcm.py).
# - Mac : si Nova Studio est installée dans Applications, elle est reconstruite puis mise à sa place (l'ancienne
#   gardée en « .old ») ; l'appli ouverte propose de se relancer.
# Manifeste dans <données>/native/manifest.json, état dans build-status.json, journal dans logs/native.log.
# Lancé par update.sh après une mise à jour qui touche native_app/, ou par Réglages > Entretien.
set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DATA="${NOVA_DATA_DIR:-$HOME/.nova}"
OUT="$DATA/native"
mkdir -p "$OUT" "$DATA/logs"
LOG="$DATA/logs/native.log"
STATUS="$OUT/build-status.json"
FORCE=""
[[ "${1:-}" == "--force" ]] && FORCE=1
export PATH="$HOME/.cargo/bin:/opt/homebrew/opt/rustup/bin:$HOME/.local/bin:$HOME/.local/share/nova/node/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
export GIT_TERMINAL_PROMPT=0 GIT_OPTIONAL_LOCKS=0
cd "$REPO" || exit 1

status() {  # état, message
  printf '{"state": "%s", "at": %s, "message": "%s"}\n' "$1" "$(date +%s)" "${2//\"/\'}" > "$STATUS.tmp" &&
    mv "$STATUS.tmp" "$STATUS"
}

exec >>"$LOG" 2>&1
[[ "$(uname -s)" == Darwin ]] || { status failed "Nova Studio se construit sur une machine maison sous macOS"; exit 1; }
# Une seule construction à la fois. Le verrou porte le numéro du processus : celui d'une construction tuée
# (machine éteinte, kill -9) est repris au lieu de tout bloquer.
if ! mkdir "$OUT/.lock" 2>/dev/null; then
  holder="$(cat "$OUT/.lock/pid" 2>/dev/null)"
  if [[ -n "$holder" ]] && kill -0 "$holder" 2>/dev/null; then
    echo "$(date '+%F %T') construction déjà en cours (processus $holder)"
    exit 0
  fi
  echo "$(date '+%F %T') verrou abandonné repris (processus ${holder:-inconnu})"
  rm -rf "$OUT/.lock"
  mkdir "$OUT/.lock" || { status failed "Verrou de construction impossible à prendre"; exit 1; }
fi
echo $$ > "$OUT/.lock/pid"
trap 'rm -rf "$OUT/.lock"' EXIT
echo "=== $(date '+%F %T') construction de Nova Studio"

BUILD="$(git rev-parse HEAD:native_app 2>/dev/null)"
if [[ -n "$(git status --porcelain -- native_app 2>/dev/null)" ]]; then
  if [[ -z "$FORCE" ]]; then
    status failed "Modifications non commitées dans native_app : construction annulée (--force pour construire quand même)"
    exit 1
  fi
  BUILD="$BUILD-local"
fi
# Le projet Firebase fait partie de la construction Android (notifications) : l'ajouter ou le changer reconstruit
# l'APK, pas l'appli Mac.
GS_FILE="${NOVA_GOOGLE_SERVICES:-$DATA/firebase/google-services.json}"
BUILD_ANDROID="$BUILD"
[[ -f "$GS_FILE" ]] && BUILD_ANDROID="$BUILD+fcm-$(shasum -a 256 "$GS_FILE" | cut -c 1-8)"
VERSION="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' native_app/src-tauri/tauri.conf.json)"
# Toujours croissant, et au-dessus du versionCode des constructions faites à la main (1000 pour la version 0.1.0) :
# Android refuse d'installer une version au versionCode plus bas que celle en place.
CODE="$((100000 + $(git rev-list --count HEAD)))"
# Jamais plus bas que le dernier publié (retour à une version précédente, historique réécrit).
LAST_CODE="$(python3 -c 'import json,sys
try: print(int(json.load(open(sys.argv[1]))["platforms"]["android"]["version_code"]))
except Exception: print(0)' "$OUT/manifest.json")"
(( CODE <= LAST_CODE )) && CODE=$((LAST_CODE + 1))
built_for() {  # empreinte de la dernière construction publiée pour une plateforme
  python3 -c 'import json,sys
try: print(json.load(open(sys.argv[1]))["platforms"][sys.argv[2]]["build"])
except Exception: print("")' "$OUT/manifest.json" "$1"
}

# Outils Android : SDK, NDK, Java et cible Rust (ANDROID_SDK, ANDROID_NDK, JAVA_DIR posés si tout est là).
ANDROID_SDK="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
ANDROID_NDK="$(find "$ANDROID_SDK/ndk" -mindepth 1 -maxdepth 1 -type d 2>/dev/null | sort -V | tail -n 1)"
JAVA_DIR="${JAVA_HOME:-}"
if [[ -z "$JAVA_DIR" ]]; then
  JAVA_DIR="$(find /Library/Java/JavaVirtualMachines -mindepth 1 -maxdepth 1 -type d 2>/dev/null | sort -V | tail -n 1)"
  [[ -n "$JAVA_DIR" ]] && JAVA_DIR="$JAVA_DIR/Contents/Home"
fi
ANDROID_READY=""
if [[ -d "$ANDROID_SDK" && -n "$ANDROID_NDK" && -x "$JAVA_DIR/bin/java" ]] &&
  rustup target list --installed 2>/dev/null | grep -q aarch64-linux-android; then
  ANDROID_READY=1
fi
MAC_DEST=""
for d in "$HOME/Applications/Nova Studio.app" "/Applications/Nova Studio.app"; do
  [[ -d "$d" ]] && { MAC_DEST="$d"; break; }
done

# Par plateforme : à construire si ses sources ont changé depuis sa dernière construction, ou si elle vient de
# devenir possible (SDK installé, appli Mac copiée dans Applications).
NEED_ANDROID=""
NEED_MAC=""
[[ -n "$ANDROID_READY" && ( -n "$FORCE" || "$(built_for android)" != "$BUILD_ANDROID" ) ]] && NEED_ANDROID=1
[[ -n "$MAC_DEST" && ( -n "$FORCE" || "$(built_for macos)" != "$BUILD" ) ]] && NEED_MAC=1
if [[ -z "$NEED_ANDROID" && -z "$NEED_MAC" ]]; then
  if [[ -n "$ANDROID_READY" || -n "$MAC_DEST" ]]; then
    status ok "Nova Studio est déjà construite pour cette version ($VERSION)"
  else
    status ok "Rien à construire : ni outils Android, ni Nova Studio installée dans Applications"
  fi
  exit 0
fi
status running "Construction de Nova Studio $VERSION"

(cd native_app && { [[ -d node_modules ]] || npm ci --no-audit --no-fund; }) || {
  status failed "Outils de construction absents (npm ci dans native_app a échoué)"; exit 1; }
command -v cargo >/dev/null || { status failed "Rust absent : brew install rustup && rustup default stable"; exit 1; }

DONE=()
SKIPPED=()
ANDROID_JSON="null"
MAC_JSON="null"

# ---------------------------------------------------------------- Android
android() {
  local java="$JAVA_DIR" apk out sum size
  if [[ -z "$ANDROID_READY" ]]; then
    SKIPPED+=("Android (SDK, NDK, Java ou cible Rust aarch64-linux-android manquants)")
    return 0
  fi
  [[ -n "$NEED_ANDROID" ]] || return 0
  # Clé de signature par défaut : celle de développement d'Android, créée comme Android Studio le ferait si elle
  # n'existe pas encore (sans elle, l'APK ne serait pas signé et ne s'installerait pas).
  if [[ -z "${NOVA_ANDROID_KEYSTORE:-}" && ! -f "$HOME/.android/debug.keystore" ]]; then
    mkdir -p "$HOME/.android" && "$java/bin/keytool" -genkeypair -keystore "$HOME/.android/debug.keystore" \
      -alias androiddebugkey -storepass android -keypass android -keyalg RSA -keysize 2048 -validity 10000 \
      -dname "CN=Android Debug,O=Android,C=US" || return 1
  fi
  # Notifications (Firebase) : le google-services.json du projet Firebase de CETTE installation, jamais versionné.
  # Sans lui, l'appli se construit sans notifications.
  local gs_dest="native_app/src-tauri/gen/android/app/google-services.json"
  if [[ -f "$GS_FILE" ]]; then cp "$GS_FILE" "$gs_dest"; else rm -f "$gs_dest"; fi
  (cd native_app && JAVA_HOME="$java" ANDROID_HOME="$ANDROID_SDK" NDK_HOME="$ANDROID_NDK" NOVA_STUDIO_BUILD="$BUILD_ANDROID" \
    NOVA_STUDIO_VERSION_CODE="$CODE" \
    npx tauri android build --apk --target aarch64 --ci \
    --config "{\"bundle\":{\"android\":{\"versionCode\":$CODE}}}") || return 1
  apk="native_app/src-tauri/gen/android/app/build/outputs/apk/universal/release/app-universal-release.apk"
  [[ -f "$apk" ]] || { echo "APK signé introuvable : $apk"; return 1; }
  out="$OUT/nova-studio-android.apk"
  cp "$apk" "$out.tmp" && mv "$out.tmp" "$out" || return 1
  sum="$(shasum -a 256 "$out" | cut -d ' ' -f 1)"
  [[ ${#sum} -eq 64 ]] || { echo "sha256 impossible à calculer"; return 1; }
  size="$(wc -c < "$out" | tr -d ' ')"
  ANDROID_JSON="{\"build\": \"$BUILD_ANDROID\", \"version\": \"$VERSION\", \"version_code\": $CODE, \"file\": \"nova-studio-android.apk\", \"size\": $size, \"sha256\": \"$sum\", \"at\": $(date +%s)}"
  DONE+=("Android")
}

# ---------------------------------------------------------------- Mac
mac() {
  local dest="$MAC_DEST" built
  [[ -n "$dest" ]] || { SKIPPED+=("Mac (Nova Studio n'est pas installée dans Applications)"); return 0; }
  [[ -n "$NEED_MAC" ]] || return 0
  (cd native_app && NOVA_STUDIO_BUILD="$BUILD" npx tauri build --bundles app) || return 1
  built="native_app/src-tauri/target/release/bundle/macos/Nova Studio.app"
  [[ -d "$built" ]] || { echo "appli construite introuvable : $built"; return 1; }
  # Préparée à côté puis échangée : l'appli en place n'est jamais à moitié copiée ; l'ancienne reste en « .old ».
  rm -rf "$dest.new" && cp -R "$built" "$dest.new" || return 1
  rm -rf "$dest.old"
  if ! { mv "$dest" "$dest.old" && mv "$dest.new" "$dest"; }; then
    [[ -d "$dest" ]] || mv "$dest.old" "$dest"
    return 1
  fi
  MAC_JSON="{\"build\": \"$BUILD\", \"version\": \"$VERSION\", \"installed\": \"$dest\", \"at\": $(date +%s)}"
  DONE+=("Mac")
}

write_manifest() {  # $1 = nombre d'échecs ; « build » (sauter la prochaine fois) n'avance que sans échec
  python3 - "$OUT/manifest.json" "$BUILD" "$ANDROID_JSON" "$MAC_JSON" "$1" <<'PY'
import json, sys, os
path, build, android, mac = sys.argv[1], sys.argv[2], json.loads(sys.argv[3]), json.loads(sys.argv[4])
failed = int(sys.argv[5])
try:
    current = json.load(open(path))
except Exception:
    current = {}
platforms = current.get("platforms") or {}
for name, entry in (("android", android), ("macos", mac)):
    if entry:
        platforms[name] = entry
data = {"build": current.get("build", "") if failed else build, "platforms": platforms}
with open(path + ".tmp", "w") as f:
    json.dump(data, f, indent=2)
os.replace(path + ".tmp", path)
PY
}

FAILED=()
android || FAILED+=("Android")
# Publié tout de suite : le nouvel APK et son manifeste ne divergent pas pendant la construction Mac.
[[ "$ANDROID_JSON" != null ]] && write_manifest 1
mac || FAILED+=("Mac")
write_manifest "${#FAILED[@]}"

# Manifeste : les plateformes construites remplacent les anciennes, les autres sont gardées telles quelles.
join() { local out="" item; for item in "$@"; do out="${out:+$out, }$item"; done; echo "$out"; }
if [[ ${#FAILED[@]} -gt 0 ]]; then
  status failed "Construction de Nova Studio en échec : $(join "${FAILED[@]}") (voir logs/native.log)"
  exit 1
fi
if [[ ${#DONE[@]} -gt 0 ]]; then
  MSG="Nova Studio $VERSION construite : $(join "${DONE[@]}")"
  [[ ${#SKIPPED[@]} -gt 0 ]] && MSG="$MSG ; pas construite : $(join "${SKIPPED[@]}")"
else
  MSG="Rien à construire : $(join "${SKIPPED[@]}")"
fi
status ok "$MSG"
exit 0
