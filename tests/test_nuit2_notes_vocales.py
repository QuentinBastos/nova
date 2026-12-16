"""Notes vocales : file de traitement, erreurs montrées à l'utilisateur, reprise après un redémarrage ou une
restauration. Jamais de vrai modèle Whisper ni d'IA : transcription et rédaction sont simulées (la CI n'a ni GPU, ni
l'extra « voice », ni réseau pour télécharger un modèle). Les tests qui décodent un vrai fichier demandent PyAV.

Les tests marqués xfail(strict=True) décrivent un bogue encore présent : ils passeront (et feront échouer la suite,
pour qu'on enlève la marque) une fois le bogue corrigé."""

import asyncio
from pathlib import Path

import numpy as np
import pytest

from backend import notes
from backend.config import settings

FIXTURES = Path(__file__).resolve().parent.parent / "e2e" / "fixtures"


@pytest.fixture(autouse=True)
def file_vide():
    """Chaque test part d'une file vide (la file est un singleton du module)."""
    notes._queue = None
    notes._waiting.clear()
    yield
    notes._queue = None
    notes._waiting.clear()


@pytest.fixture
def rec():
    """Note au micro avec un morceau d'audio reçu, effacée pour de bon à la fin."""
    meta = notes.create("Cours de test : la photosynthèse", "Biologie")
    nid = meta["id"]
    notes.add_chunk(nid, 0, b"audio")
    yield nid
    for where in (notes.root(), notes.trash_root()):
        if (where / nid).exists():
            try:
                notes._update(nid, step="done")
                notes.delete(nid)
            except (notes.NoteNotFound, ValueError):
                pass
    try:
        notes.purge(nid)
    except notes.NoteNotFound:
        pass


def _run(nid):
    asyncio.run(notes.process(nid))


def _samples(seconds):
    return lambda _src: np.zeros(int(16000 * seconds), dtype=np.float32)


class _Seg:
    def __init__(self, start, end, text):
        self.start, self.end, self.text = start, end, text


class _FakeModel:
    def __init__(self, segments, on_transcribe=None):
        self.segments = segments
        self.on_transcribe = on_transcribe

    def transcribe(self, samples, **_kw):
        if self.on_transcribe:
            self.on_transcribe()
        return iter([_Seg(*s) for s in self.segments]), None


def _model(fake):
    async def get():
        return fake
    return get


async def _no_model():
    raise AssertionError("Whisper ne doit pas être chargé")


# ---------------------------------------------------------------- erreurs avant et pendant la transcription
def test_moins_d_une_seconde_erreur_sans_charger_whisper(rec, monkeypatch):
    monkeypatch.setattr(notes, "prepare_audio", _samples(0.3))
    monkeypatch.setattr(notes, "_model", _no_model)
    notes.finish(rec)
    _run(rec)
    meta = notes.read(rec)
    assert meta["step"] == "error" and meta["error"] == "Enregistrement vide ou illisible"
    assert meta["duration_s"] == 0.3


def test_silence_aucune_parole(rec, monkeypatch):
    monkeypatch.setattr(notes, "prepare_audio", _samples(5))
    monkeypatch.setattr(notes, "_model", _model(_FakeModel([(0.0, 1.0, "   ")])))
    notes.finish(rec)
    _run(rec)
    meta = notes.read(rec)
    assert meta["step"] == "error" and meta["error"] == "Aucune parole reconnue dans l'enregistrement"
    assert not (notes.root() / rec / "transcription.md").exists()


def test_redaction_sans_ia_erreur_claire_transcription_gardee(rec, monkeypatch):
    """Aucune IA (cas du Nova jetable) : erreur en français, la note n'est pas bloquée, la transcription reste, et
    Réessayer ne relance que la rédaction."""
    import mcp_servers.claude_delegate as cd

    def absent():
        raise FileNotFoundError("CLI « claude » introuvable (installe Claude Code ou règle claude.binary)")

    monkeypatch.setattr(cd, "_claude_binary", absent)
    monkeypatch.setattr(settings.notes, "writer", "claude")
    monkeypatch.setattr(notes, "prepare_audio", _samples(4))
    monkeypatch.setattr(notes, "_model", _model(_FakeModel([(0.0, 3.0, "Bonjour, ceci est un cours de test.")])))
    notes.finish(rec)
    _run(rec)
    meta = notes.read(rec)
    assert meta["step"] == "error"
    assert meta["error"].startswith("Rédaction impossible (claude : CLI « claude » introuvable")
    detail = notes.detail(rec)
    assert "Bonjour, ceci est un cours de test." in detail["transcript"] and detail["markdown"] == ""

    async def boom(_nid):
        raise AssertionError("pas de nouvelle transcription")

    async def claude(_prompt):
        return "# Notes\n\nRésumé."

    monkeypatch.setattr(notes, "transcribe", boom)
    monkeypatch.setattr(notes, "_write_with_claude", claude)
    notes.retry(rec, "writing")
    assert notes.queue().get_nowait() == rec
    _run(rec)
    assert notes.read(rec)["step"] == "done" and notes.detail(rec)["markdown"].startswith("# Notes")


@pytest.mark.parametrize("step", ["queued", "transcribing", "writing"])
def test_relance_refusee_pendant_le_traitement(rec, step):
    notes._update(rec, step=step)
    with pytest.raises(ValueError, match="déjà en cours de traitement"):
        notes.retry(rec, "transcribing")


def test_suppression_refusee_pendant_la_transcription_acceptee_en_file(rec):
    notes._update(rec, step="transcribing")
    with pytest.raises(ValueError, match="Note en cours de traitement : attends la fin"):
        notes.delete(rec)
    notes._update(rec, step="queued")
    assert notes.delete(rec) == 1


def test_supprimee_en_file_puis_restauree_reprend_sa_place(rec, monkeypatch):
    monkeypatch.setattr(notes, "prepare_audio", _samples(0.5))
    notes.finish(rec)
    notes.delete(rec)
    assert notes.queue().get_nowait() == rec
    _run(rec)                                   # sautée : à la corbeille
    assert notes.queue().empty()
    notes.restore(rec)                          # remise dans la file, une seule fois
    assert notes.queue().get_nowait() == rec and notes.queue().empty()
    _run(rec)
    assert notes.read(rec)["step"] == "error"   # traitée (0,5 s : trop court)


# ---------------------------------------------------------------- redémarrage et restauration
def test_redemarrage_pendant_la_transcription_reprend(rec, monkeypatch):
    notes._update(rec, step="transcribing", progress=0.4)
    assert notes.resume_pending() == 1
    assert notes.read(rec)["step"] == "queued"
    assert notes.queue().get_nowait() == rec
    monkeypatch.setattr(notes, "prepare_audio", _samples(0.5))
    _run(rec)
    assert notes.read(rec)["step"] == "error"


def test_restauration_pendant_la_transcription_n_ecrit_rien(rec, monkeypatch):
    """Sauvegarde restaurée pendant que Whisper tourne (notes.replaced()) : le traitement en cours n'écrit ni la
    transcription ni une erreur par-dessus la note restaurée."""
    monkeypatch.setattr(notes, "prepare_audio", _samples(4))
    monkeypatch.setattr(notes, "_model", _model(_FakeModel([(0.0, 3.0, "Bonjour")], on_transcribe=notes.replaced)))
    notes.finish(rec)
    _run(rec)
    meta = notes.read(rec)
    assert meta["step"] == "transcribing" and meta["error"] == ""
    assert not (notes.root() / rec / "transcription.md").exists()
    # Ce que fait la route de restauration ensuite : la note repart dans la file.
    assert notes.resume_pending() == 1 and notes.read(rec)["step"] == "queued"


def test_redemarrage_pendant_la_redaction_garde_la_transcription(rec, monkeypatch):
    (notes.root() / rec / "transcription.md").write_text(
        notes.segments_to_markdown("x", [(0.0, 2.0, "Bonjour")]), encoding="utf-8")
    notes._update(rec, step="writing")

    async def boom(_nid):
        raise AssertionError("transcription refaite")

    async def claude(_prompt):
        return "# Notes"

    monkeypatch.setattr(notes, "transcribe", boom)
    monkeypatch.setattr(notes, "_write_with_claude", claude)
    monkeypatch.setattr(settings.notes, "writer", "claude")
    notes.resume_pending()
    _run(rec)
    assert notes.read(rec)["step"] == "done"


# ---------------------------------------------------------------- messages d'erreur lisibles (bogues)
def test_modele_absent_hors_ligne_message_en_francais(rec, monkeypatch):
    """Modèle Whisper absent et pas de réseau : message en français, pas celui de huggingface_hub."""
    import sys
    import types

    from backend import voice

    class Offline:
        def __init__(self, *_a, **_k):
            raise OSError("An error happened while trying to locate the files on the Hub, and we cannot find the "
                          "appropriate snapshot folder for the specified revision on the local disk. Please check "
                          "your internet connection and try again.")

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=Offline))
    monkeypatch.setattr(voice, "stt_device", lambda *_a: ("cpu", "int8"))
    monkeypatch.setattr(notes, "_whisper", None)
    monkeypatch.setattr(notes, "prepare_audio", _samples(4))
    notes.finish(rec)
    _run(rec)
    meta = notes.read(rec)
    assert meta["step"] == "error"
    assert "Hub" not in meta["error"] and "modèle" in meta["error"].lower()


def test_fichier_corrompu_message_lisible(monkeypatch):
    pytest.importorskip("av")
    meta = notes.create("Import abîmé", "")
    nid = meta["id"]
    try:
        garbage = bytes((i * 7919 + 13) % 256 for i in range(3000))
        notes.import_audio(nid, garbage, "enregistrement.wav")
        assert notes.queue().get_nowait() == nid
        monkeypatch.setattr(notes, "_model", _no_model)
        _run(nid)
        meta = notes.read(nid)
        assert meta["step"] == "error"
        assert "illisible" in meta["error"] and "tuple" not in meta["error"]
    finally:
        notes._update(nid, step="done")
        notes.delete(nid)
        notes.purge(nid)


@pytest.mark.xfail(strict=True, reason="BOGUE : un morceau manquant au milieu coupe tout ce qui suit (le décodage "
                                       "WebM s'arrête au trou), contrairement à ce que dit _assemble")
def test_morceau_manquant_au_milieu_la_suite_reste(monkeypatch):
    pytest.importorskip("av")
    monkeypatch.setattr(notes.shutil, "which", lambda _name: None)   # même décodeur partout (PyAV)
    data = (FIXTURES / "parole.webm").read_bytes()   # 9,2 s de son pur (généré par ffmpeg)
    third = len(data) // 3
    meta = notes.create("Trou", "")
    nid = meta["id"]
    try:
        notes.add_chunk(nid, 0, data[:third])
        notes.add_chunk(nid, 2, data[2 * third:])    # le morceau 1 n'est jamais arrivé
        whole = len(notes.prepare_audio(notes._assemble(nid))) / 16000
        assert whole > 5.0, f"seulement {whole:.1f} s gardées sur ~9 s"
    finally:
        notes._update(nid, step="done")
        notes.delete(nid)
        notes.purge(nid)


def test_relance_refusee_pendant_l_enregistrement(rec):
    with pytest.raises(ValueError):
        notes.retry(rec, "transcribing")
