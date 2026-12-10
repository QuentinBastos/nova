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
if [[ "$OLD" == "$NEW" ]]; then
  status ok "Déjà à jour"
  exit 0
fi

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

status running "Mise à jour de $OLD vers $NEW : dépendances et interface"
if build; then
  status ok "Nova est passée de $OLD à $NEW"
  restart
  exit 0
fi

echo "!!! échec, retour à $OLD"
status running "Échec de la mise à jour : retour à $OLD"
git reset --hard "$OLD"
if build; then
  status rolled_back "La mise à jour vers $NEW a échoué : Nova est restée en $OLD (voir logs/update.log)"
else
  status failed "La mise à jour a échoué et le retour à $OLD aussi : voir logs/update.log"
fi
restart
exit 1
