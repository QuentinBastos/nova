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
    assert meta["error"].startswith("Transcription gardée, mais aucune IA n'a pu rédiger la page (Claude Code : CLI « claude » introuvable")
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


def _webm_blocks(data):
    """Débuts des blocs d'audio du fichier : là où Chrome coupe ses morceaux (requestData)."""
    from backend import audio_chunks

    out, pos = [], data.find(audio_chunks._CLUSTER)
    while pos < len(data):
        if data.startswith(audio_chunks._CLUSTER, pos):
            size = audio_chunks._vint(data, pos + 4)
            pos += 4 + size[1]
            tc = audio_chunks._vint(data, pos + 1)      # horodatage du Cluster (0xE7)
            pos += 1 + tc[1] + tc[0]
            continue
        end = audio_chunks._block_end(data, pos)
        if end is None:
            break
        out.append(pos)
        pos = end
    return out


def _chunks_cut(data, how):
    if how == "blocs":   # comme Chrome : chaque morceau commence sur un bloc
        blocks = _webm_blocks(data)
        cuts = [blocks[len(blocks) // 3], blocks[2 * len(blocks) // 3]]
    else:                # n'importe où, même au milieu d'un bloc (pire cas)
        cuts = [len(data) // 3, 2 * len(data) // 3]
    return [data[:cuts[0]], data[cuts[0]:cuts[1]], data[cuts[1]:]]


@pytest.fixture
def trouee():
    made = []

    def make(chunks, lost=(1,)):
        nid = notes.create("Trou", "")["id"]
        made.append(nid)
        for i, c in enumerate(chunks):
            if i not in lost:
                notes.add_chunk(nid, i, c)
        return nid

    yield make
    for nid in made:
        notes._update(nid, step="done")
        notes.delete(nid)
        notes.purge(nid)


@pytest.mark.parametrize("decoder", ["pyav", "ffmpeg"])
@pytest.mark.parametrize("how", ["blocs", "octets"])
def test_morceau_manquant_au_milieu_la_suite_reste(trouee, monkeypatch, decoder, how):
    pytest.importorskip("av")
    if decoder == "pyav":
        monkeypatch.setattr(notes.shutil, "which", lambda _name: None)
    elif not notes.shutil.which("ffmpeg"):
        pytest.skip("FFmpeg absent")
    data = (FIXTURES / "parole.webm").read_bytes()   # 9,2 s de son pur (généré par ffmpeg)
    nid = trouee(_chunks_cut(data, how))             # le morceau 1 n'est jamais arrivé
    samples, gaps = notes.load_audio(nid)
    kept = len(samples) / 16000 - notes._GAP_PAD_S
    # Le premier tiers (~3 s) se lisait déjà ; la suite (~3 s de plus) était perdue au trou.
    assert kept > 5.0, f"seulement {kept:.1f} s gardées sur ~6 s reçues"
    assert len(gaps) == 1 and 1.5 < gaps[0][1] < 5.0, gaps   # trou estimé d'après la durée du morceau 0


def test_morceau_manquant_suite_recollee_sans_decodeur(trouee):
    """Sans PyAV (CI) : la suite est un WebM complet (en-tête du morceau 0, Segment de taille inconnue, Cluster)."""
    from backend import audio_chunks

    data = (FIXTURES / "parole.webm").read_bytes()
    nid = trouee(_chunks_cut(data, "octets"))
    (first, n1, lost1), (second, n2, lost2) = notes._assemble(nid)
    assert (n1, lost1, n2, lost2) == (1, 0, 1, 1)
    assert first.read_bytes() == _chunks_cut(data, "octets")[0]
    fixed = second.read_bytes()
    head = audio_chunks.header(data)
    assert fixed.startswith(head) and fixed[len(head):].startswith(audio_chunks._CLUSTER)
    seg = head.find(audio_chunks._SEGMENT)
    assert audio_chunks._vint(head, seg + 4)[2], "taille du Segment pas rendue inconnue"
    rest = fixed[len(head) + len(audio_chunks._NEW_CLUSTER):]
    assert rest and data.endswith(rest) and audio_chunks._block_end(rest, 0) is not None


def test_relance_apres_trou_refait_les_parties(trouee):
    """Un morceau arrivé en retard (avant la relance) bouche le trou : plus de fichier de suite en trop."""
    data = (FIXTURES / "parole.webm").read_bytes()
    chunks = _chunks_cut(data, "octets")
    nid = trouee(chunks)
    assert len(notes._assemble(nid)) == 2
    notes.add_chunk(nid, 1, chunks[1])
    parts = notes._assemble(nid)
    assert [(p.name, n, lost) for p, n, lost in parts] == [("audio.webm", 3, 0)]
    assert parts[0][0].read_bytes() == data
    assert sorted(p.name for p in parts[0][0].parent.glob("audio*")) == ["audio.webm"]


def test_debut_perdu_tout_bout_a_bout(trouee):
    data = (FIXTURES / "parole.webm").read_bytes()
    chunks = _chunks_cut(data, "octets")
    nid = trouee(chunks, lost=(0,))
    assert [(p.read_bytes(), n, lost) for p, n, lost in notes._assemble(nid)] == [(chunks[1] + chunks[2], 2, 1)]


def _ffmpeg_audio(tmp_path, ext, *args):
    ffmpeg = notes.shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("FFmpeg absent")
    out = tmp_path / f"son{ext}"
    notes.subprocess.run([ffmpeg, "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
                          "sine=frequency=550:duration=9:sample_rate=48000", "-ac", "1", *args, str(out)], check=True)
    return out.read_bytes()


def test_safari_mp4_fragmente_trou_au_milieu(trouee, tmp_path):
    pytest.importorskip("av")
    from backend import audio_chunks

    data = _ffmpeg_audio(tmp_path, ".m4a", "-c:a", "aac", "-b:a", "32k", "-movflags",
                         "frag_keyframe+empty_moov+default_base_moof", "-frag_duration", "500000")
    moofs = [p for p, t, _s in audio_chunks._boxes(data) if t == b"moof"]
    assert len(moofs) > 6
    a, b = moofs[len(moofs) // 3], moofs[2 * len(moofs) // 3]
    nid = trouee([data[:a], data[a:b], data[b:]])
    parts = notes._assemble(nid)
    assert [p.suffix for p, _n, _l in parts] == [".m4a", ".m4a"]
    samples, gaps = notes.load_audio(nid)
    assert len(samples) / 16000 - notes._GAP_PAD_S > 5.0 and len(gaps) == 1


def test_ogg_trou_au_milieu(trouee, tmp_path):
    pytest.importorskip("av")
    data = _ffmpeg_audio(tmp_path, ".ogg", "-c:a", "libopus", "-b:a", "24k", "-page_duration", "500000")
    n = len(data)
    nid = trouee([data[:n // 3], data[n // 3:2 * n // 3], data[2 * n // 3:]])
    samples, gaps = notes.load_audio(nid)
    assert len(samples) / 16000 - notes._GAP_PAD_S > 5.0 and len(gaps) == 1


def test_heures_remises_apres_un_trou():
    segs = [(0.0, 4.0, "avant"), (6.5, 9.0, "après")]
    # Trou de 30 s à 5 s du signal, réduit à une seconde de silence (5 s à 6 s).
    out = notes._with_gaps(segs, [(5.0, 30.0)])
    assert out[0] == (0.0, 4.0, "avant")
    assert out[1][0] == 5.0 and out[1][1] == 35.0 and "30 s" in out[1][2]
    assert out[2] == (6.5 + 29.0, 9.0 + 29.0, "après")
    assert notes._with_gaps(segs, []) == segs
    # Trou en toute fin (rien de reçu après) : signalé quand même.
    assert "2 min" in notes._with_gaps(segs, [(9.5, 120.0)])[-1][2]


def test_relance_refusee_pendant_l_enregistrement(rec):
    with pytest.raises(ValueError):
        notes.retry(rec, "transcribing")


class _Lecture:
    """Fichier envoyé, lu par blocs : retient la plus grosse lecture demandée."""

    def __init__(self, data):
        self.data, self.pos, self.biggest = data, 0, 0

    def read(self, n=-1):
        if n is None or n < 0:
            raise AssertionError("fichier lu en entier d'un coup")
        self.biggest = max(self.biggest, n)
        out = self.data[self.pos:self.pos + n]
        self.pos += len(out)
        return out


def test_import_recopie_par_blocs(trouee):
    data = bytes(range(256)) * (14 * 1024)   # 3,5 Mo
    nid = trouee([])
    src = _Lecture(data)
    notes.import_audio(nid, src, "cours.m4a")
    assert src.biggest <= 1024 * 1024
    assert (notes.audio_root() / nid / "import.m4a").read_bytes() == data
    assert notes.read(nid)["step"] == "queued" and notes.queue().get_nowait() == nid


@pytest.mark.parametrize("data,message", [(b"x" * 3000, "2 Go"), (b"", "vide")])
def test_import_refuse_garde_les_morceaux(trouee, monkeypatch, data, message):
    monkeypatch.setattr(notes, "MAX_IMPORT", 2048)
    monkeypatch.setattr(notes, "_COPY_BLOCK", 1000)
    nid = trouee([b"debut"], lost=())
    with pytest.raises(ValueError, match=message):
        notes.import_audio(nid, _Lecture(data), "cours.wav")
    assert [p.name for p in (notes.audio_root() / nid).iterdir()] == ["chunk-00000.part"]
    assert not list(notes.audio_root().glob(".*.tmp"))
    assert notes.read(nid)["step"] == "recording"
    assert nid not in notes._importing


def test_import_par_la_route():
    from fastapi.testclient import TestClient

    from backend import devices
    from backend.main import app

    client = TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    token, _ = devices.register("Studio de test", "browser")
    headers = {"X-Nova": "1", "Authorization": f"Bearer {token}"}
    nid = client.post("/api/notes", json={"title": "Dictaphone", "subject": ""}, headers=headers).json()["id"]
    data = b"RIFF" + bytes(3 * 1024 * 1024)
    try:
        r = client.post(f"/api/notes/{nid}/import", files={"file": ("rdv.wav", data, "audio/wav")}, headers=headers)
        assert r.status_code == 200 and r.json()["step"] == "queued", r.text
        assert (notes.audio_root() / nid / "import.wav").read_bytes() == data
    finally:
        notes._update(nid, step="done")
        notes.delete(nid)
        notes.purge(nid)


def test_erreur_de_redaction_nomme_chaque_ia_une_seule_fois(rec, monkeypatch):
    """Les deux IA échouent : chaque nom n'apparaît qu'une fois (« IA locale : IA locale : » au tour 4 de la passe 3,
    avec le Nova jetable)."""
    import mcp_servers.claude_delegate as cd
    from backend import llm, router

    def absent():
        raise FileNotFoundError("CLI « claude » introuvable")

    class OneEngine:
        def __init__(self, *_a, **_k):
            pass

        async def route(self, _mode):
            return type("Route", (), {"engines": ["mac"]})()

    async def unreachable(*_a, **_k):
        raise ConnectionError("Machine maison injoignable (ConnectError)")
        yield  # générateur asynchrone, comme llm.stream_chat

    monkeypatch.setattr(cd, "_claude_binary", absent)
    monkeypatch.setattr(router, "Router", OneEngine)
    monkeypatch.setattr(llm, "stream_chat", unreachable)
    monkeypatch.setattr(settings.notes, "writer", "auto")
    monkeypatch.setattr(notes, "prepare_audio", _samples(4))
    monkeypatch.setattr(notes, "_model", _model(_FakeModel([(0.0, 3.0, "Bonjour, ceci est un cours de test.")])))
    notes.finish(rec)
    _run(rec)
    error = notes.read(rec)["error"]
    assert "(Claude Code : CLI « claude » introuvable ; IA locale : Machine maison injoignable (ConnectError))" in error
    assert error.count("IA locale") == 1 and error.count("Claude") == 1
