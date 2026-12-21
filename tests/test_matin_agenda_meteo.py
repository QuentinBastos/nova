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
