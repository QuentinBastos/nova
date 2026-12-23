"""Agenda du matin (morning_extras.agenda_today) : la journée demandée à Thunderbird va de minuit à minuit à l'heure
murale, y compris les jours de changement d'heure (23 ou 25 heures)."""

from __future__ import annotations

import asyncio
import os
import time
from datetime import datetime

import pytest

from backend import mcp_hub, morning_extras

pytestmark = pytest.mark.skipif(not hasattr(time, "tzset"), reason="time.tzset absent (Windows)")


@pytest.fixture
def paris():
    old = os.environ.get("TZ")
    os.environ["TZ"] = "Europe/Paris"
    time.tzset()
    yield
    if old is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = old
    time.tzset()


@pytest.mark.parametrize(("day", "end"), [
    (datetime(2026, 10, 25, 7), "2026-10-26T00:00:00+01:00"),   # passage à l'heure d'hiver : 25 heures
    (datetime(2027, 3, 28, 7), "2027-03-29T00:00:00+02:00"),    # passage à l'heure d'été : 23 heures
    (datetime(2026, 12, 23, 7), "2026-12-24T00:00:00+01:00"),
])
def test_la_journee_va_de_minuit_a_minuit(paris, monkeypatch, day, end):
    asked = {}

    class Spec:
        @staticmethod
        async def func(**kw):
            asked.update(kw)
            return []

    monkeypatch.setattr(mcp_hub.mcp_hub, "specs", {"thunderbird_listEvents": Spec})
    assert asyncio.run(morning_extras.agenda_today(day)) == []
    assert asked["startDate"].startswith(day.strftime("%Y-%m-%dT00:00:00"))
    assert asked["endDate"] == end
