"""Lit des paragraphes avec un modèle de mlx-audio (Apple Silicon), dans l'environnement Python de mlx-audio
(scripts/install_voice_mlx.sh), lancé par backend/flash.py pour le flash info parlé :

    <python de mlx-audio> scripts/tts_mlx.py sortie.wav < {"model": …, "voice": …, "parts": […], "pause": 0.6}

Écrit un WAV 16 bits mono et rend {"seconds": …} sur la sortie standard. Un processus par bulletin : le modèle
(≈ 8 Go pour Voxtral) quitte la mémoire dès la fin de la lecture."""

import json
import sys
import wave

import numpy as np
from mlx_audio.tts.utils import load


def main() -> None:
    job = json.load(sys.stdin)
    model = load(job["model"])
    chunks: list[np.ndarray] = []
    rate = 24000
    for part in job["parts"]:
        if not part.strip():
            continue
        for result in model.generate(text=part, voice=job.get("voice") or None, verbose=False):
            chunks.append(np.asarray(result.audio, dtype=np.float32).reshape(-1))
            rate = result.sample_rate
        chunks.append(np.zeros(int(rate * float(job.get("pause", 0.6))), dtype=np.float32))
    audio = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2")
    with wave.open(sys.argv[1], "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(pcm.tobytes())
    print(json.dumps({"seconds": round(len(audio) / rate, 1)}))


if __name__ == "__main__":
    main()
