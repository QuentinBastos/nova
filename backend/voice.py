"""Voix 100 % locale : faster-whisper (STT, sur le GPU NVIDIA ou Apple si possible) et kokoro-onnx (TTS), chargés à la
première demande."""

from __future__ import annotations

import asyncio
import functools
import importlib.util
import io
import logging
import platform
import re
import threading
from pathlib import Path
from typing import Any

from .config import ROOT, VoiceCfg, expand

log = logging.getLogger("nova.voice")


def strip_markdown(text: str) -> str:
    text = re.sub(r"```.*?```", " (bloc de code) ", text, flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.M)
    text = re.sub(r"[*_~>|]+", "", text)
    text = re.sub(r"^\s*[-+]\s+", "", text, flags=re.M)
    return re.sub(r"\s+", " ", text).strip()


def _cuda_device_count() -> int:
    """Nombre de GPU NVIDIA que voit CTranslate2 (le moteur de faster-whisper) ; 0 s'il n'y en a pas ou sans CUDA."""
    try:
        import ctranslate2

        return int(ctranslate2.get_cuda_device_count())
    except Exception:  # noqa: BLE001 - pilote absent, bibliothèque sans CUDA : pas de GPU
        return 0


# Essai réel de Whisper sur le GPU, dans un processus à part : sans cuDNN 9, CTranslate2 appelle abort() (pas une
# exception Python) et ferait tomber tout le backend. Le résultat est gardé pour la durée du processus.
# Le nombre de bandes mel vient du modèle : 80 pour small, 128 pour large-v3 et large-v3-turbo.
_CUDA_PROBE = (
    "import numpy as np, ctranslate2 as c\n"
    "from faster_whisper import WhisperModel\n"
    "from backend.config import settings\n"
    "m = WhisperModel(settings.voice.stt_model, device='cuda', compute_type='float16')\n"
    "m.model.encode(c.StorageView.from_array(np.zeros((1, m.model.n_mels, 3000), np.float32)))\n"
)


@functools.lru_cache(maxsize=1)
def _cuda_probe() -> bool:
    import subprocess
    import sys

    try:
        done = subprocess.run([sys.executable, "-c", _CUDA_PROBE], cwd=ROOT, capture_output=True, timeout=300)
    except Exception:  # noqa: BLE001 - délai dépassé, Python introuvable : processeur
        return False
    if done.returncode != 0:
        log.warning("GPU NVIDIA vu mais Whisper n'y tourne pas (cuBLAS 12 / cuDNN 9 ?) : processeur. %s",
                    done.stderr.decode(errors="replace").strip()[-300:])
    return done.returncode == 0


# Voix locale absente (installée par l'option --voice des installateurs) : messages des routes de transcription et
# de synthèse.
STT_MISSING = ("Whisper non installé : relance l'installation avec la voix (scripts/install.sh --voice, ou "
               "install.ps1 -Voice sous Windows)")
TTS_MISSING = ("Kokoro non installé : relance l'installation avec la voix (scripts/install.sh --voice, ou "
               "install.ps1 -Voice sous Windows)")


def stt_device(requested: str, compute_type: str) -> tuple[str, str]:
    """(périphérique, type de calcul) de Whisper.

    « auto » : cuda si CTranslate2 voit un GPU NVIDIA et que Whisper y tourne vraiment (essai à part), mps sur un Mac Apple Silicon, sinon le processeur.
    Les GPU calculent en float16 ; le processeur garde `compute_type` (int8 par défaut).
    """
    device = (requested or "auto").strip().lower()
    if device == "auto":
        if platform.system() == "Darwin" and platform.machine() == "arm64":
            device = "mps"
        elif _cuda_device_count() > 0 and _cuda_probe():
            device = "cuda"
        else:
            device = "cpu"
    return device, ("float16" if device in ("cuda", "mps") else compute_type)


# Un seul Whisper en mémoire par (modèle, appareil, calcul) : la conversation vocale et les notes réglées sur le même
# modèle (large-v3-turbo) le partagent. Une deuxième copie coûtait ~1,7 Go sur un Mac (Metal). Le modèle accepte des
# appels venus de plusieurs fils à la fois (CTranslate2 les met en file).
_whispers: dict[tuple[Any, str, str, str], Any] = {}
_whispers_lock = threading.Lock()


def shared_whisper(name: str, device: str, compute_type: str) -> Any:
    """Whisper `name` chargé une fois (appel bloquant : depuis un fil). Un échec de chargement n'est pas retenu."""
    from faster_whisper import WhisperModel

    key = (WhisperModel, name, device, compute_type)
    with _whispers_lock:
        if key not in _whispers:
            _whispers[key] = WhisperModel(name, device=device, compute_type=compute_type)
        return _whispers[key]


def load_whisper(name: str, device: str, compute_type: str, cpu_compute_type: str) -> tuple[Any, str]:
    """(Whisper `name`, périphérique) : sur `device`, sinon sur le processeur si le GPU refuse (pilote, CUDA, cuDNN,
    Metal). Appel bloquant : depuis un fil. Sert à la conversation vocale et aux notes."""
    try:
        return shared_whisper(name, device, compute_type), device
    except Exception:
        if device == "cpu":
            raise
        log.exception("Whisper %s sur %s impossible, repli sur le processeur", name, device)
        return shared_whisper(name, "cpu", cpu_compute_type), "cpu"


def forget_whisper(model: Any) -> None:
    """Retire un Whisper qui ne sait pas calculer (GPU sans cuDNN…) : il ne resservira plus et sa mémoire part."""
    with _whispers_lock:
        for key in [k for k, m in _whispers.items() if m is model]:
            del _whispers[key]


class Voice:
    def __init__(self, cfg: VoiceCfg):
        self.cfg = cfg
        self._stt: Any = None
        self._stt_device = "cpu"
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
                device, compute = await asyncio.to_thread(stt_device, self.cfg.stt_device, self.cfg.stt_compute_type)
                log.info("Chargement de Whisper %s (%s, %s)…", self.cfg.stt_model, device, compute)
                self._stt, self._stt_device = await asyncio.to_thread(
                    load_whisper, self.cfg.stt_model, device, compute, self.cfg.stt_compute_type)
            return self._stt

    async def _stt_on_cpu(self) -> None:
        self._stt = await asyncio.to_thread(shared_whisper, self.cfg.stt_model, "cpu", self.cfg.stt_compute_type)
        self._stt_device = "cpu"

    async def _tts_model(self) -> Any:
        async with self._tts_lock:
            if self._tts is None:
                from kokoro_onnx import Kokoro

                log.info("Chargement de Kokoro…")
                self._tts = await asyncio.to_thread(
                    Kokoro, str(expand(self.cfg.tts_model_path)), str(expand(self.cfg.tts_voices_path)))
            return self._tts

    async def _segments(self, samples: Any) -> list[Any]:
        """Phrases entendues dans `samples` (16 kHz mono), sur le GPU puis, s'il ne sait pas calculer, le processeur."""
        model = await self._stt_model()
        device = self._stt_device

        def run(m: Any) -> list[Any]:
            segments, _ = m.transcribe(samples, language=self.cfg.language, beam_size=1,
                                       vad_filter=True, condition_on_previous_text=False)
            return list(segments)

        try:
            return await asyncio.to_thread(run, model)
        except Exception:
            if device == "cpu":
                raise
            # Un GPU peut charger le modèle puis échouer au calcul (cuDNN ou cuBLAS absents) : processeur.
            log.exception("Transcription sur %s impossible, repli sur le processeur", device)
            async with self._stt_lock:
                if self._stt is model:
                    forget_whisper(model)
                    await self._stt_on_cpu()
            return await asyncio.to_thread(run, self._stt)

    async def transcribe(self, audio: bytes, suffix: str = ".webm") -> str:
        # Décodage maison : le décodeur de faster-whisper passe à av.open une option que
        # les PyAV récents refusent. On lui donne directement le signal 16 kHz mono.
        samples = await asyncio.to_thread(decode_audio, audio)
        return " ".join(s.text.strip() for s in await self._segments(samples)).strip()

    async def transcribe_live(self, audio: bytes, start: float = 0) -> dict[str, Any]:
        """Dictée en cours : ce qui s'entend déjà dans un enregistrement pas fini, à partir de `start` secondes (ce
        qui précède est déjà écrit). Phrases avec leur fin, comptée depuis le début de l'enregistrement. Un début
        d'enregistrement pas encore lisible (en-tête seul) ne rend rien : l'essai suivant le lira."""
        try:
            samples = await asyncio.to_thread(decode_audio, audio)
        except Exception as exc:  # noqa: BLE001 - PyAV : une classe d'erreur par format
            log.debug("dictée en direct pas encore lisible : %s", exc)
            return {"segments": [], "duration": 0.0}
        duration = len(samples) / 16000
        start = min(max(start, 0.0), duration)
        rest = samples[int(start * 16000):]
        if len(rest) < 16000 * 0.3:
            return {"segments": [], "duration": duration}
        return {"segments": [{"end": round(start + s.end, 2), "text": s.text.strip()}
                             for s in await self._segments(rest)], "duration": duration}

    async def synthesize(self, text: str) -> bytes:
        import soundfile as sf

        model = await self._tts_model()
        clean = strip_markdown(text)[:2000] or "Rien à lire."
        samples, rate = await asyncio.to_thread(
            model.create, clean, voice=self.cfg.tts_voice, speed=self.cfg.tts_speed, lang=self.cfg.tts_lang)
        buf = io.BytesIO()
        sf.write(buf, samples, rate, format="WAV")
        return buf.getvalue()

    async def speak_parts(self, parts: list[str], pause_s: float = 0.6) -> tuple[Any, int]:
        """Lit chaque morceau (un paragraphe, un article) et les met bout à bout, séparés d'un court silence : un
        bulletin entier dépasse ce que synthesize() lit d'une traite. Rend (échantillons, fréquence)."""
        import numpy as np

        model = await self._tts_model()
        chunks: list[Any] = []
        rate = 24000
        for part in parts:
            clean = strip_markdown(part)[:2000]
            if not clean:
                continue
            samples, rate = await asyncio.to_thread(
                model.create, clean, voice=self.cfg.tts_voice, speed=self.cfg.tts_speed, lang=self.cfg.tts_lang)
            chunks += [samples, np.zeros(int(rate * pause_s), dtype=samples.dtype)]
        return (np.concatenate(chunks) if chunks else np.zeros(0, dtype="float32")), rate

    async def preload_stt(self) -> None:
        """Charge Whisper en tâche de fond ; un échec se dira à la transcription."""
        try:
            if self.availability()["stt"]:
                await self._stt_model()
        except Exception as exc:  # noqa: BLE001 - préchargement : rien ne dépend de lui
            log.warning("Préchargement de Whisper : %s", exc)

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


def decode_audio(data: bytes | Path, rate: int = 16000) -> Any:
    """Tout format lu par FFmpeg (webm/opus, m4a, wav…) vers un tableau float32 mono à `rate` Hz. Un chemin est lu
    au fil du décodage (enregistrement importé de 2 Go : pas copié en mémoire d'abord)."""
    import av
    import numpy as np

    chunks = []
    with av.open(io.BytesIO(data) if isinstance(data, bytes) else str(data), mode="r") as container:
        resampler = av.AudioResampler(format="s16", layout="mono", rate=rate)
        for frame in container.decode(audio=0):
            for out in resampler.resample(frame):
                chunks.append(out.to_ndarray().reshape(-1))
        for out in resampler.resample(None):
            chunks.append(out.to_ndarray().reshape(-1))
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(chunks).astype(np.float32) / 32768.0
