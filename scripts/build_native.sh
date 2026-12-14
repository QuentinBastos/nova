#!/usr/bin/env bash
# Construit Nova Studio (native_app/) sur la machine maison et la publie pour les appareils :
#   ./scripts/build_native.sh            seulement si les sources de l'appli ont changé depuis la dernière fois
#   ./scripts/build_native.sh --force    même sans changement (ou avec des modifications non commitées)
# - Android : APK de version finale, signé par la clé de NOVA_ANDROID_KEYSTORE ou, sans elle, par la clé de
#   développement de cette machine (~/.android/debug.keystore) ; versionCode = 100000 + nombre de commits.
#   L'appli le télécharge et l'installe depuis Réglages > Nova Studio (backend/native.py, src/update.rs). Avec
#   <données>/firebase/google-services.json (ou NOVA_GOOGLE_SERVICES), l'APK reçoit les notifications (fcm.py).
# - Mac : si Nova Studio est installée dans Applications, elle est reconstruite puis mise à sa place (l'ancienne
#   gardée en « .old ») ; l'appli ouverte propose de se relancer. Signée par l'identité de NOVA_MAC_SIGN_IDENTITY
#   ou par « Nova Studio (local) » (scripts/mac_signing_identity.sh), sinon ad hoc.
# - Windows : l'installateur se construit dans la CI GitHub (.github/workflows/native-windows.yml) ; avec gh
#   connecté, il est récupéré ici pour les mêmes sources (en attendant la CI au besoin), puis servi comme l'APK.
# Manifeste dans <données>/native/manifest.json, état dans build-status.json, journal dans logs/native.log.
# Lancé par update.sh après une mise à jour qui touche native_app/, ou par Réglages > Nova Studio.
# Mac et Windows portent aussi un numéro de construction (« version_code », 100000 + nombre de commits, comme
# Android) : les empreintes des sources ne s'ordonnent pas, ce numéro dit laquelle est la plus récente.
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
# Signature de l'appli Mac : identité stable si elle est là, sinon ad hoc. macOS lie l'accès au micro à la signature :
# changer d'identité reconstruit l'appli Mac, même sans changement des sources. Identité présente mais inutilisable
# (trousseau verrouillé, accès à la clé à confirmer) : l'appli en place garde sa signature si ses sources n'ont pas
# changé ; sinon (ou avec --force), construction Mac en échec plutôt qu'une signature ad hoc qui ferait redemander
# le micro.
MAC_SIGN="-"
BUILD_MAC="$BUILD"
if [[ -n "$MAC_DEST" ]]; then
  MAC_SIGN="$(bash scripts/mac_signing_identity.sh --hash)"
  case $? in
    0) BUILD_MAC="$BUILD+sign-$(printf '%s' "$MAC_SIGN" | cut -c 1-8 | tr '[:upper:]' '[:lower:]')" ;;
    2)
      MAC_SIGN=""
      mac_built="$(built_for macos)"
      [[ "$mac_built" == "$BUILD" || "$mac_built" == "$BUILD+sign-"* ]] && BUILD_MAC="$mac_built"
      ;;
    *) MAC_SIGN="-" ;;
  esac
fi

# Windows : gh connecté à GitHub, dépôt « origin » sur GitHub (celui-là, même avec d'autres remotes), sources
# commitées (la CI ne construit que des commits).
WINDOWS_READY=""
REPO_SLUG="$(git remote get-url origin 2>/dev/null |
  sed -E 's#^(https://github\.com/|git@github\.com:|ssh://git@github\.com/)##; s#\.git$##')"
if [[ "$BUILD" != *-local && "$REPO_SLUG" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] && command -v gh >/dev/null &&
  gh auth status >/dev/null 2>&1; then
  WINDOWS_READY=1
fi

# Par plateforme : à construire si ses sources ont changé depuis sa dernière construction, ou si elle vient de
# devenir possible (SDK installé, appli Mac copiée dans Applications, gh connecté).
NEED_ANDROID=""
NEED_MAC=""
NEED_WINDOWS=""
[[ -n "$ANDROID_READY" && ( -n "$FORCE" || "$(built_for android)" != "$BUILD_ANDROID" ) ]] && NEED_ANDROID=1
[[ -n "$MAC_DEST" && ( -n "$FORCE" || "$(built_for macos)" != "$BUILD_MAC" ) ]] && NEED_MAC=1
[[ -n "$WINDOWS_READY" && "$(built_for windows)" != "$BUILD" ]] && NEED_WINDOWS=1
if [[ -z "$NEED_ANDROID" && -z "$NEED_MAC" && -z "$NEED_WINDOWS" ]]; then
  rm -f "$OUT/windows-pending"
  if [[ -n "$ANDROID_READY" || -n "$MAC_DEST" || -n "$WINDOWS_READY" ]]; then
    status ok "Nova Studio est déjà construite pour cette version ($VERSION)"
  else
    status ok "Rien à construire : ni outils Android, ni Nova Studio installée dans Applications"
  fi
  exit 0
fi
status running "Construction de Nova Studio $VERSION"

if [[ -n "$NEED_ANDROID" || -n "$NEED_MAC" ]]; then
  (cd native_app && { [[ -d node_modules ]] || npm ci --no-audit --no-fund; }) || {
    status failed "Outils de construction absents (npm ci dans native_app a échoué)"; exit 1; }
  command -v cargo >/dev/null || { status failed "Rust absent : brew install rustup && rustup default stable"; exit 1; }
fi

DONE=()
SKIPPED=()
PENDING=()
ANDROID_JSON="null"
MAC_JSON="null"
WINDOWS_JSON="null"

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
  if [[ -z "$MAC_SIGN" ]]; then
    echo "identité de signature inutilisable : voir ./scripts/mac_signing_identity.sh --check"
    return 1
  fi
  echo "signature Mac : ${MAC_SIGN/#-/ad hoc}"
  (cd native_app && NOVA_STUDIO_BUILD="$BUILD_MAC" NOVA_STUDIO_VERSION_CODE="$CODE" npx tauri build --bundles app \
    --config "{\"bundle\":{\"macOS\":{\"signingIdentity\":\"$MAC_SIGN\"}}}") || return 1
  built="native_app/src-tauri/target/release/bundle/macos/Nova Studio.app"
  [[ -d "$built" ]] || { echo "appli construite introuvable : $built"; return 1; }
  # Préparée à côté puis échangée : l'appli en place n'est jamais à moitié copiée ; l'ancienne reste en « .old ».
  rm -rf "$dest.new" && cp -R "$built" "$dest.new" || return 1
  rm -rf "$dest.old"
  if ! { mv "$dest" "$dest.old" && mv "$dest.new" "$dest"; }; then
    [[ -d "$dest" ]] || mv "$dest.old" "$dest"
    return 1
  fi
  MAC_JSON="{\"build\": \"$BUILD_MAC\", \"version\": \"$VERSION\", \"version_code\": $CODE, \"installed\": \"$dest\", \"at\": $(date +%s)}"
  DONE+=("Mac")
}

# ---------------------------------------------------------------- Windows
# Exécution de la CI pour ces sources (n'importe quel commit aux mêmes sources de l'appli : un commit qui ne touche
# pas native_app/ ne relance pas la CI), plus récente que $1 : « ok <id> » (réussie), « wait » (en cours),
# « failed » (échouée), rien s'il n'y en a pas.
windows_run() {
  gh run list -R "$REPO_SLUG" --workflow native-windows.yml --branch main --limit 30 \
    --json databaseId,headSha,status,conclusion 2>/dev/null | python3 -c '
import json, subprocess, sys
build, newer, state = sys.argv[1], int(sys.argv[2]), ""
for run in json.load(sys.stdin):          # du plus récent au plus ancien
    if run["databaseId"] <= newer:
        continue
    tree = subprocess.run(["git", "rev-parse", run["headSha"] + ":native_app"], capture_output=True, text=True)
    if tree.stdout.strip() != build:
        continue
    if run["status"] != "completed":
        state = "wait"
    elif run["conclusion"] == "success":
        print("ok %d" % run["databaseId"])
        sys.exit(0)
    elif run["conclusion"] in ("failure", "timed_out", "startup_failure") and not state:
        state = "failed"
print(state)' "$BUILD" "${1:-0}"
}

windows() {
  local found="" waited=0 newer=0 dispatched="" dir out sum size code=""
  if [[ -z "$WINDOWS_READY" ]]; then
    SKIPPED+=("Windows (gh non connecté à GitHub, ou modifications non commitées)")
    return 0
  fi
  [[ -n "$NEED_WINDOWS" ]] || return 0
  # La CI construit en 15 à 25 minutes après le push : attente d'au plus 40 minutes, puis nouvel essai à la
  # prochaine vérification des mises à jour (windows-pending, update.sh). Sans exécution pour ces sources, ou si
  # son installateur a expiré (gardé 90 jours), la CI est relancée une fois.
  while [[ $waited -lt 2400 ]]; do
    found="$(windows_run "$newer")"
    if [[ "$found" == ok* ]]; then
      dir="$(mktemp -d)"
      if gh run download -R "$REPO_SLUG" "${found#ok }" -n nova-studio-windows -D "$dir" &&
        [[ "$(cat "$dir/build.txt" 2>/dev/null)" == "$BUILD" && -f "$dir/nova-studio-windows.exe" ]]; then
        break
      fi
      rm -rf "$dir"
      echo "installateur de l'exécution ${found#ok } introuvable (expiré ?)"
      newer="${found#ok }"
      found=""
    fi
    if [[ "$found" == failed ]]; then
      SKIPPED+=("Windows (la CI Windows a échoué pour ces sources : voir GitHub Actions)")
      return 0
    fi
    if [[ -z "$found" ]]; then
      [[ -n "$dispatched" ]] || { gh workflow run native-windows.yml -R "$REPO_SLUG" --ref main && dispatched=1; } ||
        break
    fi
    status running "Nova Studio : attente de l'installateur Windows (CI GitHub)"
    sleep 60
    waited=$((waited + 60))
  done
  if [[ "$found" != ok* ]]; then
    PENDING+=("Windows (installateur pas encore construit par la CI GitHub)")
    touch "$OUT/windows-pending"
    return 0
  fi
  # Numéro de construction posé par la CI dans l'appli (version_code.txt) ; absent d'un installateur plus ancien.
  code="$(tr -cd '0-9' 2>/dev/null < "$dir/version_code.txt")"
  out="$OUT/nova-studio-windows.exe"
  if ! { cp "$dir/nova-studio-windows.exe" "$out.tmp" && mv "$out.tmp" "$out"; }; then
    rm -rf "$dir"
    return 1
  fi
  rm -rf "$dir" "$OUT/windows-pending"
  sum="$(shasum -a 256 "$out" | cut -d ' ' -f 1)"
  size="$(wc -c < "$out" | tr -d ' ')"
  WINDOWS_JSON="{\"build\": \"$BUILD\", \"version\": \"$VERSION\",${code:+ \"version_code\": $code,} \"file\": \"nova-studio-windows.exe\", \"size\": $size, \"sha256\": \"$sum\", \"at\": $(date +%s)}"
  DONE+=("Windows")
}

write_manifest() {  # $1 = nombre d'échecs ; « build » (sauter la prochaine fois) n'avance que sans échec
  python3 - "$OUT/manifest.json" "$BUILD" "$ANDROID_JSON" "$MAC_JSON" "$WINDOWS_JSON" "$1" <<'PY'
import json, sys, os
path, build = sys.argv[1], sys.argv[2]
android, mac, windows = (json.loads(a) for a in sys.argv[3:6])
failed = int(sys.argv[6])
try:
    current = json.load(open(path))
except Exception:
    current = {}
platforms = current.get("platforms") or {}
for name, entry in (("android", android), ("macos", mac), ("windows", windows)):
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
# Android et Mac publiés avant l'attente éventuelle de la CI pour Windows.
[[ "$MAC_JSON" != null ]] && write_manifest 1
windows || FAILED+=("Windows")
# Windows en attente : « build » n'avance pas, la prochaine vérification des mises à jour relance la récupération.
write_manifest "$(( ${#FAILED[@]} + ${#PENDING[@]} ))"

# Manifeste : les plateformes construites remplacent les anciennes, les autres sont gardées telles quelles.
join() { local out="" item; for item in "$@"; do out="${out:+$out, }$item"; done; echo "$out"; }
if [[ ${#FAILED[@]} -gt 0 ]]; then
  status failed "Construction de Nova Studio en échec : $(join "${FAILED[@]}") (voir logs/native.log)"
  exit 1
fi
# ${A[@]+"${A[@]}"} : un tableau vide sans erreur sous set -u avec le bash 3.2 de macOS.
if [[ ${#DONE[@]} -gt 0 ]]; then
  MSG="Nova Studio $VERSION construite : $(join "${DONE[@]}")"
elif [[ ${#SKIPPED[@]} -gt 0 && ${#PENDING[@]} -eq 0 ]]; then
  MSG="Rien à construire"
else
  MSG="Nova Studio $VERSION"
fi
[[ ${#SKIPPED[@]} -gt 0 ]] && MSG="$MSG ; pas construite : $(join ${SKIPPED[@]+"${SKIPPED[@]}"})"
[[ ${#PENDING[@]} -gt 0 ]] && MSG="$MSG ; en attente : $(join ${PENDING[@]+"${PENDING[@]}"})"
status ok "$MSG"
# Sources de l'appli changées pendant la construction (mise à jour arrivée pendant l'attente de la CI, refusée
# par le verrou) : une nouvelle construction, une fois le verrou rendu.
if [[ "$BUILD" != *-local && "$(git rev-parse HEAD:native_app 2>/dev/null)" != "$BUILD" ]]; then
  rm -rf "$OUT/.lock"
  trap - EXIT
  nohup bash "$REPO/scripts/build_native.sh" </dev/null >/dev/null 2>&1 &
fi
exit 0
