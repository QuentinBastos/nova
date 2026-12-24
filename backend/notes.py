"""Notes : des pages en Markdown écrites à la main (comme dans Notion : sous-pages, favoris, liens entre pages,
corbeille), ou un cours ou une réunion enregistré au micro, transcrit puis mis en notes propres par l'IA.

Une note vit dans la mémoire de Nova (cherchable par Nova, sauvegardée la nuit) :
    ~/NovaMemory/Prises de notes/<id>/note.md          notes rédigées (modifiables dans le Studio)
    ~/NovaMemory/Prises de notes/<id>/transcription.md transcription horodatée, gardée pour vérifier un passage
    ~/NovaMemory/Prises de notes/<id>/images/          photos prises pendant l'enregistrement (tableau, diapo),
                                                       images collées, couverture de la page
    ~/NovaMemory/Prises de notes/<id>/note.json        état et réglages (titre, matière, étape, photos…)
L'audio reste hors de la mémoire (gros, et inutile à la recherche) : ~/.nova/notes-audio/<id>/.
Une page écrite (source « texte ») garde son titre en tête de note.md (« # Titre ») pour que la recherche de Nova le
trouve ; le Studio n'en montre et n'en modifie que le corps. Une page supprimée part dans la corbeille
(~/.nova/notes-trash/, hors de la mémoire : Nova ne la trouve plus) avec ses sous-pages, et y reste 30 jours.

L'audio arrive par morceaux numérotés (toutes les 30 s environ) : un téléphone qui perd le réseau ou la batterie
pendant un cours de deux heures ne perd que les dernières secondes, et un morceau renvoyé ne compte qu'une fois.
À la fin, une file unique (une note à la fois : Whisper est gourmand) transcrit puis fait rédiger les notes.
"""

from __future__ import annotations

import asyncio
import contextvars
import io
import json
import logging
import math
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO

from . import audio_chunks
from .config import settings
from .texte import printable

log = logging.getLogger("nova.notes")

FOLDER = "Prises de notes"
MAX_CHUNK = 300 * 1024 * 1024         # un morceau de 30 s pèse ~100 Ko ; un navigateur qui ne découpe pas
                                      # envoie tout à la fin (~30 Mo pour 2 h) : la limite le laisse passer
MAX_IMPORT = 2 * 1024 * 1024 * 1024   # 2 Go : un cours de 3 h en wav pèse ~350 Mo
MAX_PHOTO = 20 * 1024 * 1024
MAX_CHUNKS = 2000                     # ~16 h à 30 s le morceau
TITLE_MAX = 120
_ID = re.compile(r"^[0-9]{8}-[0-9]{4}-[a-z0-9-]{1,40}-[0-9a-f]{6}$")
_PHOTO_TYPES = {b"\xff\xd8\xff": ".jpg", b"\x89PNG": ".png", b"RIFF": ".webp", b"GIF8": ".gif"}
STEPS = ("recording", "queued", "transcribing", "writing", "done", "error")
SOURCES = ("micro", "import", "texte")
MAX_MARKDOWN = 2_000_000
TRASH_DAYS = 30
ICON_MAX = 32                         # en points de code, coupé entre deux emojis, jamais au milieu d'un emoji
MAX_PHOTOS = 99_999                   # noms « 001 » à « 999 » puis « 1000 », « 1001 »… (5 chiffres au plus)
_PHOTO_NAME = re.compile(r"([0-9]{3,5})\.(jpg|png|webp|gif)")
# Couverture d'une page : un nom neuf à chaque image, pour que les navigateurs ne gardent pas l'ancienne.
_COVER_NAME = re.compile(r"couverture-[0-9a-f]{8}\.(jpg|png|webp|gif)")


class NoteConflict(RuntimeError):
    """Texte changé ailleurs (autre appareil, nouvelle rédaction) depuis que l'éditeur l'a ouvert."""


class NoteNotFound(LookupError):
    """Note absente (ou identifiant mal formé) : les routes répondent 404."""


def root() -> Path:
    # Dossier à part : « Notes/ » sert déjà aux notes libres écrites par l'IA ou à la main (memory_write).
    return settings.memory_path / FOLDER


def audio_root() -> Path:
    return settings.data_path / "notes-audio"


def _slug(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:40] or "note"


def _dir(note_id: str) -> Path:
    if not _ID.match(note_id or ""):
        raise NoteNotFound("Note inconnue")
    d = root() / note_id
    if not (d / "note.json").is_file():
        raise NoteNotFound("Note introuvable")
    return d


def trash_root() -> Path:
    return settings.data_path / "notes-trash"


def _audio_dir(note_id: str) -> Path:
    _dir(note_id)
    return audio_root() / note_id


# Un seul verrou pour toutes les écritures : la page s'enregistre au fil de la frappe pendant qu'on la renomme, la
# déplace ou y colle une image, et la transcription écrit son avancement. Sans lui, une écriture lue avant une
# autre la défait (fin de frappe perdue, photo écrasée, boucle entre deux pages déplacées en même temps).
_mutex = threading.RLock()

# Restauration des notes (Réglages > Entretien) : chaque remplacement du dossier change ce numéro. Un traitement
# commencé avant (transcription, rédaction) le garde dans _job et n'écrit plus rien après : il écraserait la note
# restaurée du même identifiant.
_generation = 0
_job: contextvars.ContextVar[int | None] = contextvars.ContextVar("note_job", default=None)


def replaced() -> None:
    """Appelé sous _mutex par la restauration, une fois les dossiers remplacés."""
    global _generation
    _generation += 1


def _check_job() -> None:
    job = _job.get()
    if job is not None and job != _generation:
        raise NoteNotFound("Note remplacée par une restauration pendant son traitement")


def _atomic_write(path: Path, text: str) -> None:
    """Écrit puis remplace : un nom de fichier temporaire propre à chaque écriture (note.md et note.json ne
    partagent jamais le même)."""
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _write_json(path: Path, data: dict[str, Any]) -> None:
    _atomic_write(path, json.dumps(data, ensure_ascii=False, indent=1))


def read(note_id: str) -> dict[str, Any]:
    return json.loads((_dir(note_id) / "note.json").read_text(encoding="utf-8"))


def _update(note_id: str, **changes: Any) -> dict[str, Any]:
    with _mutex:
        _check_job()
        meta = read(note_id)
        meta.update(changes, updated=time.time())
        _write_json(_dir(note_id) / "note.json", meta)
        return meta


def _locked(fn: Any) -> Any:
    """Toute la fonction sous le verrou des écritures (lecture, calcul et écriture ensemble)."""
    import functools

    @functools.wraps(fn)
    def run(*args: Any, **kwargs: Any) -> Any:
        with _mutex:
            return fn(*args, **kwargs)

    return run


def _clean_title(title: str) -> str:
    """Titre sur une ligne, sans caractère de contrôle (NUL, échappements, séparateurs invisibles)."""
    text = "".join(c for c in (title or "") if printable(c) or c.isspace())
    return " ".join(text.split())[:TITLE_MAX]


# Ce qui se colle au caractère d'avant dans un même emoji (ou une même lettre accentuée) : marques combinantes,
# liaison ZWJ, sélecteurs de variante, teintes de peau, étiquettes (drapeaux d'Écosse…), touche de clavier.
def _extends(c: str) -> bool:
    o = ord(c)
    return (unicodedata.category(c) in ("Mn", "Me", "Mc") or o == 0x200D or 0xFE00 <= o <= 0xFE0F
            or 0x1F3FB <= o <= 0x1F3FF or 0xE0020 <= o <= 0xE007F or 0xE0100 <= o <= 0xE01EF or o == 0x20E3)


def _is_flag_letter(c: str) -> bool:
    return 0x1F1E6 <= ord(c) <= 0x1F1FF


def graphemes(text: str) -> list[str]:
    """Découpe en caractères tels qu'on les voit (approximation prudente des grappes Unicode, sans dépendance) :
    👩‍💻, 👍🏽, 🇫🇷, 1️⃣ ou é décomposé restent entiers."""
    out: list[str] = []
    for c in text:
        if out and (_extends(c) or out[-1].endswith("\u200d")
                    or (_is_flag_letter(c) and all(map(_is_flag_letter, out[-1])) and len(out[-1]) % 2)):
            out[-1] += c
        else:
            out.append(c)
    return out


def _clean_icon(icon: str) -> str:
    """Icône d'une page : sans caractère de contrôle ni espace, coupée entre deux emojis (ICON_MAX points de code
    au plus) ; un emoji seul plus long que la limite est refusé en entier plutôt que coupé."""
    text = "".join(c for c in (icon or "") if unicodedata.category(c) != "Cc" and not c.isspace())
    out = ""
    for g in graphemes(text):
        if len(out) + len(g) > ICON_MAX:
            break
        out += g
    return out


def _header(title: str, body: str) -> str:
    return f"# {title}\n\n{body.lstrip(chr(10))}"


def _body(meta: dict[str, Any], md: str) -> str:
    """Corps d'une page écrite : sans le « # Titre » ajouté à l'enregistrement."""
    if meta.get("source") != "texte":
        return md
    first, _, rest = md.partition("\n")
    return rest.lstrip("\n") if first.startswith("# ") else md


def _check_parent(parent: str | None, moving: str | None = None) -> str | None:
    """Page parente existante, et jamais la page déplacée ni l'une de ses sous-pages (pas de boucle)."""
    if not parent:
        return None
    try:
        _dir(parent)
    except NoteNotFound:
        raise ValueError("Page parente introuvable (supprimée ou dans la corbeille)") from None
    seen: set[str] = set()
    cur: str | None = parent
    while cur and cur not in seen:
        if cur == moving:
            raise ValueError("Une page ne peut pas aller dans elle-même ou dans l'une de ses sous-pages")
        seen.add(cur)
        try:
            cur = read(cur).get("parent")
        except NoteNotFound:
            break
    return parent


@_locked
def create(title: str = "", subject: str = "", source: str = "micro", parent: str | None = None,
           markdown: str = "", icon: str = "") -> dict[str, Any]:
    """Nouvelle note : prête à recevoir l'audio (étape « recording »), ou page écrite (« texte ») tout de suite prête."""
    if source not in SOURCES:
        raise ValueError("Source inconnue")
    if len(markdown) > MAX_MARKDOWN:
        raise ValueError("Page trop longue")
    written = source == "texte"
    title = _clean_title(title) or ("Sans titre" if written else f"Notes du {datetime.now():%d/%m/%Y à %H:%M}")
    subject = _clean_title(subject)[:60]
    parent = _check_parent(parent)
    note_id = f"{datetime.now():%Y%m%d-%H%M}-{_slug(title)}-{secrets.token_hex(3)}"
    d = root() / note_id
    d.mkdir(parents=True)
    (d / "images").mkdir()
    if not written:
        (audio_root() / note_id).mkdir(parents=True, exist_ok=True)
    meta = {"id": note_id, "title": title, "subject": subject, "created": time.time(), "updated": time.time(),
            "step": "done" if written else "recording", "progress": 1.0 if written else 0.0, "error": "",
            "duration_s": None, "photos": [], "chunks": 0, "writer": "", "source": source, "parent": parent,
            "favorite": False, "icon": _clean_icon(icon)}
    if written:
        (d / "note.md").write_text(_header(title, markdown), encoding="utf-8")
    _write_json(d / "note.json", meta)
    return meta


@_locked
def add_chunk(note_id: str, seq: int, data: bytes) -> dict[str, Any]:
    """Morceau d'audio numéro `seq` (à partir de 0). Renvoyé deux fois (réponse perdue) : gardé une fois."""
    meta = read(note_id)
    if meta["step"] != "recording":
        raise ValueError("Enregistrement déjà terminé")
    if not 0 <= seq < MAX_CHUNKS:
        raise ValueError("Numéro de morceau invalide")
    if not data:
        raise ValueError("Morceau vide")
    if len(data) > MAX_CHUNK:
        raise ValueError("Morceau trop gros")
    d = _audio_dir(note_id)
    d.mkdir(parents=True, exist_ok=True)
    part = d / f"chunk-{seq:05d}.part"
    if not part.exists():
        tmp = part.with_suffix(".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, part)
    count = len(list(d.glob("chunk-*.part")))
    return _update(note_id, chunks=count)


def import_audio(note_id: str, data: bytes | BinaryIO, filename: str) -> dict[str, Any]:
    """Fichier audio ou vidéo déjà enregistré (dictaphone, Zoom) : remplace les morceaux, puis la file.

    `data` : les octets, ou un fichier ouvert (l'envoi que le serveur web a déjà mis sur disque), recopié par
    blocs : un enregistrement de 2 Go ne passe jamais en entier par la mémoire. Hors du verrou des écritures
    pendant la copie : les autres pages restent enregistrables."""
    src: BinaryIO = io.BytesIO(data) if isinstance(data, bytes | bytearray) else data
    # Deux envois en même temps (double clic, nouvel essai du client) : un seul passe, l'autre effacerait le
    # fichier que le premier est en train d'écrire.
    with _mutex:
        if read(note_id)["step"] != "recording" or note_id in _importing:
            raise ValueError("Enregistrement déjà terminé")
        _importing.add(note_id)
    try:
        return _import_audio(note_id, src, filename)
    finally:
        with _mutex:
            _importing.discard(note_id)


_importing: set[str] = set()
_COPY_BLOCK = 1024 * 1024


def _import_audio(note_id: str, src: BinaryIO, filename: str) -> dict[str, Any]:
    d = _audio_dir(note_id)
    ext = Path(filename or "").suffix.lower()
    ext = ext if re.fullmatch(r"\.[a-z0-9]{1,5}", ext) else ".audio"
    audio_root().mkdir(parents=True, exist_ok=True)
    # Copié à côté d'abord : un fichier vide ou trop gros est refusé sans avoir effacé les morceaux déjà reçus.
    tmp = audio_root() / f".{note_id}.import.tmp"
    size = 0
    try:
        with tmp.open("wb") as out:
            while block := src.read(_COPY_BLOCK):
                size += len(block)
                if size > MAX_IMPORT:
                    raise ValueError("Fichier trop gros (plus de 2 Go)")
                out.write(block)
        if not size:
            raise ValueError("Fichier vide")
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True, exist_ok=True)
        os.replace(tmp, d / f"import{ext}")
    finally:
        tmp.unlink(missing_ok=True)
    _update(note_id, source="import", chunks=1)
    return finish(note_id)


def _image_ext(data: bytes) -> str:
    """Extension d'une image acceptée, d'après son contenu et non son nom."""
    if not data:
        raise ValueError("Photo vide")
    if len(data) > MAX_PHOTO:
        raise ValueError("Photo trop grosse (plus de 20 Mo)")
    ext = next((e for magic, e in _PHOTO_TYPES.items() if data.startswith(magic)), None)
    if ext is None or (ext == ".webp" and data[8:12] != b"WEBP"):
        raise ValueError("Image non reconnue (JPEG, PNG, WebP ou GIF)")
    return ext


@_locked
def set_cover(note_id: str, data: bytes) -> dict[str, Any]:
    """Image de couverture, en haut de la page. Celle d'avant est gardée (« Annuler »), les plus anciennes non."""
    meta = read(note_id)
    name = f"couverture-{secrets.token_hex(4)}{_image_ext(data)}"
    images = _dir(note_id) / "images"
    images.mkdir(exist_ok=True)
    (images / name).write_bytes(data)
    meta_after = _update(note_id, cover=name, cover_y=50)
    for p in images.glob("couverture-*"):
        if p.name not in (name, meta.get("cover")):
            p.unlink(missing_ok=True)
    return meta_after


@_locked
def add_photo(note_id: str, data: bytes, at_s: float | None) -> dict[str, Any]:
    """Photo du tableau ou d'une diapo, rangée au moment `at_s` (secondes depuis le début) de l'enregistrement."""
    meta = read(note_id)
    ext = _image_ext(data)
    # Numéro suivant le plus grand déjà pris : « 001 » à « 999 », puis « 1000 » et plus (les anciens noms restent).
    n = max((photo_number(p["file"]) for p in meta["photos"]), default=0) + 1
    if n > MAX_PHOTOS:
        raise ValueError("Trop de photos dans cette note")
    name = f"{n:03d}{ext}"
    images = _dir(note_id) / "images"
    images.mkdir(exist_ok=True)
    (images / name).write_bytes(data)
    at = max(0.0, float(at_s)) if isinstance(at_s, int | float) and math.isfinite(at_s) else None
    photos = [*meta["photos"], {"file": name, "at": at}]
    return _update(note_id, photos=photos)


def _assemble(note_id: str) -> list[tuple[Path, int, int]]:
    """Fichiers à décoder l'un après l'autre : (fichier, morceaux qu'il contient, morceaux perdus juste avant).

    Le fichier importé, ou les morceaux bout à bout (MediaRecorder découpe un seul flux : leur concaténation se
    lit d'un trait). Un morceau jamais arrivé au milieu arrêterait le décodage au trou : chaque suite de morceaux
    consécutifs après un trou devient son propre fichier, avec l'en-tête du morceau 0 (audio_chunks)."""
    d = _audio_dir(note_id)
    imported = sorted(d.glob("import.*"))
    if imported:
        return [(imported[0], 1, 0)]
    parts = sorted(d.glob("chunk-*.part"))
    if not parts:
        raise ValueError("Aucun audio reçu")
    runs: list[tuple[int, list[Path]]] = []   # (morceaux perdus avant, morceaux de la suite)
    expected = 0
    for p in parts:
        seq = int(p.stem.split("-")[1])
        if seq != expected or not runs:
            runs.append((seq - expected, []))
        runs[-1][1].append(p)
        expected = seq + 1
    for old in d.glob("audio*"):   # assemblage d'un essai précédent (relance) : refait d'après les morceaux
        old.unlink(missing_ok=True)
    first = parts[0].read_bytes() if parts[0].name == "chunk-00000.part" else b""
    if not first:   # début jamais arrivé : pas d'en-tête à remettre, tout bout à bout (le décodeur dira s'il lit)
        runs = [(runs[0][0], parts)]
    ext = audio_chunks.extension(first[:64])
    out: list[tuple[Path, int, int]] = []
    for i, (lost, run) in enumerate(runs):
        dest = d / (f"audio{ext}" if i == 0 else f"audio-{i}{ext}")
        data = b"".join(p.read_bytes() for p in run)
        if i and first:
            fixed = audio_chunks.resume(first, data)
            if fixed is None:
                log.warning("Note %s : suite après le trou illisible seule, mise bout à bout", note_id)
                with (d / out[-1][0].name).open("ab") as fh:
                    fh.write(data)
                out[-1] = (out[-1][0], out[-1][1] + len(run), out[-1][2])
                continue
            data = fixed
        dest.write_bytes(data)
        out.append((dest, len(run), lost))
    if len(runs) > 1 or runs[0][0]:
        log.warning("Note %s : %d morceau(x) jamais arrivé(s)", note_id, sum(lost for lost, _r in runs))
    return out


@_locked
def finish(note_id: str) -> dict[str, Any]:
    """Fin de l'enregistrement : la note part dans la file (transcription puis rédaction)."""
    meta = read(note_id)
    if meta.get("source") == "texte":
        raise ValueError("Page écrite à la main : rien à transcrire")
    if meta["step"] not in ("recording", "error"):
        return meta
    d = _audio_dir(note_id)
    if not any(d.glob("chunk-*.part")) and not any(d.glob("import.*")) and not (d / "audio.webm").exists():
        raise ValueError("Aucun audio reçu : rien à transcrire")
    meta = _update(note_id, step="queued", progress=0.0, error="")
    _enqueue(note_id)
    return meta


@_locked
def retry(note_id: str, step: str = "transcribing") -> dict[str, Any]:
    """Relance après une erreur, ou rédige de nouveau les notes (step « writing » : la transcription reste)."""
    meta = read(note_id)
    if meta.get("source") == "texte":
        raise ValueError("Page écrite à la main : rien à transcrire")
    if meta["step"] in ("queued", "transcribing", "writing"):
        raise ValueError("Note déjà en cours de traitement")
    if meta["step"] == "recording":
        raise ValueError("Enregistrement encore en cours : termine-le d'abord")
    if step == "writing" and not (_dir(note_id) / "transcription.md").is_file():
        step = "transcribing"
    meta = _update(note_id, step="queued", progress=0.0, error="", redo=step)
    _enqueue(note_id)
    return meta


def _excerpt(body: str) -> str:
    lines = [line[:600] for line in body.splitlines()[:12] if line.strip() and not line.startswith(("#", "!", ">", "|", "```"))]
    text = " ".join(re.sub(r"^\s*(?:[-*+]\s+(?:\[[ xX]\]\s+)?|\d+[.)]\s+)", "", line) for line in lines)
    # Aperçu en texte simple : ni **gras**, ni `code`, ni [lien](adresse).
    # Coupé avant les remplacements : sur une ligne de « [ » ou de « ( » sans fin, la recherche des liens prend un
    # temps qui croît avec le carré de la longueur (et bloque le backend, faute de rendre la main).
    plain = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", re.sub(r"\*\*|__|`", "", text[:600]))
    return _unescape_md(plain)[:200]


_MD_ESCAPE = re.compile(r"\\([\\`*_{}\[\]()#+\-.!>|~])")


def _unescape_md(text: str) -> str:
    """« \\# Titre », « \\*\\*gras\\*\\* » : l'éditeur échappe les signes Markdown tapés tels quels ; l'aperçu les
    montre sans la barre oblique."""
    return _MD_ESCAPE.sub(r"\1", text)


def _metas() -> list[tuple[Path, dict[str, Any]]]:
    base = root()
    if not base.is_dir():
        return []
    out = []
    for d in base.iterdir():
        try:
            meta = json.loads((d / "note.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        # note.json abîmé ou écrit à la main sans identifiant : ignoré (sinon toute suppression échouait).
        if isinstance(meta, dict) and isinstance(meta.get("id"), str):
            out.append((d, meta))
    return out


def listing() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for d, meta in _metas():
        try:
            md = (d / "note.md").read_text(encoding="utf-8")
            excerpt = _excerpt(_body(meta, md) if meta.get("source") == "texte" else "\n".join(md.splitlines()[1:]))
        except OSError:
            excerpt = ""
        out.append({**{k: meta.get(k) for k in ("id", "title", "subject", "created", "updated", "step",
                                                  "progress", "error", "duration_s", "parent", "icon")},
                    "source": meta.get("source") or "micro", "favorite": bool(meta.get("favorite")),
                    "photos": len(meta.get("photos", [])), "excerpt": excerpt})
    ids = {m["id"] for m in out}
    for m in out:
        if m["parent"] not in ids:   # parente supprimée à la main : la page remonte à la racine
            m["parent"] = None
    out.sort(key=lambda m: m.get("created") or 0, reverse=True)
    return out


def titles() -> dict[str, dict[str, str]]:
    """Titre et icône de chaque page (tâches liées à une page)."""
    return {m["id"]: {"title": m.get("title") or "", "icon": m.get("icon") or ""}
            for _d, m in _metas() if m.get("id")}


def find(ref: str) -> dict[str, Any] | None:
    """Page désignée par son identifiant ou par son titre (sans accents ni majuscules), pour l'IA qui parle de « la
    page Anglais ». Plusieurs pages possibles (titre en double, ou partiel et ambigu) : refusé, jamais au hasard."""
    ref = (ref or "").strip()
    if not ref:
        return None
    if _ID.match(ref) and (root() / ref / "note.json").is_file():
        return read(ref)
    want = _fold(ref)[0].strip()
    metas = [m for _d, m in _metas()]
    found = [m for m in metas if _fold(m.get("title") or "")[0].strip() == want]
    if len(found) > 1:
        # Deux pages au même titre (« Anglais » deux fois) : pas de choix au hasard, même pour un titre exact.
        names = ", ".join(f"« {m.get('title')} » ({m['id']})" for m in found[:8])
        raise ValueError(f"Plusieurs pages s'appellent « {ref} » : {names}. Donne l'identifiant de la bonne.")
    if not found:
        # Titre partiel : accepté seulement s'il ne désigne qu'une page (l'IA n'écrit jamais dans une page au hasard).
        found = [m for m in metas if want and want in _fold(m.get("title") or "")[0]]
        if len(found) > 1:
            names = ", ".join(f"« {m.get('title')} » ({m['id']})" for m in found[:8])
            raise ValueError(f"Plusieurs pages correspondent à « {ref} » : {names}. Donne l'identifiant ou le titre exact.")
    found.sort(key=lambda m: m.get("updated") or 0, reverse=True)
    return found[0] if found else None


def append_markdown(note_id: str, markdown: str) -> dict[str, Any]:
    """Ajoute un passage à la fin d'une page (l'IA qui complète « ma page Anglais »)."""
    with _mutex:
        meta = read(note_id)
        if meta["step"] in ("recording", "queued", "transcribing", "writing"):
            raise ValueError("Note en cours de traitement : attends la fin")
        body = detail(note_id)["markdown"].rstrip()
        return save_markdown(note_id, (body + "\n\n" if body else "") + markdown.strip() + "\n")


def _fold(text: str) -> tuple[str, list[int]]:
    """Texte sans accents ni majuscules, avec pour chaque caractère sa position dans le texte d'origine."""
    out: list[str] = []
    where: list[int] = []
    for i, c in enumerate(text):
        for f in unicodedata.normalize("NFKD", c.casefold()):
            if not unicodedata.combining(f):
                out.append(f)
                where.append(i)
    return "".join(out), where


def search(q: str, limit: int = 50) -> list[dict[str, Any]]:
    """Recherche dans le titre, le texte et la transcription de chaque note (sans accents ni majuscules), avec
    un extrait autour du premier passage trouvé."""
    needle = _fold(" ".join(q.split()))[0]
    if not needle:
        return []
    hits: list[dict[str, Any]] = []
    for d, meta in _metas():
        snippet = ""
        found = needle in _fold(meta.get("title") or "")[0]
        for name in ("note.md", "transcription.md"):
            try:
                text = (d / name).read_text(encoding="utf-8")
            except OSError:
                continue
            if name == "note.md":
                text = _body(meta, text)
            folded, where = _fold(text)
            i = folded.find(needle)
            if i < 0:
                continue
            found = True
            start = where[max(0, i - 60)]
            end = where[min(len(where) - 1, i + len(needle) + 100)] + 1
            # Extrait en texte simple : un lien ou une image ne garde que son texte.
            piece = re.sub(r"!?\[([^\]]*)\]\([^)\s]*\)?", r"\1", text[start:end])
            snippet = ("…" if start else "") + " ".join(re.sub(r"[#*`>|]", "", _unescape_md(piece)).split()) \
                + ("…" if end < len(text) else "")
            break
        if found:
            hits.append({"id": meta.get("id"), "snippet": snippet, "updated": meta.get("updated") or 0})
    hits.sort(key=lambda h: h["updated"], reverse=True)
    return hits[:limit]


def backlinks(note_id: str) -> list[dict[str, str]]:
    """Pages qui mentionnent celle-ci (lien « ?view=notes&note=<id> » inséré par « [[ » dans l'éditeur)."""
    mark = f"note={note_id}"
    out = []
    for d, meta in _metas():
        if meta.get("id") == note_id:
            continue
        try:
            if mark in (d / "note.md").read_text(encoding="utf-8"):
                out.append({"id": meta["id"], "title": meta.get("title") or "", "icon": meta.get("icon") or ""})
        except OSError:
            continue
    return out


def detail(note_id: str) -> dict[str, Any]:
    d = _dir(note_id)
    meta = read(note_id)

    def text(name: str) -> str:
        try:
            return (d / name).read_text(encoding="utf-8")
        except OSError:
            return ""

    return {**meta, "source": meta.get("source") or "micro", "markdown": _body(meta, text("note.md")),
            "transcript": text("transcription.md"), "backlinks": backlinks(note_id)}


def _write_md(note_id: str, md: str) -> None:
    with _mutex:
        _check_job()
        _atomic_write(_dir(note_id) / "note.md", md)


@_locked
def save_markdown(note_id: str, markdown: str, base_rev: int | None = None) -> dict[str, Any]:
    """Notes retouchées ou page écrite dans le Studio (enregistrée au fil de la frappe). `base_rev` : version du
    texte que l'éditeur a ouvert ; si le texte a changé depuis (autre appareil), rien n'est écrasé."""
    if len(markdown) > MAX_MARKDOWN:
        raise ValueError("Notes trop longues")
    meta = read(note_id)
    rev = int(meta.get("rev") or 0)
    if base_rev is not None and base_rev != rev:
        raise NoteConflict("La page a été modifiée sur un autre appareil")
    _write_md(note_id, _header(meta["title"], markdown) if meta.get("source") == "texte" else markdown)
    return _update(note_id, edited=True, rev=rev + 1)


@_locked
def rename(note_id: str, title: str | None, subject: str | None) -> dict[str, Any]:
    changes: dict[str, Any] = {}
    meta = read(note_id)
    if title is not None:
        if not _clean_title(title):
            raise ValueError("Titre vide")
        changes["title"] = _clean_title(title)
        if meta.get("source") == "texte":
            try:
                body = _body(meta, (_dir(note_id) / "note.md").read_text(encoding="utf-8"))
            except OSError:
                body = ""
            _write_md(note_id, _header(changes["title"], body))
    if subject is not None:
        changes["subject"] = _clean_title(subject)[:60]
    return _update(note_id, **changes)


@_locked
def patch(note_id: str, *, title: str | None = None, subject: str | None = None, favorite: bool | None = None,
          icon: str | None = None, parent: str | None = None, move: bool = False, actions_seen: bool | None = None,
          markdown: str | None = None, base_rev: int | None = None, cover: str | None = None,
          cover_y: int | None = None) -> dict[str, Any]:
    """Plusieurs changements d'un coup, tout ou rien : tout est vérifié avant la première écriture (un titre vide,
    un déplacement impossible ou un texte modifié ailleurs n'applique pas le reste)."""
    meta = read(note_id)
    if title is not None and not _clean_title(title):
        raise ValueError("Titre vide")
    if move:
        _check_parent(parent, moving=note_id)
    if cover:
        _check_cover(note_id, cover)
    if markdown is not None:
        if len(markdown) > MAX_MARKDOWN:
            raise ValueError("Notes trop longues")
        if base_rev is not None and base_rev != int(meta.get("rev") or 0):
            raise NoteConflict("La page a été modifiée sur un autre appareil")
        save_markdown(note_id, markdown, base_rev)
    if title is not None or subject is not None:
        rename(note_id, title, subject)
    if favorite is not None or icon is not None or move or actions_seen is not None or cover is not None \
            or cover_y is not None:
        set_props(note_id, favorite=favorite, icon=icon, parent=parent, move=move, actions_seen=actions_seen,
                  cover=cover, cover_y=cover_y)
    return read(note_id)


def _check_cover(note_id: str, name: str) -> str:
    if not _COVER_NAME.fullmatch(name) or not (_dir(note_id) / "images" / name).is_file():
        raise ValueError("Couverture introuvable")
    return name


@_locked
def set_props(note_id: str, *, favorite: bool | None = None, icon: str | None = None,
              parent: str | None = None, move: bool = False, actions_seen: bool | None = None,
              cover: str | None = None, cover_y: int | None = None) -> dict[str, Any]:
    """Favori, icône (un emoji), place dans l'arbre (`move` : `parent` vide = à la racine) et couverture (vide =
    retirée, son image gardée pour « Annuler » ; `cover_y` : partie visible, de 0 en haut à 100 en bas)."""
    changes: dict[str, Any] = {}
    if favorite is not None:
        changes["favorite"] = bool(favorite)
    if icon is not None:
        changes["icon"] = _clean_icon(icon)
    if actions_seen is not None:
        changes["actions_seen"] = bool(actions_seen)
    if cover is not None:
        changes["cover"] = _check_cover(note_id, cover) if cover else ""
    if cover_y is not None:
        changes["cover_y"] = min(100, max(0, int(cover_y)))
    if move:
        read(note_id)
        changes["parent"] = _check_parent(parent, moving=note_id)
        changes["orphan_of"] = None   # rangée à la main : elle ne repart plus sous son ancienne parente
    return _update(note_id, **changes)


@_locked
def duplicate(note_id: str) -> dict[str, Any]:
    """Copie d'une page (texte et images, sans l'audio ni les sous-pages), juste à côté de l'originale."""
    meta = read(note_id)
    if meta["step"] in ("recording", "queued", "transcribing", "writing"):
        raise ValueError("Note en cours : attends la fin pour la dupliquer")
    # « (copie) » reste visible même avec un titre au plus long : jamais deux pages au même titre par ce biais.
    # Copie d'une copie : « Cours (copie 2) », pas « Cours (copie) (copie) ».
    original = re.sub(r"\s*\(copie(?: \d+)?\)$", "", _clean_title(meta["title"]))
    title = (original[: TITLE_MAX - 11].rstrip() + " (copie)").strip()
    # Dupliquée deux fois : « (copie 2) », pas deux pages au même titre.
    taken = {_fold(m.get("title") or "")[0].strip() for _d, m in _metas()}
    base, n = title[: -len(")")], 2
    while _fold(title)[0].strip() in taken:
        title, n = f"{base} {n})", n + 1
    new_id = f"{datetime.now():%Y%m%d-%H%M}-{_slug(title)}-{secrets.token_hex(3)}"
    src, dst = _dir(note_id), root() / new_id
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("*.tmp"))
    copy = {**meta, "id": new_id, "title": title, "created": time.time(), "updated": time.time(),
            "favorite": False}
    copy.pop("redo", None)
    copy.pop("orphan_of", None)   # la copie ne repart pas sous l'ancienne parente de l'originale
    if meta.get("source") == "texte":
        body = _body(meta, (dst / "note.md").read_text(encoding="utf-8"))
        (dst / "note.md").write_text(_header(title, body), encoding="utf-8")
    _write_json(dst / "note.json", copy)
    return copy


def _descendants(note_id: str) -> list[str]:
    """La page puis toutes ses sous-pages, à toute profondeur."""
    kids: dict[str | None, list[str]] = {}
    for _d, m in _metas():
        kids.setdefault(m.get("parent"), []).append(m["id"])
    out, todo = [], [note_id]
    while todo:
        cur = todo.pop()
        if cur in out:
            continue
        out.append(cur)
        todo.extend(kids.get(cur, []))
    return out


def photo_number(name: str) -> int:
    """Numéro d'une image (« 007.jpg » : 7, « 1000.png » : 1000), pour les ranger dans l'ordre (« 1000 » après
    « 999 », ce que l'ordre alphabétique ne fait pas). 0 pour un nom inconnu."""
    m = _PHOTO_NAME.fullmatch(name or "")
    return int(m.group(1)) if m else 0


def file_path(note_id: str, name: str) -> Path:
    """Image d'une note (servie au Studio) : jamais hors du dossier images."""
    if not (_PHOTO_NAME.fullmatch(name or "") or _COVER_NAME.fullmatch(name or "")):
        raise NoteNotFound("Fichier inconnu")
    p = _dir(note_id) / "images" / name
    if not p.is_file():
        raise NoteNotFound("Fichier introuvable")
    return p


@_locked
def delete(note_id: str) -> int:
    """Met la page et ses sous-pages à la corbeille (restaurables 30 jours). Renvoie le nombre de pages."""
    _dir(note_id)
    ids = _descendants(note_id)
    for i in ids:
        if read(i)["step"] in ("transcribing", "writing"):
            raise ValueError("Note en cours de traitement : attends la fin")
    trash = trash_root()
    trash.mkdir(parents=True, exist_ok=True)
    now = time.time()
    for i in ids:
        meta = read(i)
        meta.update(trashed=now, trashed_with=None if i == note_id else note_id)
        _write_json(root() / i / "note.json", meta)
        shutil.rmtree(trash / i, ignore_errors=True)
        shutil.move(str(root() / i), str(trash / i))
    return len(ids)


def trash_listing() -> list[dict[str, Any]]:
    """Pages supprimées (la première de chaque suppression ; ses sous-pages reviennent avec elle). Les pages de
    plus de 30 jours sont effacées pour de bon au passage."""
    base = trash_root()
    if not base.is_dir():
        return []
    out = []
    limit = time.time() - TRASH_DAYS * 86400
    for d in base.iterdir():
        try:
            meta = json.loads((d / "note.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (meta.get("trashed") or 0) < limit:
            _purge_one(d.name)
            continue
        if meta.get("trashed_with"):
            continue
        count = sum(1 for o in base.iterdir() if o.name != d.name and _trashed_with(o) == d.name)
        out.append({"id": meta["id"], "title": meta.get("title") or "", "icon": meta.get("icon") or "",
                    "trashed": meta.get("trashed"), "subpages": count})
    out.sort(key=lambda m: m["trashed"] or 0, reverse=True)
    return out


def _trashed_with(d: Path) -> str | None:
    try:
        return json.loads((d / "note.json").read_text(encoding="utf-8")).get("trashed_with")
    except (OSError, ValueError):
        return None


def _trash_dir(note_id: str) -> Path:
    if not _ID.match(note_id or ""):
        raise NoteNotFound("Note inconnue")
    d = trash_root() / note_id
    if not (d / "note.json").is_file():
        raise NoteNotFound("Page absente de la corbeille")
    return d


def _fits_under(parent: str, page: str) -> bool:
    """`page` peut aller sous `parent` sans boucle (même règle qu'un déplacement à la main)."""
    try:
        _check_parent(parent, moving=page)
    except ValueError:
        return False
    return True


@_locked
def restore(note_id: str) -> dict[str, Any]:
    """Remet la page (et les sous-pages supprimées avec elle) à sa place, ou à la racine si sa parente n'est plus là."""
    _trash_dir(note_id)
    base = trash_root()
    ids = [note_id] + [o.name for o in base.iterdir() if _trashed_with(o) == note_id]
    for i in ids:
        if (root() / i).exists():
            raise ValueError("Une page du même identifiant existe déjà")
    root().mkdir(parents=True, exist_ok=True)
    for i in ids:
        shutil.move(str(base / i), str(root() / i))
        meta = read(i)
        meta.pop("trashed", None)
        meta.pop("trashed_with", None)
        if i == note_id and meta.get("parent") and not (root() / meta["parent"] / "note.json").is_file():
            # Parente encore à la corbeille (ou effacée) : à la racine en attendant ; si la parente revient, elle
            # reprend sa sous-page (orphan_of), tant qu'on ne l'a pas rangée ailleurs entre-temps.
            meta["orphan_of"] = meta["parent"]
            meta["parent"] = None
        elif i == note_id and not meta.get("parent") and meta.get("orphan_of") and \
                (root() / meta["orphan_of"] / "note.json").is_file():
            # Parente revenue pendant que celle-ci était à la corbeille : elle la reprend, sauf si cela fermait une
            # boucle (la parente rangée entre-temps sous cette page ou l'une de ses sous-pages).
            orphan = meta.pop("orphan_of")
            meta["parent"] = orphan if _fits_under(orphan, i) else None
        _write_json(root() / i / "note.json", meta)
        if meta["step"] == "queued":   # supprimée en attente de traitement : elle reprend sa place dans la file
            _enqueue(i)
    back = set(ids)
    for d, m in _metas():
        if m.get("orphan_of") in back and not m.get("parent"):
            orphan = m.pop("orphan_of")
            if _fits_under(orphan, m["id"]):   # sinon : boucle de parents, elle reste à la racine
                m["parent"] = orphan
            _write_json(d / "note.json", m)
    return read(note_id)


def _purge_one(note_id: str) -> None:
    shutil.rmtree(trash_root() / note_id, ignore_errors=True)
    shutil.rmtree(audio_root() / note_id, ignore_errors=True)


@_locked
def purge(note_id: str) -> int:
    """Efface pour de bon une page de la corbeille, avec ses sous-pages et l'audio."""
    _trash_dir(note_id)
    ids = [note_id] + [o.name for o in trash_root().iterdir() if _trashed_with(o) == note_id]
    for i in ids:
        _purge_one(i)
    return len(ids)


def _clock(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"


_DENOISE = "highpass=f=80,lowpass=f=7600,afftdn=nf=-25,dynaudnorm=f=250"


def prepare_audio(src: Path) -> Any:
    """Signal 16 kHz mono float32. Avec FFmpeg : filtre de bruit (souffle, ronflement, aigus parasites) et volume
    égalisé (prof loin du micro). Sans FFmpeg, le décodeur de Nova (PyAV), sans filtre."""
    import numpy as np

    from .voice import decode_audio

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        cmd = [ffmpeg, "-nostdin", "-loglevel", "error", "-i", str(src)]
        if settings.notes.denoise:
            cmd += ["-af", _DENOISE]
        cmd += ["-ac", "1", "-ar", "16000", "-f", "s16le", "-"]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=3600)
        except subprocess.TimeoutExpired:
            raise ValueError("Décodage de l'enregistrement trop long (plus d'une heure) : fichier trop gros ou "
                             "illisible") from None
        if proc.returncode == 0 and proc.stdout:
            return np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
        log.warning("FFmpeg n'a pas lu %s (%s) : décodage sans filtre", src.name, proc.stderr[-200:])
    try:
        return decode_audio(src)
    except ImportError as exc:
        # Décodeur absent (Nova installée sans la voix) : ce n'est pas le fichier qui est en cause.
        raise ValueError("Transcription non installée sur cette machine : relance l'installateur avec --voice") \
            from exc
    except Exception as exc:  # noqa: BLE001 - erreur du décodeur (anglais, technique) : montrée en clair
        log.warning("Décodage de %s impossible : %s", src.name, exc)
        raise ValueError("Fichier audio illisible ou sans piste son (abîmé, coupé au début, ou pas un "
                         "enregistrement)") from exc


_whisper: Any = None
_whisper_lock = asyncio.Lock()


async def _model() -> Any:
    """Whisper des notes, chargé une fois ; le même que celui de la conversation vocale s'ils portent le même nom
    (voice.shared_whisper)."""
    global _whisper
    async with _whisper_lock:
        if _whisper is None:
            from .voice import load_whisper, stt_device

            device, compute = await asyncio.to_thread(stt_device, settings.voice.stt_device,
                                                      settings.voice.stt_compute_type)
            log.info("Whisper des notes : %s (%s)", settings.notes.stt_model, device)
            try:
                _whisper, _device = await asyncio.to_thread(load_whisper, settings.notes.stt_model, device, compute,
                                                            settings.voice.stt_compute_type)
            except Exception as exc:
                raise _model_error(exc) from exc
        return _whisper


def _model_error(exc: Exception) -> ValueError:
    """Modèle de transcription absent et pas téléchargeable (hors ligne, Hugging Face indisponible) : en français,
    au lieu du message de huggingface_hub."""
    log.warning("Modèle de transcription %s impossible à charger : %s", settings.notes.stt_model, exc)
    text = f"{type(exc).__name__} {exc}".lower()
    # Le chemin du cache (…/huggingface/hub/…) peut apparaître dans une erreur locale : on ne juge que sur les mots
    # du réseau et le type d'erreur de huggingface_hub.
    if any(w in text for w in ("internet", "connect", "localentrynotfound", "offline", "network", "resolve host")):
        return ValueError(f"Modèle de transcription ({settings.notes.stt_model}) absent de cette machine et "
                          "téléchargement impossible : vérifie la connexion à Internet, puis « Réessayer » "
                          "(le premier téléchargement fait plus d'un Go)")
    return ValueError(f"Modèle de transcription ({settings.notes.stt_model}) impossible à charger "
                      f"({type(exc).__name__}) ; le détail est dans le journal de Nova")


def segments_to_markdown(title: str, segments: list[tuple[float, float, str]]) -> str:
    """Transcription lisible : un paragraphe par pause ou toutes les ~60 s, chacun précédé de son heure."""
    lines = [f"# {title} : transcription", ""]
    para: list[str] = []
    start = None
    last_end = 0.0
    for s, e, text in segments:
        text = text.strip()
        if not text:
            continue
        if para and (s - last_end > 2.5 or s - (start or 0) > 60):
            lines += [f"**[{_clock(start or 0)}]** " + " ".join(para), ""]
            para, start = [], None
        if start is None:
            start = s
        para.append(text)
        last_end = e
    if para:
        lines += [f"**[{_clock(start or 0)}]** " + " ".join(para), ""]
    return "\n".join(lines)


CHUNK_S = 30.0      # un morceau du Studio dure ~30 s (requestData) : durée d'un morceau perdu, à défaut de mieux
_GAP_PAD_S = 1.0    # silence posé à la place d'un trou : Whisper ne colle pas les mots d'avant et d'après


def _duration_words(seconds: float) -> str:
    return f"{round(seconds)} s" if seconds < 90 else f"{round(seconds / 60)} min"


def load_audio(note_id: str) -> tuple[Any, list[tuple[float, float]]]:
    """Signal de la note (voir prepare_audio) et ses trous : [(position dans le signal en s, durée perdue en s)].

    Chaque partie (_assemble) est décodée seule ; un trou y devient une seconde de silence (pas 30 : la mémoire et
    Whisper n'ont pas à traiter du vide), et sa durée estimée d'après celle des morceaux reçus sert à remettre les
    heures de la transcription à leur place."""
    import numpy as np

    pieces: list[Any] = []
    gaps: list[tuple[float, float]] = []
    per_chunk: float | None = None
    pos = 0
    for i, (path, count, lost) in enumerate(_assemble(note_id)):
        try:
            samples = prepare_audio(path)
        except ValueError:
            if i == 0:
                raise
            log.warning("Note %s : partie %s illisible après un trou, laissée de côté", note_id, path.name)
            lost, samples = lost + count, None
        if lost:
            pad = np.zeros(int(_GAP_PAD_S * 16000), dtype=np.float32)
            gaps.append((pos / 16000, lost * (per_chunk or CHUNK_S)))
            pieces.append(pad)
            pos += len(pad)
        if samples is None or not len(samples):
            continue
        if per_chunk is None and count:
            per_chunk = min(120.0, max(1.0, len(samples) / 16000 / count))
        pieces.append(samples)
        pos += len(samples)
    if not pieces:
        return np.zeros(0, dtype=np.float32), gaps
    return np.concatenate(pieces), gaps


def _with_gaps(segments: list[tuple[float, float, str]],
               gaps: list[tuple[float, float]]) -> list[tuple[float, float, str]]:
    """Heures du signal (trous réduits à une seconde) remises en heures de l'enregistrement, et une ligne qui dit
    le passage perdu à sa place (la note rédigée le signale au lieu de recoller deux phrases sans rapport)."""
    if not gaps:
        return segments
    out: list[tuple[float, float, str]] = []
    marks = sorted(gaps)

    def shift(t: float) -> float:
        return t + sum(lost - _GAP_PAD_S for at, lost in marks if t > at)

    def mark(at: float, lost: float) -> tuple[float, float, str]:
        start = shift(at)
        return start, start + lost, f"(Passage d'environ {_duration_words(lost)} jamais reçu par Nova.)"

    pending = list(marks)
    for s, e, text in segments:
        while pending and pending[0][0] <= s:
            out.append(mark(*pending.pop(0)))
        out.append((shift(s), shift(e), text))
    out += [mark(at, lost) for at, lost in pending]
    return out


async def transcribe(note_id: str) -> list[tuple[float, float, str]]:
    meta = read(note_id)
    samples, gaps = await asyncio.to_thread(load_audio, note_id)
    duration = len(samples) / 16000
    real = duration + sum(lost - _GAP_PAD_S for _at, lost in gaps)
    _update(note_id, step="transcribing", progress=0.0, duration_s=round(real, 1))
    if duration - _GAP_PAD_S * len(gaps) < 1:
        raise ValueError("Enregistrement vide ou illisible")
    model = await _model()
    loop = asyncio.get_running_loop()

    def run() -> list[tuple[float, float, str]]:
        segs, _info = model.transcribe(samples, language=settings.voice.language, beam_size=1, vad_filter=True,
                                       vad_parameters={"min_silence_duration_ms": 700},
                                       condition_on_previous_text=False)
        out: list[tuple[float, float, str]] = []
        last = 0.0
        for seg in segs:
            out.append((seg.start, seg.end, seg.text))
            if seg.end - last > 15:   # avancement visible dans le Studio sans réécrire note.json sans cesse
                last = seg.end
                done = round(min(0.99, seg.end / duration), 3)
                loop.call_soon_threadsafe(lambda p=done: _progress(note_id, p))
        return out

    segments = await asyncio.to_thread(run)
    if not any(t.strip() for _s, _e, t in segments):
        raise ValueError("Aucune parole reconnue dans l'enregistrement")
    segments = _with_gaps(segments, gaps)
    md = segments_to_markdown(meta["title"], segments)
    with _mutex:
        _check_job()
        (_dir(note_id) / "transcription.md").write_text(md, encoding="utf-8")
    return segments


def _progress(note_id: str, value: float) -> None:
    """Avancement de la transcription (rappelé depuis la boucle) : note supprimée ou restaurée entre-temps, rien."""
    try:
        _update(note_id, progress=value)
    except NoteNotFound:
        pass


def _segments_from_markdown(md: str) -> list[tuple[float, float, str]]:
    """Transcription déjà faite (« rédiger de nouveau ») : les paragraphes horodatés redeviennent des segments."""
    out: list[tuple[float, float, str]] = []
    for m in re.finditer(r"^\*\*\[(?:(\d+):)?(\d{2}):(\d{2})\]\*\* (.+)$", md, re.M):
        h, mi, se, text = m.groups()
        t = int(h or 0) * 3600 + int(mi) * 60 + int(se)
        out.append((float(t), float(t), text))
    return out


# ---------------------------------------------------------------- rédaction des notes
NOTES_PROMPT = """Tu es un excellent preneur de notes. Voici la transcription automatique (avec des fautes possibles)
d'un enregistrement intitulé « {title} »{subject}. Rédige des notes de cours propres, en français, en Markdown :

- un titre « # … », puis un court résumé (3 phrases au plus) ;
- un plan avec des titres « ## » qui suivent le déroulé ;
- les notions importantes en **gras**, les définitions et formules mises en évidence, les exemples gardés ;
- les consignes (devoirs, dates, « important pour l'examen ») dans une section « ## À retenir et à faire » ;
- si c'est un cours : à la fin, « ## Questions pour réviser » (3 à 6 questions dont la réponse est dans le cours) ;
- si c'est une réunion ou un échange de travail : à la place, « ## Décisions » puis « ## Actions » (qui fait quoi,
  pour quand), sans questions de révision.

Corrige les erreurs évidentes de transcription (mots mal entendus) d'après le sens, sans rien inventer. Ignore les
bavardages, hésitations et bruits. {photos}Réponds uniquement avec les notes en Markdown, sans phrase d'introduction.

Transcription :
{transcript}"""

PHOTOS_PROMPT = ("Des photos ont été prises pendant l'enregistrement ; place chacune, telle quelle, à l'endroit des "
                 "notes qui parle de ce qu'on disait à ce moment : {lines}. ")


def _photo_lines(meta: dict[str, Any], segments: list[tuple[float, float, str]]) -> list[str]:
    lines = []
    for i, p in enumerate(meta.get("photos", []), 1):
        at = p.get("at")
        near = ""
        if at is not None and segments:
            close = min(segments, key=lambda s: abs(s[0] - at))
            near = f" (on disait : « {close[2].strip()[:120]} »)"
        when = f"à {_clock(at)}" if at is not None else "moment inconnu"
        lines.append(f"`![Photo {i}](images/{p['file']})` prise {when}{near}")
    return lines


def build_prompt(meta: dict[str, Any], segments: list[tuple[float, float, str]]) -> str:
    transcript = "\n".join(f"[{_clock(s)}] {t.strip()}" for s, _e, t in segments if t.strip())
    photos = _photo_lines(meta, segments)
    return NOTES_PROMPT.format(
        title=meta["title"], subject=f" (matière : {meta['subject']})" if meta.get("subject") else "",
        photos=PHOTOS_PROMPT.format(lines=" ; ".join(photos)) if photos else "", transcript=transcript)


async def _write_with_claude(prompt: str) -> str:
    """Claude Code en simple rédacteur : aucun outil, aucun connecteur, rien n'est gardé comme session."""
    from backend.oskit import tool_path
    from backend.setup import cloud_env
    from mcp_servers.claude_delegate import _claude_binary

    from .config import expand

    argv = [_claude_binary(), "-p", "--output-format", "json", "--tools", "", "--strict-mcp-config",
            "--no-session-persistence", "--system-prompt",
            "Tu rédiges des notes de cours en Markdown à partir d'une transcription. Tu réponds avec les notes, rien d'autre."]
    if settings.claude.model:
        argv += ["--model", settings.claude.model]
    env = {k: v for k, v in os.environ.items() if k not in {"CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"}}
    env["PATH"] = tool_path(env.get("PATH"))
    env.update(cloud_env())
    if settings.claude.config_dir.strip():
        env["CLAUDE_CONFIG_DIR"] = str(expand(settings.claude.config_dir))
    proc = await asyncio.create_subprocess_exec(*argv, cwd=str(settings.data_path), env=env,
                                                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.PIPE, limit=32 * 1024 * 1024)
    out, err = await asyncio.wait_for(proc.communicate(prompt.encode("utf-8")), timeout=1200)
    try:
        data = json.loads(out.decode("utf-8", errors="replace").strip().splitlines()[-1])
    except (ValueError, IndexError) as exc:
        raise RuntimeError(f"pas de réponse ({err.decode(errors='replace')[-200:]})") from exc
    text = str(data.get("result") or "").strip()
    if data.get("is_error") or not text:
        raise RuntimeError(text[:200] or "réponse vide")
    return text


async def _write_locally(prompt: str) -> str:
    """IA locale (PC à GPU s'il est libre, sinon la machine maison) : rien ne quitte la maison."""
    from . import llm
    from .router import Mode, Router

    router = Router(settings, _no_broadcast)
    route = await router.route(Mode.AUTO)
    if not route.engines:
        raise RuntimeError("Aucune IA locale ne répond (PC en veille, IA de la machine maison coupée)")
    text = ""
    last: Exception | None = None
    for engine in route.engines:
        try:
            text = ""
            async for chunk in llm.stream_chat(engine, [{"role": "user", "content": prompt}], None,
                                               first_token_timeout_s=300, idle_timeout_s=120):
                text += chunk.content or ""
            if text.strip():
                return text.strip()
        except Exception as exc:  # noqa: BLE001 - moteur suivant
            last = exc
    raise RuntimeError(str(last or "réponse vide"))


async def _no_broadcast(_ev: dict[str, Any]) -> None:
    return None


def _strip_fences(md: str) -> str:
    """Réponse emballée dans un bloc ```markdown … ``` : on garde le contenu."""
    m = re.fullmatch(r"\s*```(?:markdown|md)?\s*\n(.*)\n```\s*", md, re.S)
    return m.group(1) if m else md


def _ensure_photos(md: str, meta: dict[str, Any]) -> str:
    """Photos que l'IA n'a pas placées : ajoutées à la fin, aucune n'est perdue."""
    missing = [p for p in meta.get("photos", []) if f"images/{p['file']}" not in md]
    if not missing:
        return md
    extra = "\n\n## Photos\n\n" + "\n\n".join(
        f"![Photo prise à {_clock(p['at']) if p.get('at') is not None else '?'}](images/{p['file']})"
        for p in missing)
    return md.rstrip() + extra + "\n"


_WRITER_NAMES = {"claude": "Claude Code", "local": "IA locale"}


async def write_notes(note_id: str, segments: list[tuple[float, float, str]]) -> str:
    meta = _update(note_id, step="writing", progress=0.0)
    prompt = build_prompt(meta, segments)
    writer = settings.notes.writer
    attempts = ["claude", "local"] if writer == "auto" else [writer]
    errors: list[str] = []
    for who in attempts:
        try:
            md = await (_write_with_claude(prompt) if who == "claude" else _write_locally(prompt))
            md = _ensure_photos(_strip_fences(md).strip() + "\n", meta)
            with _mutex:
                _write_md(note_id, md)
                _update(note_id, writer=who, rev=int(read(note_id).get("rev") or 0) + 1)
            return md
        except Exception as exc:  # noqa: BLE001 - rédacteur suivant
            log.warning("Notes %s : rédaction par %s impossible : %s", note_id, who, exc)
            # Le nom de l'IA vient d'ici seulement : ses erreurs ne le répètent pas (« IA locale : IA locale : … »).
            errors.append(f"{_WRITER_NAMES.get(who, who)} : {exc}")
    # La transcription est déjà enregistrée : on le dit d'abord, puis pourquoi aucune IA n'a rédigé la page.
    raise RuntimeError("Transcription gardée, mais aucune IA n'a pu rédiger la page (" + " ; ".join(errors)[:400] + ")")


# ---------------------------------------------------------------- file de traitement
_queue: asyncio.Queue[str] | None = None
_on_change: Any = None
_on_ready: Any = None


def queue() -> asyncio.Queue[str]:
    global _queue
    if _queue is None:
        _queue = asyncio.Queue()
    return _queue


_waiting: set[str] = set()


def _enqueue(note_id: str) -> None:
    """Dans la file une seule fois (une note supprimée puis restaurée avant son tour n'y est pas deux fois)."""
    if note_id not in _waiting:
        _waiting.add(note_id)
        queue().put_nowait(note_id)


async def process(note_id: str) -> None:
    # Numéro des notes au début du traitement : restaurées entre-temps, il n'écrit plus rien (_check_job).
    token = _job.set(_generation)
    try:
        await _process(note_id)
    finally:
        _job.reset(token)


async def _process(note_id: str) -> None:
    _waiting.discard(note_id)
    try:
        meta = read(note_id)
    except (NoteNotFound, OSError, ValueError):
        return   # supprimée (ou illisible) avant son tour
    if meta.get("step") != "queued":
        return   # déjà traitée, ou plus à traiter
    redo = meta.get("redo") or "transcribing"
    try:
        if redo == "writing":
            segments = _segments_from_markdown((_dir(note_id) / "transcription.md").read_text(encoding="utf-8"))
        else:
            segments = await transcribe(note_id)
        await _notify()
        await write_notes(note_id, segments)
        meta = _update(note_id, step="done", progress=1.0, redo=None)
    except NoteNotFound:
        return   # supprimée pendant le traitement
    except Exception as exc:  # noqa: BLE001 - l'erreur est montrée sur la fiche, la file continue
        log.exception("Note %s", note_id)
        try:
            meta = _update(note_id, step="error", error=str(exc)[:500], redo=None)
        except NoteNotFound:
            return
    await _notify()
    if _on_ready is not None:
        try:
            await _on_ready(note_id, meta["title"], meta["step"] == "done", meta.get("error") or "")
        except Exception:  # noqa: BLE001 - l'alerte ratée n'empêche rien
            log.exception("Alerte de la note %s", note_id)
    try:
        from .memory import get_store

        await get_store().reindex()   # notes cherchables par Nova tout de suite
    except Exception:  # noqa: BLE001
        log.exception("Réindexation après la note %s", note_id)


async def _notify() -> None:
    if _on_change is not None:
        try:
            await _on_change()
        except Exception:  # noqa: BLE001
            log.exception("Diffusion d'une note")


def resume_pending() -> int:
    """Au démarrage : les notes restées en file ou en cours (Nova redémarré) repartent."""
    n = 0
    for m in listing():
        if m["step"] in ("queued", "transcribing", "writing"):
            if m["step"] != "queued":
                # Interrompue en route : elle reprend depuis la file. Coupée pendant la rédaction, la transcription
                # (parfois deux heures de cours) est déjà là : seule la rédaction est refaite.
                redo = "writing" if m["step"] == "writing" and (_dir(m["id"]) / "transcription.md").is_file() \
                    else m.get("redo")
                _update(m["id"], step="queued", redo=redo)
            _enqueue(m["id"])
            n += 1
    return n


async def worker_forever(on_change: Any = None, on_ready: Any = None) -> None:
    """Une note à la fois : Whisper et la rédaction sont lourds, et l'ordre d'arrivée est celui attendu.
    `on_ready(id, titre, réussie, erreur)` : alerte sur le téléphone à la fin."""
    global _on_change, _on_ready
    _on_change = on_change
    _on_ready = on_ready
    resumed = resume_pending()
    if resumed:
        log.info("Notes : %s traitement(s) repris", resumed)
    while True:
        note_id = await queue().get()
        try:
            await process(note_id)
        except Exception:  # noqa: BLE001 - une note en échec n'arrête jamais la file
            log.exception("Traitement de la note %s", note_id)
        finally:
            queue().task_done()
