"""Résumé du matin : rendez-vous du jour (agendas de Thunderbird, Google Agenda compris s'il y est ajouté), météo
(Open-Meteo : sans compte ni clé) et grands titres (fils RSS ou Atom choisis dans news.feeds). Chacun est facultatif :
une source absente ou en panne est simplement omise, le résumé part quand même."""

from __future__ import annotations

import asyncio
import html
import json
import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from .config import settings

log = logging.getLogger("nova.morning")

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
_PLACE_KEY = "weather_place"   # ville déjà cherchée : {"city", "latitude", "longitude", "name"}

# Codes météo de l'OMS repris par Open-Meteo, en mots simples.
_SKY = [((0,), "grand soleil"), ((1, 2), "éclaircies"), ((3,), "couvert"), ((45, 48), "brouillard"),
        ((51, 53, 55, 56, 57), "bruine"), ((61, 63, 80, 81), "pluie"), ((65, 82), "forte pluie"),
        ((66, 67), "pluie verglaçante"), ((71, 73, 75, 77, 85, 86), "neige"), ((95, 96, 99), "orages")]


def _sky(code: Any) -> str:
    return next((words for codes, words in _SKY if code in codes), "")


async def _get_json(url: str, params: dict[str, Any]) -> Any:
    async with httpx.AsyncClient(timeout=8.0) as client:
        resp = await client.get(url, params=params)
        resp.raise_for_status()
        return resp.json()


async def _place(memory: Any) -> dict[str, Any] | None:
    """Coordonnées de la ville réglée (weather.city), cherchées une fois puis gardées ; ou celles données."""
    w = settings.weather
    if w.latitude is not None and w.longitude is not None:
        return {"latitude": w.latitude, "longitude": w.longitude, "name": w.city.strip()}
    city = w.city.strip()
    if not city:
        return None
    saved = memory.kv_get(_PLACE_KEY) if memory else None
    if isinstance(saved, dict) and saved.get("city") == city:
        return saved
    data = await _get_json(GEOCODE_URL, {"name": city, "count": 1, "language": "fr", "format": "json"})
    hits = data.get("results") or []
    if not hits:
        log.warning("Météo : ville « %s » introuvable", city)
        return None
    # Deux décimales (~1 km) : assez pour la météo, sans adresse précise envoyée chaque matin.
    place = {"city": city, "latitude": round(hits[0]["latitude"], 2), "longitude": round(hits[0]["longitude"], 2),
             "name": hits[0].get("name") or city}
    if memory:
        memory.kv_set(_PLACE_KEY, place)
    return place


async def weather_today(memory: Any) -> dict[str, Any] | None:
    """{"name", "low", "high", "sky", "rain"} du jour ; None sans ville réglée ou si Open-Meteo ne répond pas."""
    try:
        place = await _place(memory)
        if not place:
            return None
        data = await _get_json(FORECAST_URL, {
            "latitude": place["latitude"], "longitude": place["longitude"], "timezone": "auto", "forecast_days": 1,
            "daily": "weather_code,temperature_2m_min,temperature_2m_max,precipitation_probability_max"})
        d = data["daily"]
        rain = d.get("precipitation_probability_max", [None])[0]
        return {"name": place.get("name") or "", "low": round(d["temperature_2m_min"][0]),
                "high": round(d["temperature_2m_max"][0]), "sky": _sky(d.get("weather_code", [None])[0]),
                "rain": round(rain) if isinstance(rain, int | float) else None}
    except Exception as exc:  # noqa: BLE001 - réseau, réponse inattendue : le résumé part sans la météo
        log.warning("Météo du matin impossible : %s", exc)
        return None


WET = ("pluie", "forte pluie", "orages", "bruine")


async def weather_line(memory: Any) -> str:
    """« Lyon : 3 à 9 °C, pluie (70 %) » ; vide sans ville réglée ou si Open-Meteo ne répond pas."""
    w = await weather_today(memory)
    if not w:
        return ""
    sky, rain = w["sky"], w["rain"]
    words = f"{w['low']} à {w['high']} °C" + (f", {sky}" if sky else "")
    if rain is not None and rain >= 30 and sky not in WET:
        words += f", risque de pluie ({rain} %)"
    elif rain is not None and rain >= 30:
        words += f" ({rain} %)"
    return f"{w['name']} : {words}" if w["name"] else words


def _local(iso: str) -> datetime:
    """ISO de Thunderbird (en UTC, « Z ») vers l'heure de la machine."""
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone().replace(tzinfo=None)


async def agenda_today(now: datetime | None = None) -> list[dict[str, str]] | None:
    """Rendez-vous du jour dans l'ordre, ceux de toute la journée d'abord : [{"time": "09h30" (vide : toute la
    journée), "title"}] ; None sans agenda lisible (Thunderbird fermé, agendas désactivés)."""
    from .mcp_hub import mcp_hub

    spec = mcp_hub.specs.get("thunderbird_listEvents")
    if spec is None:
        return None
    now = now or datetime.now()
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    start = midnight.astimezone()
    # Le jour d'après sur l'heure murale, puis le fuseau : le jour du changement d'heure dure 23 ou 25 heures, et
    # « start + 24 h » s'arrêtait à 23 h le dernier dimanche d'octobre.
    end = (midnight + timedelta(days=1)).astimezone()
    try:
        raw = await spec.func(startDate=start.isoformat(), endDate=end.isoformat(), maxResults=50)
        events = json.loads(raw) if isinstance(raw, str) else raw
    except Exception as exc:  # noqa: BLE001 - Thunderbird fermé : le résumé part sans l'agenda
        log.warning("Agenda du matin illisible : %s", exc)
        return None
    if isinstance(events, dict):   # {"error": …} : tous les agendas désactivés, Thunderbird pas prêt
        return None
    today = start.date()
    items: list[tuple[str, dict[str, str]]] = []
    for ev in events if isinstance(events, list) else []:
        if not isinstance(ev, dict) or ev.get("status") == "cancelled":
            continue
        if str(ev.get("myParticipationStatus") or "").upper() == "DECLINED":
            continue
        title = " ".join(str(ev.get("title") or "Sans titre").split())
        try:
            if ev.get("allDay"):
                items.append(("", {"time": "", "title": title}))
                continue
            at = _local(str(ev["startDate"]))
        except (KeyError, ValueError):
            continue
        if at.date() != today:   # commencé la veille (fin aujourd'hui) : pas un rendez-vous du jour
            continue
        items.append((at.strftime("%H%M"), {"time": f"{at:%H}h{at:%M}", "title": title}))
    items.sort(key=lambda x: x[0])
    return [item for _key, item in items]


async def agenda_line(now: datetime | None = None) -> str:
    """« agenda : 09h30 Dentiste, 18h00 Réunion école » ; « rien à l'agenda » ; vide sans agenda lisible."""
    items = await agenda_today(now)
    if items is None:
        return ""
    if not items:
        return "rien à l'agenda"
    texts = [f"{i['time']} {i['title']}" if i["time"] else f"{i['title']} (toute la journée)" for i in items]
    shown = ", ".join(text[:60] for text in texts[:4])
    return f"agenda : {shown}{', …' if len(items) > 4 else ''}"


_ATOM = "{http://www.w3.org/2005/Atom}"
_MAX_FEED = 2 * 1024 * 1024


def _text(node: Any) -> str:
    """Texte d'un élément du fil, entités décodées, balises HTML retirées (chapeaux en HTML de certains fils)."""
    if node is None:
        return ""
    raw = html.unescape("".join(node.itertext()))
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", raw)).split())


async def _feed_bytes(url: str) -> bytes:
    # En-tête HTTP : ASCII seulement (un accent faisait échouer chaque lecture).
    async with httpx.AsyncClient(timeout=8.0, follow_redirects=True,
                                 headers={"User-Agent": "Nova (morning summary)"}) as client:
        resp = await client.get(url)
        resp.raise_for_status()
    if len(resp.content) > _MAX_FEED:
        raise ValueError("fil trop gros")
    return resp.content


async def _feed_items(url: str) -> list[dict[str, str]]:
    """Articles d'un fil RSS ou Atom, dans son ordre (le plus récent en tête chez les journaux) : {"title",
    "summary"}, le chapeau pouvant être vide."""
    root = ET.fromstring(await _feed_bytes(url))
    items = []
    for node in root.findall(".//item"):
        items.append({"title": _text(node.find("title")), "summary": _text(node.find("description"))})
    if not items:
        for node in root.findall(f".//{_ATOM}entry"):
            summary = node.find(f"{_ATOM}summary")
            items.append({"title": _text(node.find(f"{_ATOM}title")),
                          "summary": _text(summary if summary is not None else node.find(f"{_ATOM}content"))})
    return [i for i in items if i["title"]]


async def _feed_titles(url: str) -> list[str]:
    return [i["title"] for i in await _feed_items(url)]


def _cut(title: str, n: int = 110) -> str:
    return title if len(title) <= n else title[:n - 1].rsplit(" ", 1)[0] + "…"


async def news_items(count: int) -> list[dict[str, str]]:
    """Les `count` premiers articles des fils réglés, pris tour à tour, sans doublon de titre ; vide sans fil réglé
    ou si aucun ne répond."""
    feeds = [f.strip() for f in settings.news.feeds if f.strip()]
    if not feeds or count < 1:
        return []
    results = await asyncio.gather(*(_feed_items(f) for f in feeds), return_exceptions=True)
    lists = []
    for url, res in zip(feeds, results, strict=True):
        if isinstance(res, BaseException):
            log.warning("Fil d'actualités %s illisible : %s", url, res)
        else:
            lists.append(res)
    picked: list[dict[str, str]] = []
    seen: set[str] = set()
    for rank in range(max((len(x) for x in lists), default=0)):
        for items in lists:
            if rank < len(items) and items[rank]["title"].lower() not in seen and len(picked) < count:
                seen.add(items[rank]["title"].lower())
                picked.append(items[rank])
    return picked


async def news_line() -> str:
    """« à la une : titre ; titre ; titre » : les premiers titres de chaque fil, pris tour à tour, sans doublon ; vide
    sans fil réglé ou si aucun ne répond."""
    picked = await news_items(settings.news.count)
    return "à la une : " + " ; ".join(_cut(i["title"]) for i in picked) if picked else ""


_ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"


def _seconds(duration: str) -> int:
    """« 00:12:51 », « 12:51 » ou « 771 » → secondes (0 si illisible)."""
    try:
        total = 0
        for part in duration.strip().split(":"):
            total = total * 60 + int(part)
        return total
    except ValueError:
        return 0


def _episodes(xml: bytes) -> list[dict[str, Any]]:
    channel = ET.fromstring(xml).find("channel")
    if channel is None:
        return []
    station = " ".join((channel.findtext(f"{_ITUNES}author") or "").split())
    out = []
    for item in channel.findall("item"):
        enclosure = item.find("enclosure")
        url = enclosure.get("url", "") if enclosure is not None else ""
        try:
            published = parsedate_to_datetime(item.findtext("pubDate") or "").astimezone().replace(tzinfo=None)
        except (TypeError, ValueError):
            continue
        if not url.startswith("https://"):
            continue
        out.append({"title": " ".join((item.findtext("title") or "").split()), "station": station, "url": url,
                    "published": published, "seconds": _seconds(item.findtext(f"{_ITUNES}duration") or "")})
    return out


async def radio_episode(now: datetime | None = None) -> dict[str, Any] | None:
    """Le journal le plus récent publié aujourd'hui parmi les fils de news.radio (ex. France Inter 6h30, 7h, 8h :
    à 7 h pile, celui de 7 h n'est pas encore en ligne, celui de 6 h 30 l'est) ; None sans fil, sans journal du jour,
    ou si aucun fil ne répond. {"title", "station", "url", "published", "seconds"}."""
    feeds = [f.strip() for f in settings.news.radio if f.strip()]
    if not feeds:
        return None
    now = now or datetime.now()
    results = await asyncio.gather(*(_feed_bytes(f) for f in feeds), return_exceptions=True)
    today: list[dict[str, Any]] = []
    for url, res in zip(feeds, results, strict=True):
        try:
            if isinstance(res, BaseException):
                raise res
            today += [e for e in _episodes(res) if e["published"].date() == now.date() and e["published"] <= now]
        except Exception as exc:  # noqa: BLE001 - un fil en panne n'empêche pas les autres
            log.warning("Journal de radio %s illisible : %s", url, exc)
    return max(today, key=lambda e: e["published"]) if today else None
