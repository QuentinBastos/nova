"""Enregistrement du Studio troué (un morceau jamais arrivé) : la suite redevient lisible.

MediaRecorder découpe un seul flux : seul le morceau 0 porte l'en-tête du fichier (pistes, codec), les suivants
reprennent au milieu. Bout à bout, ils se lisent d'un trait ; mais s'il en manque un au milieu, le décodeur
bute sur le trou et s'arrête : tout ce qui suit était perdu. Ici, chaque suite de morceaux consécutifs après un
trou reçoit l'en-tête du morceau 0 et repart du premier bloc d'audio entier qu'on y trouve :
    WebM (Chrome, Firefox, Edge) : en-tête jusqu'au premier Cluster, taille du Segment rendue « inconnue » ;
        la suite repart d'un Cluster, ou d'un SimpleBlock placé dans un Cluster neuf de taille inconnue.
    MP4 fragmenté (Safari) : ftyp et moov, puis la suite à partir d'une boîte moof.
    Ogg : pages d'en-tête (position 0), puis la suite à partir d'une page « OggS ».
Format inconnu ou rien de lisible après le trou : la suite est mise bout à bout comme avant (mieux que rien).
"""

from __future__ import annotations

import struct

_EBML = b"\x1a\x45\xdf\xa3"
_SEGMENT = b"\x18\x53\x80\x67"
_CLUSTER = b"\x1f\x43\xb6\x75"
_CUES = b"\x1c\x53\xbb\x6b"
_TAGS = b"\x12\x54\xc3\x67"
_SIMPLE_BLOCK = 0xA3
_BLOCK_GROUP = 0xA0
# Cluster neuf, taille inconnue (8 octets à 1), horodatage 0 : les blocs gardent leur temps relatif.
_NEW_CLUSTER = _CLUSTER + b"\x01\xff\xff\xff\xff\xff\xff\xff" + b"\xe7\x81\x00"


def kind(head: bytes) -> str:
    """« webm », « mp4 », « ogg » ou « » d'après les premiers octets du morceau 0."""
    if head.startswith(_EBML):
        return "webm"
    if head[4:8] == b"ftyp":
        return "mp4"
    if head.startswith(b"OggS"):
        return "ogg"
    return ""


def extension(head: bytes) -> str:
    return {"webm": ".webm", "mp4": ".m4a", "ogg": ".ogg"}.get(kind(head), ".webm")


def header(first: bytes) -> bytes | None:
    """Ce qu'il faut remettre devant une suite de morceaux pour qu'elle se lise seule ; None si rien de sûr."""
    k = kind(first)
    if k == "webm":
        return _webm_header(first)
    if k == "mp4":
        return _mp4_header(first)
    if k == "ogg":
        return _ogg_header(first)
    return None


def resume(first: bytes, run: bytes) -> bytes | None:
    """Suite `run` (morceaux après un trou) rendue lisible avec l'en-tête du morceau 0 ; None si on n'y trouve
    rien de sûr (elle sera alors mise bout à bout, comme avant)."""
    head = header(first)
    if head is None:
        return None
    k = kind(first)
    if k == "webm":
        start = _webm_resync(run)
        if start is None:
            return None
        body = run[start:]
        return head + body if body.startswith(_CLUSTER) else head + _NEW_CLUSTER + body
    if k == "mp4":
        start = _mp4_resync(run)
        return None if start is None else head + run[start:]
    start = _ogg_resync(run)
    return None if start is None else head + run[start:]


# ---------------------------------------------------------------- WebM (EBML)
def _vint(data: bytes, pos: int) -> tuple[int, int, bool] | None:
    """Entier EBML à `pos` : (valeur, longueur, taille inconnue), None si illisible."""
    if pos >= len(data):
        return None
    first = data[pos]
    if first == 0:
        return None
    length = 8 - first.bit_length() + 1
    if pos + length > len(data):
        return None
    value = first & (0xFF >> length)
    for b in data[pos + 1:pos + length]:
        value = (value << 8) | b
    return value, length, value == (1 << (7 * length)) - 1


def _webm_header(first: bytes) -> bytes | None:
    seg = first.find(_SEGMENT)
    if seg < 0:
        return None
    size = _vint(first, seg + 4)
    if size is None:
        return None
    _value, length, _unknown = size
    cluster = first.find(_CLUSTER, seg)
    head = bytearray(first[:cluster] if cluster > 0 else first)
    # Taille du Segment rendue « inconnue » (même longueur, tous les bits à 1) : écrite par FFmpeg, elle
    # couvrirait des octets qui ne sont plus là et le lecteur chercherait la suite au mauvais endroit.
    head[seg + 4] = 0xFF >> (length - 1)
    head[seg + 5:seg + 4 + length] = b"\xff" * (length - 1)
    return bytes(head)


def _block_end(data: bytes, pos: int) -> int | None:
    """Fin d'un SimpleBlock ou d'un BlockGroup qui commencerait à `pos` ; None si ce n'en est pas un."""
    if pos >= len(data) or data[pos] not in (_SIMPLE_BLOCK, _BLOCK_GROUP):
        return None
    size = _vint(data, pos + 1)
    if size is None or size[2]:
        return None
    value, length, _ = size
    body = pos + 1 + length
    if data[pos] == _SIMPLE_BLOCK:
        track = _vint(data, body)
        # Numéro de piste (1 à 8 en pratique), horodatage relatif (2 octets), drapeaux : au moins 4 octets.
        if track is None or not 1 <= track[0] <= 8 or value < track[1] + 3 or value > 1 << 20:
            return None
    elif value > 1 << 20 or data[body:body + 1] not in (b"\xa1", b"\x9b", b"\xfb", b"\x75"):
        return None
    return body + value


def _next_is_element(data: bytes, pos: int) -> bool:
    if pos == len(data):
        return True
    return (_block_end(data, pos) is not None or data.startswith(_CLUSTER, pos)
            or data.startswith(_CUES, pos) or data.startswith(_TAGS, pos))


def _webm_resync(run: bytes) -> int | None:
    """Premier Cluster, ou premier bloc dont la fin tombe sur un autre élément (deux maillons vérifiés : un octet
    0xA3 au hasard dans l'audio ne suffit pas)."""
    limit = min(len(run), 4 * 1024 * 1024)
    cluster = run.find(_CLUSTER, 0, limit)
    for pos in range(cluster if cluster >= 0 else limit):
        end = _block_end(run, pos)
        if end is None or end > len(run):
            continue
        if end == len(run):
            return pos
        nxt = _block_end(run, end)
        if nxt is not None and nxt <= len(run) and _next_is_element(run, nxt):
            return pos
        if run.startswith(_CLUSTER, end):
            return pos
    return cluster if cluster >= 0 else None


# ---------------------------------------------------------------- MP4 fragmenté
def _boxes(data: bytes) -> list[tuple[int, bytes, int]]:
    """Boîtes du premier niveau : (début, type, taille) tant qu'elles se suivent."""
    out, pos = [], 0
    while pos + 8 <= len(data):
        size, typ = struct.unpack(">I4s", data[pos:pos + 8])
        if size == 1 and pos + 16 <= len(data):
            size = struct.unpack(">Q", data[pos + 8:pos + 16])[0]
        elif size == 0:
            size = len(data) - pos
        if size < 8:
            break
        out.append((pos, typ, size))
        pos += size
    return out


def _mp4_header(first: bytes) -> bytes | None:
    boxes = _boxes(first)
    moof = next((p for p, t, _s in boxes if t == b"moof"), None)
    if not any(t == b"moov" for _p, t, _s in boxes):
        return None
    return first[:moof] if moof is not None else first


def _mp4_resync(run: bytes) -> int | None:
    pos = run.find(b"moof")
    while pos >= 0:
        start = pos - 4
        if start >= 0:
            size = struct.unpack(">I", run[start:pos])[0]
            nxt = start + size
            if size >= 16 and (nxt >= len(run) or run[nxt + 4:nxt + 8] == b"mdat"):
                return start
        pos = run.find(b"moof", pos + 1)
    return None


# ---------------------------------------------------------------- Ogg
def _ogg_pages(data: bytes) -> list[tuple[int, int, int]]:
    """Pages complètes en tête : (début, fin, position granulaire)."""
    out, pos = [], 0
    while data.startswith(b"OggS", pos) and pos + 27 <= len(data):
        nseg = data[pos + 26]
        if pos + 27 + nseg > len(data):
            break
        end = pos + 27 + nseg + sum(data[pos + 27:pos + 27 + nseg])
        if end > len(data):
            break
        out.append((pos, end, struct.unpack("<q", data[pos + 6:pos + 14])[0]))
        pos = end
    return out


def _ogg_header(first: bytes) -> bytes | None:
    pages = _ogg_pages(first)
    end = 0
    for _start, stop, granule in pages:
        if granule != 0:
            break
        end = stop
    return first[:end] if end else None


def _ogg_resync(run: bytes) -> int | None:
    pos = run.find(b"OggS")
    while pos >= 0:
        if pos + 5 <= len(run) and run[pos + 4] == 0:
            return pos
        pos = run.find(b"OggS", pos + 1)
    return None
