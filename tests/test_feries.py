"""Jours fériés (P8) : « En semaine seulement » (flash, résumé du matin) et les tâches répétées les jours ouvrés
sautent le week-end et les fériés de France métropolitaine. Même règle côté backend (feries.py) et Studio
(when.ts)."""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import date, datetime
from pathlib import Path

import pytest

from backend import alerts, feries, work

ROOT = Path(__file__).resolve().parent.parent
WORK_UI = ROOT / "livekit_app" / "components" / "studio" / "work"
NODE = shutil.which("node")


def test_paques_et_feries_mobiles():
    assert [feries.easter(y).isoformat() for y in (2024, 2025, 2026, 2027, 2038)] == [
        "2024-03-31", "2025-04-20", "2026-04-05", "2027-03-28", "2038-04-25"]
    # 2026 : lundi de Pâques, Ascension, lundi de Pentecôte
    assert all(feries.is_holiday(d) for d in (date(2026, 4, 6), date(2026, 5, 14), date(2026, 5, 25)))
    assert not feries.is_holiday(date(2026, 4, 5))       # Pâques est un dimanche, pas un férié en plus


def test_noel_et_jour_de_l_an_sautes():
    assert feries.is_working_day(date(2026, 12, 24))      # jeudi ordinaire
    assert not feries.is_working_day(date(2026, 12, 25))  # Noël, un vendredi
    assert not feries.is_working_day(date(2027, 1, 1))    # jour de l'an, un vendredi
    # « En semaine seulement » : rien à Noël, rien le samedi, tout le jeudi
    assert alerts.weekend_off(True, datetime(2026, 12, 25, 7))
    assert not alerts.weekend_off(True, datetime(2026, 12, 24, 7))
    assert not alerts.weekend_off(False, datetime(2026, 12, 25, 7))


def test_rappel_jours_ouvres_saute_les_feries():
    after_thursday = work.next_occurrence("2026-12-24T09:00", "ouvres", now=datetime(2026, 12, 24, 9, 30))
    assert after_thursday == "2026-12-28T09:00"           # ni Noël, ni le week-end
    assert work.next_occurrence("2026-12-31T09:00", "ouvres", now=datetime(2026, 12, 31, 9, 30)) == \
        "2027-01-04T09:00"
    assert work.next_occurrence("2026-12-22T09:00", "ouvres", now=datetime(2026, 12, 22, 9, 30)) == \
        "2026-12-23T09:00"                                # un jour ordinaire ne change pas


@pytest.mark.skipif(not NODE, reason="Node requis")
def test_le_studio_a_les_memes_feries_que_le_backend(tmp_path):
    shutil.copy(WORK_UI / "when.ts", tmp_path / "when.ts")
    (tmp_path / "essai.mts").write_text("""
import { easter, isWorkingDay } from './when.ts';
const out = {};
for (let y = 1900; y <= 2200; y++) {
  const e = easter(y);
  out[y] = `${e.getFullYear()}-${String(e.getMonth() + 1).padStart(2, '0')}-${String(e.getDate()).padStart(2, '0')}`;
}
const days = [];
for (let d = new Date(2026, 0, 1); d.getFullYear() < 2028; d.setDate(d.getDate() + 1))
  if (!isWorkingDay(d)) days.push(`${d.getFullYear()}-${d.getMonth() + 1}-${d.getDate()}`);
console.log(JSON.stringify({ easter: out, off: days }));
""", encoding="utf-8")
    p = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts")],
                       capture_output=True, text=True, timeout=30)
    if p.returncode and "strip-types" in p.stderr:
        pytest.skip("Node trop ancien pour --experimental-strip-types")
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert got["easter"] == {str(y): feries.easter(y).isoformat() for y in range(1900, 2201)}
    off = []
    d = date(2026, 1, 1)
    while d.year < 2028:
        if not feries.is_working_day(d):
            off.append(f"{d.year}-{d.month}-{d.day}")
        d = date.fromordinal(d.toordinal() + 1)
    assert got["off"] == off
