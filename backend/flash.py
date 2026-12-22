"""Flash info parlé : un bulletin façon radio (date, météo, agenda, rappels du jour, titres de l'actualité avec leur
chapeau) lu par la voix de Nova (Kokoro, sur la machine maison) et gardé une semaine, en MP3. Préparé à l'heure
choisie (Réglages > Notifications, `flash_time`) ; la notification l'ouvre dans le Studio, qui le lance. Aucun modèle
de langue : le texte vient tel quel des sources (rien d'inventé, et le PC à GPU peut dormir à 7 h)."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import morning_extras, work
from .config import settings

log = logging.getLogger("nova.flash")

KEEP_DAYS = 7
FRESH_S = 120          # deux demandes coup sur coup (notification et bouton) : un seul bulletin
SUMMARY_CHARS = 320    # chapeau d'un article : ses premières phrases jusqu'à cette longueur
_ID = re.compile(r"^\d{8}-\d{4}$")
_DAYS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
_MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
           "novembre", "décembre"]

_voice: Any = None
_memory: Any = None   # base de Nova : la ville de la météo déjà cherchée y est gardée
_lock = asyncio.Lock()


def setup(voice: Any, memory: Any = None) -> None:
    global _voice, _memory
    _voice, _memory = voice, memory


def available() -> bool:
    """La voix de la machine maison (Kokoro) est installée : sans elle, pas de flash."""
    return bool(_voice and _voice.availability()["tts"])


def folder() -> Path:
    return settings.data_path / "flash"


# ---------------------------------------------------------------- texte du bulletin


def hour_words(h: int, m: int = 0) -> str:
    """7 h 05 → « 7 heures 5 » ; midi, minuit ; ce que la voix lit sans hésiter."""
    base = "minuit" if h == 0 else "midi" if h == 12 else f"{h} heure{'s' if h > 1 else ''}"
    return f"{base} {m}" if m else base


def _clock(hhmm: str) -> str:
    """« 09h30 » (agenda) → « 9 heures 30 »."""
    h, m = hhmm.split("h")
    return hour_words(int(h), int(m))


def sayable(text: str) -> str:
    """Prêt à lire : guillemets retirés, « % » en toutes lettres, points de suspension, espaces normalisés."""
    text = re.sub(r"[«»\"“”„]", "", text)
    text = re.sub(r"\s*%", " pour cent", text)
    text = text.replace("…", ".")
    return " ".join(text.split())


def _end(sentence: str) -> str:
    sentence = sentence.strip().rstrip(" ,;:")
    return sentence if sentence.endswith((".", "!", "?")) else sentence + "."


def first_sentences(text: str, limit: int = SUMMARY_CHARS) -> str:
    """Les premières phrases entières de `text` sous `limit` caractères (la première au moins, coupée si elle
    n'en finit pas)."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    sentences = re.split(r"(?<=[.!?])\s+", text)
    out = sentences[0]
    for s in sentences[1:]:
        if len(out) + 1 + len(s) > limit:
            break
        out += " " + s
    if len(out) > limit + 100:   # une seule phrase interminable
        out = out[:limit].rsplit(" ", 1)[0] + "."
    return out


def _degrees(n: int) -> str:
    return f"moins {-n}" if n < 0 else str(n)


def weather_words(w: dict[str, Any] | None) -> str:
    if not w:
        return ""
    where = f" à {w['name']}" if w.get("name") else ""
    temp = (f"{_degrees(w['low'])} degrés" if w["low"] == w["high"]
            else f"de {_degrees(w['low'])} à {_degrees(w['high'])} degrés")
    words = f"La météo{where} : {w['sky']}, {temp}" if w.get("sky") else f"La météo{where} : {temp}"
    rain = w.get("rain")
    # Ciel déjà pluvieux : le risque ne se dit que s'il reste incertain (« pluie, 100 pour cent » n'apprend rien).
    if rain is not None and rain >= 30 and w.get("sky") not in morning_extras.WET:
        words += f", et un risque de pluie de {rain} pour cent"
    elif rain is not None and 30 <= rain < 80:
        words += f", {rain} pour cent de risque"
    return _end(words)


def _short_title(title: str) -> str:
    """Titre d'un rappel ou d'un rendez-vous sans ses parenthèses (numéro de commande, précisions) : à l'oral,
    « commande 95AILAMWE4IZY » n'apprend rien."""
    return sayable(re.sub(r"\s*\([^)]*\)", "", title)) or sayable(title)


def agenda_words(items: list[dict[str, str]] | None) -> str:
    if items is None:   # Thunderbird fermé, pas d'agenda : on n'en parle pas
        return ""
    if not items:
        return "Rien à ton agenda aujourd'hui."
    said = [f"{_short_title(i['title'])} toute la journée" if not i["time"]
            else f"à {_clock(i['time'])}, {_short_title(i['title'])}" for i in items[:6]]
    more = ", et d'autres rendez-vous" if len(items) > 6 else ""
    return _end("À ton agenda : " + " ; ".join(said) + more)


def todo_words(due: list[dict[str, Any]]) -> str:
    if not due:
        return ""
    late = sum(1 for t in due if work.todo_bucket(t) == "retard")
    today = len(due) - late
    counts = " et ".join(x for x in (f"{late} en retard" if late else "",
                                      f"{today} pour aujourd'hui" if today else "") if x)
    titles = [_short_title(t["title"]) for t in due[:4]]
    named = titles[0] if len(titles) == 1 else ", ".join(titles[:-1]) + " et " + titles[-1]
    return _end(f"Côté rappels, {counts} : {named}" + (", entre autres" if len(due) > 4 else ""))


def article_words(item: dict[str, str]) -> str:
    title = _end(sayable(item["title"]))
    summary = sayable(first_sentences(item.get("summary") or ""))
    if not summary or summary.lower().startswith(item["title"].lower()[:40]):
        return title
    return f"{title} {_end(summary)}"


def _greeting(now: datetime) -> str:
    name = settings.user.name.strip()
    day = "1er" if now.day == 1 else str(now.day)
    return (f"Bonjour {name}. " if name else "Bonjour. ") + \
        f"Nous sommes le {_DAYS[now.weekday()]} {day} {_MONTHS[now.month - 1]}, il est " \
        f"{hour_words(now.hour, now.minute)}. Voici ton flash info."


def _goodbye(now: datetime) -> str:
    wish = "Bonne journée" if now.hour < 12 else "Bon après-midi" if now.hour < 18 else "Bonne soirée"
    return f"C'était ton flash info. {wish} !"


async def script(now: datetime) -> tuple[list[str], list[str]]:
    """Les paragraphes du bulletin, lus un à un, et ce qu'il contient (« la météo », « 6 titres »…)."""
    count = settings.news.flash_count
    weather, agenda, news = await asyncio.gather(morning_extras.weather_today(_memory),
                                                 morning_extras.agenda_today(now),
                                                 morning_extras.news_items(count))
    try:
        due = work.todos_urgent()
    except Exception:  # noqa: BLE001 - base occupée : le bulletin part sans les rappels
        log.exception("Rappels du flash")
        due = []
    parts = [_greeting(now)]
    has: list[str] = []
    for words, label in ((weather_words(weather), "la météo"), (agenda_words(agenda), "ton agenda"),
                         (todo_words(due), "tes rappels")):
        if words:
            parts.append(words)
            has.append(label)
    if news:
        parts.append("Les titres de l'actualité.")
        parts += [article_words(item) for item in news]
        has.append(f"{len(news)} titre{'s' if len(news) > 1 else ''} de l'actualité")
    parts.append(_goodbye(now))
    return parts, has


# ---------------------------------------------------------------- bulletins gardés


def _encode(samples: Any, rate: int, stem: Path) -> str:
    """MP3 (léger à télécharger sur le téléphone) ; WAV si cette libsndfile ne sait pas l'écrire."""
    import soundfile as sf

    try:
        sf.write(stem.with_suffix(".mp3"), samples, rate, format="MP3")
        return stem.with_suffix(".mp3").name
    except Exception:  # noqa: BLE001 - libsndfile sans encodeur MP3 (avant 1.1)
        stem.with_suffix(".mp3").unlink(missing_ok=True)
        sf.write(stem.with_suffix(".wav"), samples, rate, format="WAV")
        return stem.with_suffix(".wav").name


def get(fid: str) -> dict[str, Any] | None:
    if not _ID.match(fid):
        return None
    try:
        meta = json.loads((folder() / f"{fid}.json").read_text())
    except (OSError, ValueError):
        return None
    return meta if isinstance(meta, dict) else None


def latest() -> dict[str, Any] | None:
    try:
        ids = sorted(p.stem for p in folder().glob("*.json") if _ID.match(p.stem))
    except OSError:
        return None
    return get(ids[-1]) if ids else None


def audio_file(fid: str) -> Path | None:
    meta = get(fid)
    if not meta:
        return None
    path = folder() / str(meta.get("audio") or "")
    return path if path.is_file() and path.parent == folder() else None


def _prune(now: datetime) -> None:
    oldest = (now - timedelta(days=KEEP_DAYS)).strftime("%Y%m%d")
    for p in folder().iterdir():
        if _ID.match(p.stem) and p.stem[:8] < oldest:
            p.unlink(missing_ok=True)


def describe(has: list[str]) -> str:
    """« la météo, ton agenda et 6 titres de l'actualité »."""
    return has[0] if len(has) == 1 else ", ".join(has[:-1]) + " et " + has[-1] if has else "les nouvelles"


async def build(now: datetime | None = None) -> dict[str, Any]:
    """Écrit, lit et garde un bulletin ; un bulletin fait il y a moins de deux minutes est rendu tel quel."""
    if not available():
        raise RuntimeError("La voix de Nova (Kokoro) n'est pas installée sur la machine maison")
    async with _lock:
        last = latest()
        if last and time.time() - float(last.get("made_at") or 0) < FRESH_S:
            return last
        now = now or datetime.now()
        parts, has = await script(now)
        started = time.monotonic()
        samples, rate = await _voice.speak_parts(parts)
        out = folder()
        out.mkdir(parents=True, exist_ok=True)
        fid = now.strftime("%Y%m%d-%H%M")
        audio = await asyncio.to_thread(_encode, samples, rate, out / fid)
        meta = {"id": fid, "at": now.isoformat(timespec="minutes"), "made_at": time.time(), "parts": parts,
                "contains": describe(has), "seconds": round(len(samples) / rate), "audio": audio}
        tmp = out / f"{fid}.json.tmp"
        tmp.write_text(json.dumps(meta, ensure_ascii=False))
        tmp.replace(out / f"{fid}.json")
        await asyncio.to_thread(_prune, now)
        log.info("Flash info %s : %d s de voix, lu en %.0f s", fid, meta["seconds"], time.monotonic() - started)
        return meta


def duration_words(seconds: int) -> str:
    m, s = divmod(int(seconds), 60)
    return f"{m} min {s:02d}" if m else f"{s} s"
