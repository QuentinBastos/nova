#!/usr/bin/env bash
# Contrôle granulaire des services Jarvis (aucun serveur lourd ne démarre automatiquement).
#   ./scripts/jarvis_power.sh status [all|studio|ollama|voice]
#   ./scripts/jarvis_power.sh on|off|toggle [all|studio|ollama|voice]
#   ./scripts/jarvis_power.sh disable-openclaw
set -uo pipefail

DOMAIN="gui/$(id -u)"
AGENTS="$HOME/Library/LaunchAgents"
STUDIO_LABELS=(com.jarvis.agent com.jarvis.ui)
OLLAMA_LABELS=(com.jarvis.ollama)
VOICE_LABELS=(com.jarvis.livekit com.jarvis.voice)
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

is_running() { launchctl print "$DOMAIN/$1" >/dev/null 2>&1; }

group_on() {
  for label in $(labels_for "${1:-all}"); do
    if is_running "$label"; then return 0; fi
  done
  return 1
}

off_labels() {
  local targets=("$@")
  for label in "${targets[@]}"; do
    if [[ "$label" == "com.jarvis.ui" ]]; then
      pkill -f "user-data-dir=$HOME/.jarvis/chrome-profile" 2>/dev/null || true
    fi
    [[ -f "$AGENTS/$label.plist" ]] || continue
    launchctl disable "$DOMAIN/$label" 2>/dev/null || true
    launchctl bootout "$DOMAIN/$label" 2>/dev/null || true
  done
  for _ in $(seq 1 60); do
    local left=0
    for label in "${targets[@]}"; do is_running "$label" && left=1; done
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
    is_running "$label" || launchctl bootstrap "$DOMAIN" "$AGENTS/$label.plist"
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
    if group_on "$group"; then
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
  disable-openclaw)
    launchctl disable "$DOMAIN/ai.openclaw.gateway" 2>/dev/null || true
    launchctl bootout "$DOMAIN/ai.openclaw.gateway" 2>/dev/null || true
    echo disabled
    ;;
  *)
    echo "usage : $0 on|off|toggle|status [all|studio|ollama|voice|json]" >&2
    exit 2
    ;;
esac
