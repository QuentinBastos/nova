"""Dictée : micro ouvert sans passer le téléphone en mode « appel » (mic.ts), et texte écrit pendant qu'on parle
(live.ts, voice.transcribe_live, POST /api/voice/stt?live=true)."""

import asyncio
import json
import shutil
import subprocess
import types
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from backend import voice
from backend.config import VoiceCfg

STUDIO = Path(__file__).resolve().parent.parent / "livekit_app" / "components" / "studio"
NODE = shutil.which("node")


def _node(tmp_path, name: str, script: str):
    if not NODE:
        pytest.skip("Node requis")
    shutil.copy(STUDIO / name, tmp_path / name)
    (tmp_path / "essai.mts").write_text(script, encoding="utf-8")
    p = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout.strip().splitlines()[-1])


def test_micro_sans_annulation_d_echo_et_pas_celui_des_ecouteurs(tmp_path):
    got = _node(tmp_path, "mic.ts", """
import { MIC, builtInMic } from './mic.ts';
const m = (deviceId, label, kind = 'audioinput') => ({ deviceId, label, kind });
const mac = m('mac', 'MacBook Pro Microphone (Built-in)');
const pods = m('pods', 'AirPods Pro de Camille (Bluetooth)');
console.log(JSON.stringify({
  echo: MIC.echoCancellation,
  airpods: builtInMic([m('default', 'Default - AirPods Pro de Camille (Bluetooth)'), pods, mac]),
  safari: builtInMic([pods, m('mac', 'Micro MacBook Air')]),
  machine: builtInMic([m('default', 'Default - MacBook Pro Microphone (Built-in)'), pods, mac]),
  usb: builtInMic([m('default', 'Default - Yeti Stereo Microphone'), mac]),
  sansNom: builtInMic([m('', ''), m('', '')]),
  sansAutre: builtInMic([m('default', 'Default - AirPods'), pods]),
  sortie: builtInMic([m('default', 'AirPods', 'audiooutput'), mac]),
  aucun: builtInMic([]),
}));
""")
    assert got == {"echo": False, "airpods": "mac", "safari": "mac", "machine": None, "usb": None, "sansNom": None,
                   "sansAutre": None, "sortie": None, "aucun": None}


def test_texte_en_direct(tmp_path):
    got = _node(tmp_path, "live.ts", """
import { LiveText, nextTry } from './live.ts';
const l = new LiveText();
const seg = (end, text) => ({ end, text });
const out = [];
const say = (duration, ...segments) => out.push([l.take({ segments, duration }), l.from]);
say(1, seg(1, 'Bonjour Nova...'));
say(2, seg(2, ' Bonjour Nova, rappelle-moi… '));
say(3);                                                             // un blanc n'efface rien
say(9, seg(5, 'Bonjour Nova, rappelle-moi demain.'), seg(9, 'Et ajoute du'));
say(12, seg(5, 'Bonjour Nova, rappelle-moi demain.'), seg(12, 'Et ajoute du lait.'));
say(14, seg(14, 'Et ajoute du lait à la liste.'));                   // repris après la phrase gardée
console.log(JSON.stringify({ out,
  premier: nextTry(9000, 9700, 1), lent: nextTry(4000, 9000, 2), court: nextTry(800, 2000, 3),
  long: nextTry(900, 100000, 40) }));
""")
    assert got["out"] == [
        ["Bonjour Nova", 0], ["Bonjour Nova, rappelle-moi", 0], ["Bonjour Nova, rappelle-moi", 0],
        ["Bonjour Nova, rappelle-moi demain. Et ajoute du", 0],
        ["Bonjour Nova, rappelle-moi demain. Et ajoute du lait.", 5],
        ["Bonjour Nova, rappelle-moi demain. Et ajoute du lait à la liste.", 5]]
    assert got["premier"] == 400 and got["lent"] is None and got["court"] == 400 and got["long"] == 3000


@pytest.fixture
def whisper(monkeypatch):
    """Whisper factice : une phrase par seconde de son reçu, et la durée de ce qu'on lui donne."""
    heard: list[float] = []

    class Model:
        def transcribe(self, samples, **_):
            seconds = len(samples) / 16000
            heard.append(seconds)
            return iter([types.SimpleNamespace(end=float(i + 1), text=f" mot{i} ") for i in range(int(seconds))]), None

    async def model(self):
        return Model()
    monkeypatch.setattr(voice.Voice, "_stt_model", model)
    return heard


def test_transcription_en_cours_depuis_la_derniere_phrase(whisper, monkeypatch):
    monkeypatch.setattr(voice, "decode_audio", lambda data: [0.0] * 16000 * 5)
    v = voice.Voice(VoiceCfg())
    out = asyncio.run(v.transcribe_live(b"x", 3))
    assert out == {"segments": [{"end": 4.0, "text": "mot0"}, {"end": 5.0, "text": "mot1"}], "duration": 5.0}
    assert whisper == [2.0]                                   # seulement ce qui suit la 3e seconde
    assert asyncio.run(v.transcribe_live(b"x", 4.9))["segments"] == []
    assert asyncio.run(v.transcribe_live(b"x", 99))["segments"] == []
    assert len(asyncio.run(v.transcribe_live(b"x", -5))["segments"]) == 5
    assert whisper == [2.0, 5.0]
    assert asyncio.run(v.transcribe(b"x")) == "mot0 mot1 mot2 mot3 mot4"   # la transcription finale : tout


def test_debut_d_enregistrement_illisible(whisper, monkeypatch):
    def illisible(data):
        raise ValueError("Invalid data found when processing input")
    monkeypatch.setattr(voice, "decode_audio", illisible)
    assert asyncio.run(voice.Voice(VoiceCfg()).transcribe_live(b"x")) == {"segments": [], "duration": 0.0}
    with pytest.raises(ValueError):                           # la dictée finie, elle, dit son échec
        asyncio.run(voice.Voice(VoiceCfg()).transcribe(b"x"))


def test_route_en_direct(whisper, monkeypatch):
    from backend import main

    monkeypatch.setattr(voice, "decode_audio", lambda data: [0.0] * 16000 * 2)
    monkeypatch.setattr(voice.Voice, "availability", lambda self: {"stt": True, "tts": False})
    c = TestClient(main.app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420", headers={"X-Nova": "1"})
    audio = {"audio": ("dictee.webm", b"x", "audio/webm")}
    assert c.post("/api/voice/stt?live=true&start=1", files=audio).json() == {
        "segments": [{"end": 2.0, "text": "mot0"}], "duration": 2.0}
    assert c.post("/api/voice/stt", files=audio).json() == {"text": "mot0 mot1"}


def test_prechargement_de_whisper_seul(monkeypatch):
    """Dictée écrite par macOS : Whisper se charge pendant qu'on parle, sans la synthèse vocale ni les modèles du chat."""
    calls = []
    service = voice.Voice(VoiceCfg())
    monkeypatch.setattr(service, "availability", lambda: {"stt": True, "tts": True})

    async def stt():
        calls.append("stt")
        raise RuntimeError("mémoire")   # un échec ne remonte pas : la transcription le dira

    async def tts():
        calls.append("tts")

    monkeypatch.setattr(service, "_stt_model", stt)
    monkeypatch.setattr(service, "_tts_model", tts)
    asyncio.run(service.preload_stt())
    assert calls == ["stt"]
    monkeypatch.setattr(service, "availability", lambda: {"stt": False, "tts": True})
    asyncio.run(service.preload_stt())
    assert calls == ["stt"]
