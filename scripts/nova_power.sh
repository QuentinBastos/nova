#!/usr/bin/env bash
# Contrôle granulaire des services Nova (aucun serveur lourd ne démarre automatiquement).
#   ./scripts/nova_power.sh status [all|studio|ollama|voice]
#   ./scripts/nova_power.sh on|off|toggle [all|studio|ollama|voice]
set -uo pipefail

DOMAIN="gui/$(id -u)"
AGENTS="$HOME/Library/LaunchAgents"
STUDIO_LABELS=(com.nova.agent com.nova.ui)
OLLAMA_LABELS=(com.nova.ollama)
VOICE_LABELS=(com.nova.livekit com.nova.voice)
ALL_LABELS=("${STUDIO_LABELS[@]}" "${OLLAMA_LABELS[@]}" "${VOICE_LABELS[@]}")

labels_for() {
  case "${1:-all}" in
    studio) echo "${STUDIO_LABELS[*]}" ;;
    ollama) echo "${OLLAMA_LABELS[*]}" ;;
    voice) echo "${VOICE_LABELS[*]}" ;;
    all) echo "${ALL_LABELS[*]}" ;;
    *) echo "groupe inconnu : $1 (attendu: all|studio|ollama|voice)" >&2; exit 2 ;;
  esac
}

# Chargé dans launchd (interrupteur allumé) ; « tourne » seulement avec un processus (« pid = » dans print) :
# un service chargé qui plante en boucle n'en a pas.
is_loaded() { launchctl print "$DOMAIN/$1" >/dev/null 2>&1; }
is_running() {  # sortie lue en entier : grep -q dans un tube ferait échouer print (SIGPIPE, pipefail)
  local out
  out="$(launchctl print "$DOMAIN/$1" 2>/dev/null)" || return 1
  grep -q '^[[:space:]]*pid = ' <<< "$out"
}

group_on() {  # au moins un service qui tourne (status)
  for label in $(labels_for "${1:-all}"); do
    if is_running "$label"; then return 0; fi
  done
  return 1
}

group_loaded() {  # au moins un service chargé (toggle : c'est l'état de l'interrupteur)
  for label in $(labels_for "${1:-all}"); do
    if is_loaded "$label"; then return 0; fi
  done
  return 1
}

off_labels() {
  local targets=("$@")
  for label in "${targets[@]}"; do
    if [[ "$label" == "com.nova.ui" ]]; then
      pkill -f "user-data-dir=$HOME/.nova/chrome-profile" 2>/dev/null || true
    fi
    [[ -f "$AGENTS/$label.plist" ]] || continue
    launchctl disable "$DOMAIN/$label" 2>/dev/null || true
    launchctl bootout "$DOMAIN/$label" 2>/dev/null || true
  done
  for _ in $(seq 1 60); do
    local left=0
    for label in "${targets[@]}"; do is_loaded "$label" && left=1; done
    (( left )) || break
    sleep 0.5
  done
  echo off
}

on_labels() {
  local targets=("$@")
  for label in "${targets[@]}"; do
    [[ -f "$AGENTS/$label.plist" ]] || continue
    launchctl enable "$DOMAIN/$label" 2>/dev/null || true
    is_loaded "$label" || launchctl bootstrap "$DOMAIN" "$AGENTS/$label.plist"
  done
  echo on
}

cmd="${1:-status}"
group="${2:-all}"

case "$cmd" in
  on)
    # shellcheck disable=SC2046
    on_labels $(labels_for "$group")
    ;;
  off)
    # shellcheck disable=SC2046
    off_labels $(labels_for "$group")
    ;;
  toggle)
    if group_loaded "$group"; then
      # shellcheck disable=SC2046
      off_labels $(labels_for "$group")
    else
      # shellcheck disable=SC2046
      on_labels $(labels_for "$group")
    fi
    ;;
  status)
    if [[ "$group" == "json" ]]; then
      s_studio=$(group_on studio && echo true || echo false)
      s_ollama=$(group_on ollama && echo true || echo false)
      s_voice=$(group_on voice && echo true || echo false)
      printf '{"studio":%s,"ollama":%s,"voice":%s}\n' "$s_studio" "$s_ollama" "$s_voice"
    else
      if group_on "$group"; then echo on; else echo off; fi
    fi
    ;;
  *)
    echo "usage : $0 on|off|toggle|status [all|studio|ollama|voice|json]" >&2
    exit 2
    ;;
esac
