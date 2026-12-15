#!/usr/bin/env bash
# Après une installation de zéro (CI, workflow « Installation ») : Nova répond-il ? Backend, interface, et
# l'assistant de premier lancement attendu sur une machine vierge. Sans service (systemd utilisateur absent sur
# certaines machines), Nova est lancé à la main comme l'indique l'installateur.
set -euo pipefail

repo="$(cd "$(dirname "$0")/.." && pwd)"
api="http://127.0.0.1:8420"
ui="http://127.0.0.1:8430"

wait_for() {
  for _ in $(seq 1 90); do curl -sf -o /dev/null "$1" && return 0; sleep 2; done
  return 1
}

if ! curl -sf -o /dev/null "$api/api/health"; then
  echo "Services non démarrés : lancement à la main"
  (cd "$repo" && nohup .venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8420 > /tmp/nova-backend.log 2>&1 &)
  node_bin="$(command -v node || echo "$HOME/.local/share/nova/node/bin/node")"
  (cd "$repo/livekit_app" && NOVA_UI_HOST=127.0.0.1 nohup "$node_bin" node_modules/next/dist/bin/next start -H 127.0.0.1 -p 8430 \
    > /tmp/nova-ui.log 2>&1 &)
fi

wait_for "$api/api/health" || { echo "Le backend ne répond pas"; cat /tmp/nova-backend.log 2>/dev/null || true; exit 1; }
curl -sf "$api/api/setup" | grep -q '"needed": *true' \
  || { echo "Assistant de premier lancement attendu sur une machine vierge"; curl -s "$api/api/setup"; exit 1; }
wait_for "$ui/" || { echo "L'interface ne répond pas"; cat /tmp/nova-ui.log 2>/dev/null || true; exit 1; }
echo "Nova installé : backend, interface et assistant de premier lancement répondent"
