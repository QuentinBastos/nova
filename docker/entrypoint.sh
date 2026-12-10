#!/bin/sh
# Backend (127.0.0.1:8420, relancé s'il s'arrête : l'assistant de configuration le redémarre) et interface
# (0.0.0.0:8430 dans le conteneur ; docker-compose.yml ne la publie que sur 127.0.0.1 de l'hôte).
set -u
mkdir -p /data/.nova /data/NovaMemory
chmod 700 /data/.nova
# Fuseau de la maison (TZ de docker-compose.yml) : /etc/localtime aussi, que Nova lit pour donner le fuseau au
# téléphone (sinon il resterait en UTC alors que l'heure du backend suit TZ).
tz="${TZ:-}"; tz="${tz#:}"
case "$tz" in *..*) tz="" ;; esac
if [ -n "$tz" ] && [ -f "/usr/share/zoneinfo/$tz" ]; then
  ln -sf "/usr/share/zoneinfo/$tz" /etc/localtime
  echo "$tz" > /etc/timezone
fi

(
  cd /app || exit 1
  while true; do
    python -m uvicorn backend.main:app --host 127.0.0.1 --port 8420 --no-access-log
    echo "backend arrêté (code $?), relance dans 2 s" >&2
    sleep 2
  done
) &

cd /app/livekit_app || exit 1
exec node node_modules/next/dist/bin/next start -H 0.0.0.0 -p 8430
