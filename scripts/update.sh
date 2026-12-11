#!/usr/bin/env bash
# Mise à jour de Nova (macOS, Linux), lancée par Réglages > « Mettre à jour » ou à la main :
#   ./scripts/update.sh
# Récupère la dernière version (avance rapide seulement), met à jour les dépendances, reconstruit
# l'interface, relance les services. Si une étape échoue, revient à la version d'avant et la reconstruit.
# État dans <données>/update-status.json, journal dans <données>/logs/update.log.
set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DATA="${NOVA_DATA_DIR:-$HOME/.nova}"
mkdir -p "$DATA/logs"
LOG="$DATA/logs/update.log"
STATUS="$DATA/update-status.json"
PNPM="pnpm@9.15.9"
export PATH="$HOME/.local/bin:$HOME/.local/share/nova/node/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
cd "$REPO" || exit 1

status() {  # état, message
  printf '{"state": "%s", "from": "%s", "to": "%s", "at": %s, "message": "%s"}\n' \
    "$1" "${OLD:-}" "$(git rev-parse --short HEAD 2>/dev/null)" "$(date +%s)" "${2//\"/\'}" > "$STATUS"
}
exec >>"$LOG" 2>&1
echo "=== $(date '+%F %T') mise à jour"

OLD="$(git rev-parse --short HEAD)"
status running "Récupération de la dernière version"

if [[ -n "$(git status --porcelain --untracked-files=no)" ]]; then
  status failed "Modifications locales non commitées : mise à jour annulée"
  exit 1
fi
# Adresse HTTPS d'un dépôt GitHub public : pas besoin de clé SSH (le service n'a pas ton agent SSH).
URL="$(git remote get-url origin)"
HTTPS="${URL/git@github.com:/https://github.com/}"
BRANCH="$(git rev-parse --abbrev-ref HEAD)"
git fetch -q "$HTTPS" "$BRANCH" 2>/dev/null || git fetch -q origin "$BRANCH" || {
  status failed "Dépôt injoignable : mise à jour annulée"; exit 1; }
if ! git merge --ff-only FETCH_HEAD; then
  status failed "La version locale a divergé (commits locaux) : mise à jour annulée"
  exit 1
fi
NEW="$(git rev-parse --short HEAD)"

build() {
  # La voix (faster-whisper) n'est réinstallée que si elle l'était déjà.
  if .venv/bin/python -c "import faster_whisper" 2>/dev/null; then uv sync --frozen --extra voice; else uv sync --frozen; fi || return 1
  (cd livekit_app && npx --yes "$PNPM" install --frozen-lockfile && npx --yes "$PNPM" build) || return 1
  if [[ -d voice_agent/.venv ]]; then (cd voice_agent && uv sync) || return 1; fi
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
  # Sans empreinte (app construite avant), l'app est recompilée une fois.
  local want have
  want="$(git rev-parse HEAD:macos_app 2>/dev/null)"
  have="$(cat "$HOME/Applications/Nova.app/Contents/Resources/source-tree" 2>/dev/null)"
  [[ -n "$want" && "$want" == "$have" ]] && return 0
  status running "Recompilation de Nova.app"
  # swiftc passe avant toute suppression (set -e dans install_mac.sh) : un échec laisse l'ancienne app en place.
  if bash scripts/install_mac.sh --app-only; then
    MSG="$MSG (Nova.app recompilée)"
  else
    MSG="$MSG ; Nova.app n'a pas été recompilée : lance scripts/install_mac.sh --app-only"
  fi
}

if [[ "$OLD" == "$NEW" ]]; then
  MSG="Déjà à jour"
  app_rebuild   # Nova.app laissée à une version précédente (ancien update.sh, git pull à la main) : rattrapée
  status ok "$MSG"
  exit 0
fi

status running "Mise à jour de $OLD vers $NEW : dépendances et interface"
if build; then
  MSG="Nova est passée de $OLD à $NEW"
  # Avant restart : relancer le backend peut arrêter ce script. Un échec ici ne fait pas revenir en arrière.
  app_rebuild
  status ok "$MSG"
  restart
  exit 0
fi

echo "!!! échec, retour à $OLD"
status running "Échec de la mise à jour : retour à $OLD"
KEPT=""
# Des fichiers suivis ont pu changer pendant le build (session Claude, édition à la main) : reset --hard les
# effacerait. On les met de côté dans git stash ; si c'est impossible, pas de retour arrière.
if [[ -n "$(git status --porcelain --untracked-files=no)" ]]; then
  if git stash push -q -m "nova-update $(date '+%F %T') : modifications apparues pendant la mise à jour"; then
    KEPT=" ; modifications locales apparues pendant la mise à jour gardées dans git stash (git stash list)"
  else
    status failed "La mise à jour vers $NEW a échoué ; des modifications locales sont apparues, retour arrière non fait (voir logs/update.log)"
    exit 1   # pas de restart : les services encore lancés sont ceux d'avant la mise à jour
  fi
fi
git reset --hard "$OLD"
if build; then
  status rolled_back "La mise à jour vers $NEW a échoué : Nova est restée en $OLD (voir logs/update.log)$KEPT"
else
  status failed "La mise à jour a échoué et le retour à $OLD aussi : voir logs/update.log$KEPT"
fi
restart
exit 1
