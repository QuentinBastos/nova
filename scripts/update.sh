#!/usr/bin/env bash
# Mise à jour de Nova (macOS, Linux), lancée par Réglages > « Mettre à jour » ou à la main :
#   ./scripts/update.sh
# Récupère la dernière version (avance rapide seulement), met à jour les dépendances, reconstruit
# l'interface, relance les services. Si une étape échoue, revient à la version d'avant et la reconstruit.
#   ./scripts/update.sh --rollback
# Défait la dernière mise à jour réussie (Réglages > « Revenir à la version précédente ») : seulement si Nova
# est toujours exactement sur la version qu'elle a installée. Même reconstruction, mêmes garde-fous.
# État dans <données>/update-status.json, version d'avant dans <données>/update-previous.json, journal dans
# <données>/logs/update.log.
set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DATA="${NOVA_DATA_DIR:-$HOME/.nova}"
mkdir -p "$DATA/logs"
LOG="$DATA/logs/update.log"
STATUS="$DATA/update-status.json"
PREVIOUS="$DATA/update-previous.json"
MODE="update"
[[ "${1:-}" == "--rollback" ]] && MODE="rollback"
export GIT_TERMINAL_PROMPT=0   # jamais de demande d'identifiants : personne ne la verrait
export GIT_OPTIONAL_LOCKS=0    # git status sans verrou : un commit lancé en même temps n'échoue pas
PNPM="pnpm@9.15.9"
export PATH="$HOME/.local/bin:$HOME/.local/share/nova/node/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
# node d'un gestionnaire de versions (volta, fnm, nvm) absent du PATH du service qui lance ce script : npx en a besoin.
if ! command -v node >/dev/null; then
  for dir in "$HOME/.volta/bin" "$HOME/.local/share/fnm/aliases/default/bin" \
             "$HOME/Library/Application Support/fnm/aliases/default/bin" \
             "$(find "$HOME/.nvm/versions/node" -mindepth 2 -maxdepth 2 -name bin 2>/dev/null | sort -V | tail -n 1)"; do
    if [[ -n "$dir" && -x "$dir/node" ]]; then PATH="$dir:$PATH"; break; fi
  done
fi
cd "$REPO" || exit 1

status() {  # état, message. pid : le backend sait si ce script tourne encore (tué en route, il n'écrit plus rien)
  printf '{"state": "%s", "action": "%s", "pid": %s, "from": "%s", "to": "%s", "at": %s, "message": "%s"}\n' \
    "$1" "$MODE" "$$" "${OLD:-}" "$(git rev-parse --short HEAD 2>/dev/null)" "$(date +%s)" "$(printf '%s' "$2" | tr "\"\\\\" "''")" > "$STATUS"
}
exec >>"$LOG" 2>&1
echo "=== $(date '+%F %T') $([[ $MODE == rollback ]] && echo "retour à la version précédente" || echo "mise à jour")"

OLD="$(git rev-parse --short HEAD)"
status running "$([[ $MODE == rollback ]] && echo "Retour à la version précédente" || echo "Récupération de la dernière version")"

if [[ -n "$(git status --porcelain --untracked-files=no)" ]]; then
  status failed "Modifications locales non commitées : $([[ $MODE == rollback ]] && echo "retour" || echo "mise à jour") annulé$([[ $MODE == rollback ]] || echo "e")"
  exit 1
fi

if [[ $MODE == rollback ]]; then
  # Version d'avant la dernière mise à jour réussie, si Nova est toujours exactement sur celle qu'elle a installée.
  TARGET="$(sed -n 's/.*"from": *"\([0-9a-f]*\)".*/\1/p' "$PREVIOUS" 2>/dev/null)"
  INSTALLED="$(sed -n 's/.*"to": *"\([0-9a-f]*\)".*/\1/p' "$PREVIOUS" 2>/dev/null)"
  if [[ -z "$TARGET" || -z "$INSTALLED" ]] || [[ "$(git rev-parse HEAD)" != "$(git rev-parse --verify -q "$INSTALLED^{commit}")" ]]; then
    status failed "Pas de version précédente : Nova a changé depuis la dernière mise à jour, retour annulé"
    exit 1
  fi
  if ! git merge-base --is-ancestor "$TARGET" HEAD; then
    status failed "La version $TARGET n'est pas une version d'avant : retour annulé"
    exit 1
  fi
  if ! git reset -q --hard "$TARGET" || [[ "$(git rev-parse HEAD)" != "$(git rev-parse --verify -q "$TARGET^{commit}")" ]]; then
    status failed "Retour impossible : git reset a échoué (dépôt verrouillé ?), rien n'a changé (voir logs/update.log)"
    exit 1
  fi
else
  # Le service n'a pas ton agent SSH : adresse HTTPS d'abord (identifiants de gh, dépôt privé compris), puis origin.
  URL="$(git remote get-url origin)"
  HTTPS="${URL/git@github.com:/https://github.com/}"
  BRANCH="$(git rev-parse --abbrev-ref HEAD)"
  # Réseau qui pend : abandon au lieu de bloquer Nova (qui refuse les nouveaux tours pendant une mise à jour).
  FETCH=(git -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=30 fetch -q)
  # Sans écraser un réglage de l'utilisateur (core.sshCommand : clé, agent), que la variable remplacerait.
  if [[ -z "$(git config core.sshCommand || true)" ]]; then
    export GIT_SSH_COMMAND="${GIT_SSH_COMMAND:-ssh -o ConnectTimeout=20 -o BatchMode=yes}"
  fi
  "${FETCH[@]}" "$HTTPS" "$BRANCH" || "${FETCH[@]}" origin "$BRANCH" || {
    status failed "Dépôt injoignable : mise à jour annulée (voir logs/update.log)"; exit 1; }
  if ! git merge --ff-only FETCH_HEAD; then
    # Commits locaux (avance rapide impossible), ou fichier non suivi que la nouvelle version écraserait, etc.
    if git merge-base --is-ancestor HEAD FETCH_HEAD; then
      status failed "Mise à jour impossible : git merge a échoué (fichier local en conflit ?), rien n'a changé (voir logs/update.log)"
    else
      status failed "La version locale a divergé (commits locaux) : mise à jour annulée (voir logs/update.log)"
    fi
    exit 1
  fi
fi
NEW="$(git rev-parse --short HEAD)"

build() {
  # La voix (faster-whisper) n'est réinstallée que si elle l'était déjà.
  if .venv/bin/python -c "import faster_whisper" 2>/dev/null; then uv sync --frozen --extra voice; else uv sync --frozen; fi ||
    { echo "!!! uv sync --frozen a échoué (uv.lock du dépôt incohérent ?)"; return 1; }
  (cd livekit_app && npx --yes "$PNPM" install --frozen-lockfile && npx --yes "$PNPM" build) || return 1
  # --frozen : le uv.lock du dépôt tel quel. Un uv sync qui le réécrirait laisserait une modification locale,
  # et la mise à jour suivante serait refusée.
  if [[ -d voice_agent/.venv ]]; then
    (cd voice_agent && uv sync --frozen) || { echo "!!! voice_agent : uv sync --frozen a échoué (uv.lock du dépôt incohérent ?)"; return 1; }
  fi
  .venv/bin/python -c "import backend.main" || return 1
}

restart() {
  [[ -n "${NOVA_UPDATE_NO_RESTART:-}" ]] && { echo "(services non relancés : NOVA_UPDATE_NO_RESTART)"; return; }
  # L'agent vocal n'est relancé que s'il tourne (la voix reste éteinte tant que son interrupteur l'est).
  # La voix d'abord : relancer l'agent (le backend) peut arrêter ce script, lancé depuis lui (même cgroup).
  if [[ "$(uname -s)" == Darwin ]]; then
    for n in voice ui agent; do launchctl kickstart -k "gui/$(id -u)/com.nova.$n" 2>/dev/null; done
  elif command -v systemctl >/dev/null; then
    systemctl --user try-restart nova-voice.service 2>/dev/null
    systemctl --user restart nova-ui.service nova-agent.service
  fi
}

app_rebuild() {  # Nova.app (barre des menus, macOS) : recompilée seulement si ses sources ont changé
  [[ -n "${NOVA_UPDATE_NO_RESTART:-}" ]] && return 0   # install_mac.sh --app-only ferme et rouvre l'app
  [[ "$(uname -s)" == Darwin && -d "$HOME/Applications/Nova.app" ]] || return 0
  # Empreinte des sources de l'app installée (écrite par install_mac.sh) comparée à l'arbre courant, et non l'écart
  # OLD..NEW : une mise à jour faite par un ancien update.sh (sans recompilation) est rattrapée à la suivante.
  # Sans empreinte (app construite avant), l'app est recompilée une fois. Recompilée aussi quand l'identité de
  # signature change (scripts/mac_signing_identity.sh) : macOS lie l'accès au micro à la signature.
  local want have sign signed
  want="$(git rev-parse HEAD:macos_app 2>/dev/null)"
  have="$(cat "$HOME/Applications/Nova.app/Contents/Resources/source-tree" 2>/dev/null)"
  signed="$(cat "$HOME/Applications/Nova.app/Contents/Resources/signature" 2>/dev/null || echo -)"
  sign="$(bash scripts/mac_signing_identity.sh --hash 2>/dev/null)"
  case $? in
    0) ;;
    2) sign="$signed" ;;   # identité inutilisable : install_mac.sh échouerait, rien à rattraper pour elle seule
    *) sign="-" ;;
  esac
  [[ -n "$want" && "$want" == "$have" && "$sign" == "$signed" ]] && return 0
  status running "Recompilation de Nova.app"
  # swiftc passe avant toute suppression (set -e dans install_mac.sh) : un échec laisse l'ancienne app en place.
  if bash scripts/install_mac.sh --app-only; then
    MSG="$MSG (Nova.app recompilée)"
  else
    MSG="$MSG ; Nova.app n'a pas été recompilée : lance scripts/install_mac.sh --app-only"
  fi
}

native_rebuild() {  # Nova Studio (native_app/) : reconstruite en arrière-plan si ses sources ont changé
  [[ -n "${NOVA_UPDATE_NO_RESTART:-}" ]] && return 0
  [[ "$(uname -s)" == Darwin ]] || return 0
  # Rust de rustup (~/.cargo/bin) ou de Homebrew (rustup est « keg-only », hors du PATH des services) ; sans
  # Rust, gh connecté suffit pour l'installateur Windows (construit par la CI GitHub).
  command -v cargo >/dev/null || [[ -x "$HOME/.cargo/bin/cargo" || -x /opt/homebrew/opt/rustup/bin/cargo ]] ||
    { command -v gh >/dev/null && gh auth status >/dev/null 2>&1; } || return 0
  local want have
  want="$(git rev-parse HEAD:native_app 2>/dev/null)"
  have="$(sed -n 's/^ *"build": *"\([^"]*\)".*/\1/p' "$DATA/native/manifest.json" 2>/dev/null | head -n 1)"
  # L'empreinte publiée peut porter un suffixe (« +fcm-… » : projet Firebase de la construction).
  [[ -n "$want" && "${have%%+*}" != "$want" ]] || return 0
  # Détachée : la construction prend plusieurs minutes, Nova redémarre sans l'attendre (état dans
  # native/build-status.json, visible dans Réglages > Entretien).
  nohup bash scripts/build_native.sh </dev/null >/dev/null 2>&1 &
  MSG="$MSG ; Nova Studio se reconstruit en arrière-plan"
}

if [[ "$OLD" == "$NEW" ]]; then
  MSG="Déjà à jour"
  app_rebuild   # Nova.app laissée à une version précédente (ancien update.sh, git pull à la main) : rattrapée
  # Installateur Windows pas encore prêt dans la CI à la dernière construction : nouvel essai.
  [[ -f "$DATA/native/windows-pending" ]] && native_rebuild
  status ok "$MSG"
  exit 0
fi

status running "$([[ $MODE == rollback ]] && echo "Retour de $OLD à $NEW" || echo "Mise à jour de $OLD vers $NEW") : dépendances et interface"
if build; then
  if [[ $MODE == rollback ]]; then
    MSG="Nova est revenue de $OLD à $NEW"
    rm -f "$PREVIOUS"   # un seul retour : la version d'avant celle-ci n'est pas connue
  else
    MSG="Nova est passée de $OLD à $NEW"
    printf '{"from": "%s", "to": "%s", "at": %s}\n' "$OLD" "$NEW" "$(date +%s)" > "$PREVIOUS"
  fi
  # Avant restart : relancer le backend peut arrêter ce script. Un échec ici ne fait pas revenir en arrière.
  app_rebuild
  native_rebuild
  status ok "$MSG"
  restart
  exit 0
fi

echo "!!! échec, retour à $OLD"
WHAT="$([[ $MODE == rollback ]] && echo "Le retour à $NEW a échoué" || echo "La mise à jour vers $NEW a échoué")"
status running "Échec $([[ $MODE == rollback ]] && echo "du retour à $NEW" || echo "de la mise à jour") : retour à $OLD"
KEPT=""
# Des fichiers suivis ont pu changer pendant le build (session Claude, édition à la main) : reset --hard les
# effacerait. On les met de côté dans git stash ; si c'est impossible, pas de retour arrière.
if [[ -n "$(git status --porcelain --untracked-files=no)" ]]; then
  if git stash push -q -m "nova-update $(date '+%F %T') : modifications apparues pendant la mise à jour"; then
    KEPT=" ; modifications locales apparues pendant l'opération gardées dans git stash (git stash list)"
  else
    status failed "$WHAT ; des modifications locales sont apparues, retour arrière non fait (voir logs/update.log)"
    exit 1   # pas de restart : les services encore lancés sont ceux d'avant la mise à jour
  fi
fi
# Retour vérifié : un autre programme git (éditeur, terminal) peut tenir le verrou de l'index un instant. Sans
# retour réel, ne rien reconstruire ni relancer : les services encore lancés sont ceux d'avant.
back=0
for _ in 1 2 3 4 5; do
  if git reset --hard "$OLD" && [[ "$(git rev-parse HEAD)" == "$(git rev-parse "$OLD")" ]]; then back=1; break; fi
  sleep 2
done
if [[ $back == 0 ]]; then
  # « Revenir à la version précédente » doit pouvoir le faire ensuite (sinon « Pas de version précédente », et une
  # nouvelle mise à jour dirait « Déjà à jour » sur une version qui ne se construit pas).
  # (Mise à jour seulement : après un retour arrière raté, la version d'avant reste celle d'avant.)
  [[ "$MODE" == update ]] && \
    printf '{"from": "%s", "to": "%s", "at": %s}\n' "$OLD" "$(git rev-parse --short HEAD)" "$(date +%s)" > "$PREVIOUS"
  status failed "$WHAT, et le retour à $OLD n'a pas pu se faire (git occupé ?) : Nova tourne encore sur l'ancienne version, relance la mise à jour ou « Revenir à la version précédente » (voir logs/update.log)$KEPT"
  exit 1
fi
if build; then
  status rolled_back "$WHAT : Nova est restée en $OLD (voir logs/update.log)$KEPT"
  restart
else
  # L'ancienne version ne se construit plus non plus (dépendance disparue, disque plein) : pas de relance, qui
  # remplacerait le backend encore en mémoire par un qui ne démarre pas, et le Studio ne pourrait plus rien dire.
  status failed "$WHAT, et la reconstruction de $OLD aussi : Nova n'a pas été relancée, voir logs/update.log$KEPT"
fi
exit 1
