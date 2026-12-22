"""Résumé du matin : rendez-vous du jour (agendas de Thunderbird) et météo (Open-Meteo). Ni Thunderbird ni réseau :
l'outil et les réponses d'Open-Meteo sont simulés."""

import asyncio
import json
from datetime import UTC, datetime

import pytest

from backend import alerts, morning_extras
from backend.config import settings
from backend.mcp_hub import mcp_hub

NOW = datetime(2026, 12, 22, 7, 30)


def _utc(local: str) -> str:
    """Heure de la machine → ISO en UTC, comme Thunderbird."""
    return datetime.fromisoformat(local).astimezone().astimezone(UTC).isoformat().replace("+00:00", "Z")


class _Spec:
    def __init__(self, result):
        self.result, self.calls = result, []

    async def func(self, **kw):
        self.calls.append(kw)
        if isinstance(self.result, Exception):
            raise self.result
        return json.dumps(self.result)


@pytest.fixture
def agenda(monkeypatch):
    def put(result):
        spec = _Spec(result)
        monkeypatch.setitem(mcp_hub.specs, "thunderbird_listEvents", spec)
        return spec
    yield put


def test_rendez_vous_du_jour_dans_l_ordre(agenda):
    spec = agenda([
        {"title": "Réunion école", "startDate": _utc("2026-12-22T18:00"), "allDay": False},
        {"title": "Dentiste", "startDate": _utc("2026-12-22T09:30"), "allDay": False},
        {"title": "Anniversaire de Léa", "startDate": "2026-12-22T00:00:00.000Z", "allDay": True},
        {"title": "Annulé", "startDate": _utc("2026-12-22T10:00"), "status": "cancelled"},
        {"title": "Refusé", "startDate": _utc("2026-12-22T11:00"), "myParticipationStatus": "DECLINED"},
        {"title": "Fin de nuit", "startDate": _utc("2026-12-21T23:00"), "allDay": False},
    ])
    line = asyncio.run(morning_extras.agenda_line(NOW))
    assert line == "agenda : Anniversaire de Léa (toute la journée), 09h30 Dentiste, 18h00 Réunion école"
    asked = spec.calls[0]
    assert asked["startDate"].startswith("2026-12-22T00:00:00") and asked["endDate"].startswith("2026-12-23T00:00:00")


@pytest.mark.parametrize("result,expected", [
    ([], "rien à l'agenda"),
    ({"error": "All calendars are disabled"}, ""),   # agendas désactivés : on n'en parle pas
    (RuntimeError("Thunderbird fermé"), ""),
])
def test_agenda_vide_ou_illisible(agenda, result, expected):
    agenda(result)
    assert asyncio.run(morning_extras.agenda_line(NOW)) == expected


def test_sans_thunderbird_pas_de_ligne(monkeypatch):
    monkeypatch.delitem(mcp_hub.specs, "thunderbird_listEvents", raising=False)
    assert asyncio.run(morning_extras.agenda_line(NOW)) == ""


def test_plus_de_quatre_rendez_vous(agenda):
    agenda([{"title": f"R{h}", "startDate": _utc(f"2026-12-22T{h:02d}:00")} for h in range(8, 14)])
    assert asyncio.run(morning_extras.agenda_line(NOW)).endswith("11h00 R11, …")


class _Memory:
    def __init__(self):
        self.kv = {}

    def kv_get(self, key, default=None):
        return self.kv.get(key, default)

    def kv_set(self, key, value):
        self.kv[key] = value


@pytest.fixture
def open_meteo(monkeypatch):
    calls = []

    def setup(daily, hits=({"name": "Lyon", "latitude": 45.758, "longitude": 4.835},)):
        async def fake(url, params):
            calls.append((url, params))
            if url == morning_extras.GEOCODE_URL:
                return {"results": list(hits)}
            return {"daily": daily}
        monkeypatch.setattr(morning_extras, "_get_json", fake)
        return calls
    return setup


def _daily(code, low, high, rain):
    return {"weather_code": [code], "temperature_2m_min": [low], "temperature_2m_max": [high],
            "precipitation_probability_max": [rain]}


def test_meteo_de_la_ville_cherchee_une_fois(monkeypatch, open_meteo):
    monkeypatch.setattr(settings.weather, "city", "Lyon")
    calls = open_meteo(_daily(61, 2.6, 8.7, 70))
    memory = _Memory()
    assert asyncio.run(morning_extras.weather_line(memory)) == "Lyon : 3 à 9 °C, pluie (70 %)"
    assert asyncio.run(morning_extras.weather_line(memory)) == "Lyon : 3 à 9 °C, pluie (70 %)"
    assert [u for u, _p in calls].count(morning_extras.GEOCODE_URL) == 1   # ville gardée
    forecast = next(p for u, p in calls if u == morning_extras.FORECAST_URL)
    assert (forecast["latitude"], forecast["longitude"]) == (45.76, 4.83)   # ~1 km, pas l'adresse


def test_meteo_risque_de_pluie_et_beau_temps(monkeypatch, open_meteo):
    monkeypatch.setattr(settings.weather, "city", "Lyon")
    open_meteo(_daily(2, -1.2, 6, 40))
    assert asyncio.run(morning_extras.weather_line(_Memory())) == "Lyon : -1 à 6 °C, éclaircies, risque de pluie (40 %)"


def test_meteo_sans_ville_ni_reseau(monkeypatch, open_meteo):
    monkeypatch.setattr(settings.weather, "city", "")
    assert asyncio.run(morning_extras.weather_line(_Memory())) == ""

    async def down(url, params):
        raise OSError("réseau coupé")
    monkeypatch.setattr(settings.weather, "city", "Lyon")
    monkeypatch.setattr(morning_extras, "_get_json", down)
    assert asyncio.run(morning_extras.weather_line(_Memory())) == ""
    monkeypatch.setattr(settings.weather, "city", "Nullepartville")
    open_meteo(_daily(0, 1, 2, 0), hits=())
    assert asyncio.run(morning_extras.weather_line(_Memory())) == ""


def test_coordonnees_donnees_sans_recherche(monkeypatch, open_meteo):
    monkeypatch.setattr(settings.weather, "latitude", 48.85)
    monkeypatch.setattr(settings.weather, "longitude", 2.35)
    monkeypatch.setattr(settings.weather, "city", "")
    calls = open_meteo(_daily(0, 5, 12, 0))
    assert asyncio.run(morning_extras.weather_line(None)) == "5 à 12 °C, grand soleil"
    assert all(u != morning_extras.GEOCODE_URL for u, _p in calls)


def test_resume_du_matin_dans_l_ordre(monkeypatch):
    async def weather(_memory):
        return "Lyon : 3 à 9 °C"

    async def agenda_line():
        return "agenda : 09h30 Dentiste"
    monkeypatch.setattr(morning_extras, "weather_line", weather)
    monkeypatch.setattr(morning_extras, "agenda_line", agenda_line)
    monkeypatch.setattr(settings.work, "github_repo", "", raising=False)
    body = asyncio.run(alerts.morning_summary())["body"]
    assert body.startswith("Lyon : 3 à 9 °C · agenda : 09h30 Dentiste · ")


RSS = """<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>Journal</title>
<item><title>Premier titre &amp; suite</title></item><item><title><![CDATA[Deuxième   titre]]></title></item>
<item><title>Troisième titre</title></item></channel></rss>"""
ATOM = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><title>Blog</title>
<entry><title>Atom un</title></entry><entry><title>Premier titre &amp; suite</title></entry></feed>"""


@pytest.fixture
def feeds(monkeypatch):
    """Fils simulés : le vrai lecteur (_feed_titles) lit les pages, le réseau est remplacé."""
    import httpx

    real = httpx.AsyncClient

    def setup(pages, count=3):
        def handler(request):
            page = pages[str(request.url)]
            if isinstance(page, Exception):
                raise httpx.ConnectError(str(page), request=request)
            return httpx.Response(200, content=page.encode())

        monkeypatch.setattr(morning_extras.httpx, "AsyncClient",
                            lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
        monkeypatch.setattr(settings.news, "feeds", list(pages))
        monkeypatch.setattr(settings.news, "count", count)
    return setup


def test_titres_pris_tour_a_tour_sans_doublon(feeds):
    feeds({"https://a.example/rss": RSS, "https://b.example/atom": ATOM}, count=4)
    assert asyncio.run(morning_extras.news_line()) == \
        "à la une : Premier titre & suite ; Atom un ; Deuxième titre ; Troisième titre"


def test_fil_en_panne_les_autres_restent(feeds):
    feeds({"https://a.example/rss": OSError("coupé"), "https://b.example/atom": ATOM})
    assert asyncio.run(morning_extras.news_line()) == "à la une : Atom un ; Premier titre & suite"
    feeds({"https://a.example/rss": OSError("coupé")})
    assert asyncio.run(morning_extras.news_line()) == ""


def test_titre_trop_long_coupe(feeds):
    long = "Mot " * 60
    feeds({"https://a.example/rss": RSS.replace("Troisième titre", long)}, count=3)
    last = asyncio.run(morning_extras.news_line()).split(" ; ")[-1]
    assert last.endswith("…") and len(last) <= 110


def test_sans_fil_pas_de_titres(monkeypatch):
    monkeypatch.setattr(settings.news, "feeds", [])
    assert asyncio.run(morning_extras.news_line()) == ""


def test_titres_en_fin_de_resume(monkeypatch):
    async def news():
        return "à la une : Titre"

    async def nothing(*_a):
        return ""
    monkeypatch.setattr(morning_extras, "weather_line", nothing)
    monkeypatch.setattr(morning_extras, "agenda_line", nothing)
    monkeypatch.setattr(morning_extras, "news_line", news)
    monkeypatch.setattr(settings.work, "github_repo", "", raising=False)
    assert asyncio.run(alerts.morning_summary())["body"].endswith(" · à la une : Titre")


def test_chapeaux_des_articles(feeds):
    """Flash info parlé : chaque article garde son chapeau, HTML retiré (RSS « description », Atom « summary »)."""
    rss = RSS.replace("<title>Premier titre &amp; suite</title>",
                      "<title>Premier titre &amp; suite</title>"
                      "<description>&lt;p&gt;Un &lt;b&gt;chapeau&lt;/b&gt; en HTML.&lt;/p&gt;</description>")
    atom = ATOM.replace("<title>Atom un</title>", "<title>Atom un</title><summary>Résumé Atom.</summary>")
    feeds({"https://a.example/rss": rss, "https://b.example/atom": atom})
    items = asyncio.run(morning_extras.news_items(3))
    assert items == [{"title": "Premier titre & suite", "summary": "Un chapeau en HTML."},
                     {"title": "Atom un", "summary": "Résumé Atom."},
                     {"title": "Deuxième titre", "summary": ""}]
