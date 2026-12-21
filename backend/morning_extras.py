"""Résumé du matin : rendez-vous du jour (agendas de Thunderbird, Google Agenda compris s'il y est ajouté), météo
(Open-Meteo : sans compte ni clé) et grands titres (fils RSS ou Atom choisis dans news.feeds). Chacun est facultatif :
une source absente ou en panne est simplement omise, le résumé part quand même."""

from __future__ import annotations

import asyncio
import html
import json
import logging
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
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


async def weather_line(memory: Any) -> str:
    """« Lyon : 3 à 9 °C, pluie (70 %) » ; vide sans ville réglée ou si Open-Meteo ne répond pas."""
    try:
        place = await _place(memory)
        if not place:
            return ""
        data = await _get_json(FORECAST_URL, {
            "latitude": place["latitude"], "longitude": place["longitude"], "timezone": "auto", "forecast_days": 1,
            "daily": "weather_code,temperature_2m_min,temperature_2m_max,precipitation_probability_max"})
        d = data["daily"]
        low, high = round(d["temperature_2m_min"][0]), round(d["temperature_2m_max"][0])
        rain = d.get("precipitation_probability_max", [None])[0]
        sky = _sky(d.get("weather_code", [None])[0])
        words = f"{low} à {high} °C" + (f", {sky}" if sky else "")
        if isinstance(rain, int | float) and rain >= 30 and sky not in ("pluie", "forte pluie", "orages", "bruine"):
            words += f", risque de pluie ({round(rain)} %)"
        elif isinstance(rain, int | float) and rain >= 30:
            words += f" ({round(rain)} %)"
        return f"{place['name']} : {words}" if place.get("name") else words
    except Exception as exc:  # noqa: BLE001 - réseau, réponse inattendue : le résumé part sans la météo
        log.warning("Météo du matin impossible : %s", exc)
        return ""


def _local(iso: str) -> datetime:
    """ISO de Thunderbird (en UTC, « Z ») vers l'heure de la machine."""
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone().replace(tzinfo=None)


async def agenda_line(now: datetime | None = None) -> str:
    """« agenda : 09h30 Dentiste, 18h00 Réunion école » ; « rien à l'agenda » ; vide sans agenda lisible."""
    from .mcp_hub import mcp_hub

    spec = mcp_hub.specs.get("thunderbird_listEvents")
    if spec is None:
        return ""
    now = now or datetime.now()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone()
    end = start + timedelta(days=1)
    try:
        raw = await spec.func(startDate=start.isoformat(), endDate=end.isoformat(), maxResults=50)
        events = json.loads(raw) if isinstance(raw, str) else raw
    except Exception as exc:  # noqa: BLE001 - Thunderbird fermé : le résumé part sans l'agenda
        log.warning("Agenda du matin illisible : %s", exc)
        return ""
    if isinstance(events, dict):   # {"error": …} : tous les agendas désactivés, Thunderbird pas prêt
        return ""
    today = start.date()
    items: list[tuple[str, str]] = []
    for ev in events if isinstance(events, list) else []:
        if not isinstance(ev, dict) or ev.get("status") == "cancelled":
            continue
        if str(ev.get("myParticipationStatus") or "").upper() == "DECLINED":
            continue
        title = " ".join(str(ev.get("title") or "Sans titre").split())
        try:
            if ev.get("allDay"):
                items.append(("", f"{title} (toute la journée)"))
                continue
            at = _local(str(ev["startDate"]))
        except (KeyError, ValueError):
            continue
        if at.date() != today:   # commencé la veille (fin aujourd'hui) : pas un rendez-vous du jour
            continue
        items.append((at.strftime("%H%M"), f"{at:%H}h{at:%M} {title}"))
    if not items:
        return "rien à l'agenda"
    items.sort()
    shown = ", ".join(text[:60] for _key, text in items[:4])
    return f"agenda : {shown}{', …' if len(items) > 4 else ''}"


_ATOM = "{http://www.w3.org/2005/Atom}"
_MAX_FEED = 2 * 1024 * 1024


async def _feed_titles(url: str) -> list[str]:
    """Titres d'un fil RSS ou Atom, dans son ordre (le plus récent en tête chez les journaux)."""
    # En-tête HTTP : ASCII seulement (un accent faisait échouer chaque lecture).
    async with httpx.AsyncClient(timeout=8.0, follow_redirects=True,
                                 headers={"User-Agent": "Nova (morning summary)"}) as client:
        resp = await client.get(url)
        resp.raise_for_status()
    if len(resp.content) > _MAX_FEED:
        raise ValueError("fil trop gros")
    root = ET.fromstring(resp.content)
    nodes = root.findall(".//item/title") or root.findall(f".//{_ATOM}entry/{_ATOM}title")
    titles = []
    for node in nodes:
        title = " ".join(html.unescape("".join(node.itertext())).split())
        if title:
            titles.append(title)
    return titles


def _cut(title: str, n: int = 110) -> str:
    return title if len(title) <= n else title[:n - 1].rsplit(" ", 1)[0] + "…"


async def news_line() -> str:
    """« à la une : titre ; titre ; titre » : les premiers titres de chaque fil, pris tour à tour, sans doublon ; vide
    sans fil réglé ou si aucun ne répond."""
    feeds = [f.strip() for f in settings.news.feeds if f.strip()]
    if not feeds or settings.news.count < 1:
        return ""
    results = await asyncio.gather(*(_feed_titles(f) for f in feeds), return_exceptions=True)
    lists = []
    for url, res in zip(feeds, results, strict=True):
        if isinstance(res, BaseException):
            log.warning("Fil d'actualités %s illisible : %s", url, res)
        else:
            lists.append(res)
    picked: list[str] = []
    seen: set[str] = set()
    for rank in range(max((len(x) for x in lists), default=0)):
        for titles in lists:
            if rank < len(titles) and titles[rank].lower() not in seen and len(picked) < settings.news.count:
                seen.add(titles[rank].lower())
                picked.append(_cut(titles[rank]))
    return "à la une : " + " ; ".join(picked) if picked else ""
