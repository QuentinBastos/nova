"""Choix du périphérique de Whisper (voice.stt_device) et repli sur le processeur, sans GPU ni faster-whisper réels."""

import asyncio
import sys
import types

import pytest

from backend import voice
from backend.config import VoiceCfg


def _machine(monkeypatch, system: str, machine: str, cuda: int | None) -> None:
    monkeypatch.setattr(voice.platform, "system", lambda: system)
    monkeypatch.setattr(voice.platform, "machine", lambda: machine)
    if cuda is None:  # CTranslate2 absent (voix non installée)
        monkeypatch.setitem(sys.modules, "ctranslate2", None)
    else:
        fake = types.ModuleType("ctranslate2")
        fake.get_cuda_device_count = lambda: cuda  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "ctranslate2", fake)
    monkeypatch.setattr(voice, "_cuda_probe", lambda: True)   # Whisper tourne sur le GPU


@pytest.mark.parametrize("system, machine, cuda, expected", [
    ("Linux", "x86_64", 1, ("cuda", "float16")),
    ("Linux", "aarch64", 2, ("cuda", "float16")),
    ("Linux", "x86_64", 0, ("cpu", "int8")),
    ("Linux", "x86_64", None, ("cpu", "int8")),
    ("Windows", "AMD64", 1, ("cuda", "float16")),
    ("Darwin", "arm64", 0, ("mps", "float16")),
    ("Darwin", "x86_64", 0, ("cpu", "int8")),
])
def test_auto(monkeypatch, system, machine, cuda, expected):
    _machine(monkeypatch, system, machine, cuda)
    assert voice.stt_device("auto", "int8") == expected


def test_cuda_qui_plante(monkeypatch):
    _machine(monkeypatch, "Linux", "x86_64", 0)
    fake = types.ModuleType("ctranslate2")

    def boom() -> int:
        raise RuntimeError("pilote NVIDIA absent")

    fake.get_cuda_device_count = boom  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "ctranslate2", fake)
    assert voice.stt_device("auto", "int8") == ("cpu", "int8")


@pytest.mark.parametrize("requested, expected", [
    ("cpu", ("cpu", "int8")),
    ("cuda", ("cuda", "float16")),
    ("mps", ("mps", "float16")),
    ("CPU", ("cpu", "int8")),
    ("", ("cpu", "int8")),
])
def test_explicite(monkeypatch, requested, expected):
    _machine(monkeypatch, "Linux", "x86_64", 0)
    assert voice.stt_device(requested, "int8") == expected


class _Segment:
    text = " bonjour "


def _fake_whisper(monkeypatch, fail_load: set[str], fail_run: set[str]) -> list[tuple[str, str]]:
    """faster_whisper factice : note chaque chargement (périphérique, calcul) et échoue où on le demande."""
    loads: list[tuple[str, str]] = []

    class WhisperModel:
        def __init__(self, name, device, compute_type):
            loads.append((device, compute_type))
            if device in fail_load:
                raise RuntimeError(f"{device} indisponible")
            self.device = device

        def transcribe(self, samples, **_):
            if self.device in fail_run:
                raise RuntimeError("Library libcublas.so.12 is not found")
            return [_Segment()], None

    mod = types.ModuleType("faster_whisper")
    mod.WhisperModel = WhisperModel  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "faster_whisper", mod)
    monkeypatch.setattr(voice, "decode_audio", lambda data: [0.0])
    return loads


def test_repli_au_chargement(monkeypatch):
    _machine(monkeypatch, "Linux", "x86_64", 1)
    loads = _fake_whisper(monkeypatch, fail_load={"cuda"}, fail_run=set())
    v = voice.Voice(VoiceCfg())
    assert asyncio.run(v.transcribe(b"x")) == "bonjour"
    assert loads == [("cuda", "float16"), ("cpu", "int8")]


def test_repli_au_calcul(monkeypatch):
    _machine(monkeypatch, "Linux", "x86_64", 1)
    loads = _fake_whisper(monkeypatch, fail_load=set(), fail_run={"cuda"})
    v = voice.Voice(VoiceCfg())
    assert asyncio.run(v.transcribe(b"x")) == "bonjour"
    assert asyncio.run(v.transcribe(b"x")) == "bonjour"
    assert loads == [("cuda", "float16"), ("cpu", "int8")]


def test_processeur_sans_repli(monkeypatch):
    _machine(monkeypatch, "Linux", "x86_64", 0)
    _fake_whisper(monkeypatch, fail_load={"cpu"}, fail_run=set())
    with pytest.raises(RuntimeError):
        asyncio.run(voice.Voice(VoiceCfg()).transcribe(b"x"))


def test_gpu_vu_mais_inutilisable(monkeypatch):
    """Pilote NVIDIA présent mais cuDNN absent : l'essai à part échoue, Whisper reste sur le processeur."""
    _machine(monkeypatch, "Linux", "x86_64", 1)
    monkeypatch.setattr(voice, "_cuda_probe", lambda: False)
    assert voice.stt_device("auto", "int8") == ("cpu", "int8")


def test_conversation_et_notes_partagent_le_meme_whisper(monkeypatch):
    """Même modèle pour la conversation et les notes (large-v3-turbo) : chargé une fois, pas deux (~1,7 Go de plus
    sur un Mac) ; deux noms différents donnent deux modèles."""
    from backend import notes
    from backend.config import settings

    _machine(monkeypatch, "Darwin", "arm64", 0)
    names: list[str] = []

    class WhisperModel:
        def __init__(self, name, device, compute_type):
            names.append(name)

    mod = types.ModuleType("faster_whisper")
    mod.WhisperModel = WhisperModel  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "faster_whisper", mod)
    for name in ("large-v3-turbo", "small"):
        monkeypatch.setattr(notes, "_whisper", None)
        monkeypatch.setattr(settings.notes, "stt_model", "large-v3-turbo")
        v = voice.Voice(VoiceCfg(stt_model=name))
        talk = asyncio.run(v._stt_model())
        taken = asyncio.run(notes._model())
        assert (talk is taken) == (name == "large-v3-turbo")
    assert names == ["large-v3-turbo", "small"]


def test_notes_repli_sur_le_processeur_comme_la_conversation(monkeypatch):
    """Les notes passent par le même chargement que la conversation (voice.load_whisper) : GPU qui refuse, puis
    processeur ; et la conversation retrouve ensuite ce modèle du processeur sans le recharger."""
    from backend import notes
    from backend.config import settings

    _machine(monkeypatch, "Darwin", "arm64", 0)
    loads = _fake_whisper(monkeypatch, fail_load={"mps"}, fail_run=set())
    monkeypatch.setattr(notes, "_whisper", None)
    monkeypatch.setattr(settings.notes, "stt_model", "large-v3-turbo")
    assert asyncio.run(notes._model()) is not None
    assert loads == [("mps", "float16"), ("cpu", "int8")]
    v = voice.Voice(VoiceCfg(stt_model="large-v3-turbo"))
    asyncio.run(v._stt_model())
    assert v._stt_device == "cpu" and loads == [("mps", "float16"), ("cpu", "int8"), ("mps", "float16")]
