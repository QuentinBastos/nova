#!/usr/bin/env bash
# Voix du flash info parlé plus naturelle que Kokoro : Voxtral (Mistral, 4 milliards de paramètres, voix françaises
# fr_female et fr_male) par mlx-audio, sur un Mac Apple Silicon (16 Go de mémoire au moins : ~8 Go pendant la
# lecture, rendus aussitôt après). Environnement Python à part (~/.nova/tts-mlx) : ses dépendances ne touchent pas
# celles de Nova. Le modèle (~8 Go) est téléchargé ici, une fois : au moment du flash, rien ne part sur le réseau.
# Licence des poids de Voxtral : CC BY-NC 4.0 (usage non commercial).
#   ./scripts/install_voice_mlx.sh                  Voxtral, voix fr_female
#   ./scripts/install_voice_mlx.sh fr_male          autre voix
# Puis, dans config.local.yaml :  voice: { flash_voice: fr_female }  et relance de Nova.
set -euo pipefail

VOICE="${1:-fr_female}"
MODEL="${NOVA_FLASH_MODEL:-mlx-community/Voxtral-4B-TTS-2603-mlx-bf16}"
ENV_DIR="${NOVA_DATA_DIR:-$HOME/.nova}/tts-mlx"
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [[ "$(uname -s)" != Darwin || "$(uname -m)" != arm64 ]]; then
  echo "mlx-audio ne tourne que sur un Mac Apple Silicon : le flash garde la voix Kokoro." >&2
  exit 1
fi
command -v uv >/dev/null || { echo "uv introuvable (brew install uv)" >&2; exit 1; }

echo "→ environnement $ENV_DIR"
uv venv --quiet --allow-existing --python 3.12 "$ENV_DIR"
VIRTUAL_ENV="$ENV_DIR" uv pip install --quiet -U "mlx-audio[tts]" "mistral-common[audio]>=1.13"

echo "→ modèle $MODEL (~8 Go la première fois)"
"$ENV_DIR/bin/python" -c 'import sys; from huggingface_hub import snapshot_download; snapshot_download(sys.argv[1])' "$MODEL"

echo "→ essai de lecture"
out="${TMPDIR:-/tmp}/nova-voix-$$.wav"
printf '{"model": "%s", "voice": "%s", "parts": ["Bonjour, voici ton flash info."]}' "$MODEL" "$VOICE" |
  HF_HUB_OFFLINE=1 "$ENV_DIR/bin/python" "$REPO/scripts/tts_mlx.py" "$out"
echo "Voix prête ($out). Dans config.local.yaml :"
echo "  voice:"
echo "    flash_voice: $VOICE"
echo "puis relance Nova (le flash la prend, Kokoro reste en repli)."
