"""Voix 100 % locale : faster-whisper (STT, GPU Apple si possible) et kokoro-onnx (TTS), chargés à la première demande."""

from __future__ import annotations

import asyncio
import importlib.util
import io
import logging
import platform
import re
from pathlib import Path
from typing import Any

from .config import VoiceCfg, expand

log = logging.getLogger("jarvis.voice")


def strip_markdown(text: str) -> str:
    text = re.sub(r"```.*?```", " (bloc de code) ", text, flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.M)
    text = re.sub(r"[*_~>|]+", "", text)
    text = re.sub(r"^\s*[-+]\s+", "", text, flags=re.M)
    return re.sub(r"\s+", " ", text).strip()


class Voice:
    def __init__(self, cfg: VoiceCfg):
        self.cfg = cfg
        self._stt: Any = None
        self._tts: Any = None
        self._stt_lock = asyncio.Lock()
        self._tts_lock = asyncio.Lock()

    def availability(self) -> dict[str, Any]:
        tts_files = expand(self.cfg.tts_model_path).is_file() and expand(self.cfg.tts_voices_path).is_file()
        return {
            "stt": importlib.util.find_spec("faster_whisper") is not None,
            "tts": importlib.util.find_spec("kokoro_onnx") is not None and tts_files,
        }

    async def _stt_model(self) -> Any:
        async with self._stt_lock:
            if self._stt is None:
                from faster_whisper import WhisperModel

                device = self.cfg.stt_device
                if device == "auto":
                    device = "mps" if platform.system() == "Darwin" and platform.machine() == "arm64" else "cpu"
                log.info("Chargement de Whisper %s (%s)…", self.cfg.stt_model, device)
                try:
                    compute = "float16" if device == "mps" else self.cfg.stt_compute_type
                    self._stt = await asyncio.to_thread(WhisperModel, self.cfg.stt_model, device=device,
                                                        compute_type=compute)
                except Exception:  # noqa: BLE001 - backend GPU expérimental : repli sur le processeur
                    log.exception("Whisper sur %s impossible, repli sur le processeur", device)
                    self._stt = await asyncio.to_thread(WhisperModel, self.cfg.stt_model, device="cpu",
                                                        compute_type=self.cfg.stt_compute_type)
            return self._stt

    async def _tts_model(self) -> Any:
        async with self._tts_lock:
            if self._tts is None:
                from kokoro_onnx import Kokoro

                log.info("Chargement de Kokoro…")
                self._tts = await asyncio.to_thread(
                    Kokoro, str(expand(self.cfg.tts_model_path)), str(expand(self.cfg.tts_voices_path)))
            return self._tts

    async def transcribe(self, audio: bytes, suffix: str = ".webm") -> str:
        model = await self._stt_model()

        def run() -> str:
            # Décodage maison : le décodeur de faster-whisper passe à av.open une option que
            # les PyAV récents refusent. On lui donne directement le signal 16 kHz mono.
            samples = decode_audio(audio)
            segments, _ = model.transcribe(samples, language=self.cfg.language, beam_size=1,
                                           vad_filter=True, condition_on_previous_text=False)
            return " ".join(s.text.strip() for s in segments).strip()

        return await asyncio.to_thread(run)

    async def synthesize(self, text: str) -> bytes:
        import soundfile as sf

        model = await self._tts_model()
        clean = strip_markdown(text)[:2000] or "Rien à lire."
        samples, rate = await asyncio.to_thread(
            model.create, clean, voice=self.cfg.tts_voice, speed=self.cfg.tts_speed, lang=self.cfg.tts_lang)
        buf = io.BytesIO()
        sf.write(buf, samples, rate, format="WAV")
        return buf.getvalue()

    async def preload(self) -> None:
        """Charge les deux modèles en tâche de fond (appelé quand l'utilisateur active la voix)."""
        avail = self.availability()
        if avail["stt"]:
            await self._stt_model()
        if avail["tts"]:
            await self._tts_model()


def suffix_for(content_type: str | None, filename: str | None) -> str:
    if filename and Path(filename).suffix:
        return Path(filename).suffix
    return {"audio/mp4": ".m4a", "audio/aac": ".m4a", "audio/ogg": ".ogg", "audio/wav": ".wav"}.get(
        (content_type or "").split(";")[0], ".webm")


def decode_audio(data: bytes, rate: int = 16000) -> "Any":
    """Tout format lu par FFmpeg (webm/opus, m4a, wav…) vers un tableau float32 mono à `rate` Hz."""
    import av
    import numpy as np

    chunks = []
    with av.open(io.BytesIO(data), mode="r") as container:
        resampler = av.AudioResampler(format="s16", layout="mono", rate=rate)
        for frame in container.decode(audio=0):
            for out in resampler.resample(frame):
                chunks.append(out.to_ndarray().reshape(-1))
        for out in resampler.resample(None):
            chunks.append(out.to_ndarray().reshape(-1))
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(chunks).astype(np.float32) / 32768.0
