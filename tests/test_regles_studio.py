"""Règles du Studio exécutées par Node (sans navigateur) : bloc « Demain » de la vue Aujourd'hui (rules.ts : le soir
seulement, tâches dont le jour le plus proche est demain), tailles en Go du PC à GPU (desktopNode.ts)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORK_UI = ROOT / "livekit_app" / "components" / "studio" / "work"
NODE = shutil.which("node")


@pytest.mark.skipif(not NODE, reason="Node requis")
def test_demain_le_soir(tmp_path):
    shutil.copy(WORK_UI / "rules.ts", tmp_path / "rules.ts")
    (tmp_path / "essai.mts").write_text("""
import { isEveningAt, isTomorrowAt } from './rules.ts';
const now = '2026-12-22T19:30';
const t = (due, remind_at = '', done = false) => ({ due, remind_at, done });
console.log(JSON.stringify({
  echeanceDemain: isTomorrowAt(t('2026-12-23'), now),
  rappelDemain: isTomorrowAt(t('', '2026-12-23T09:00'), now),
  rappelAujourdhuiEcheanceDemain: isTomorrowAt(t('2026-12-23', '2026-12-22T21:00'), now),
  apresDemain: isTomorrowAt(t('2026-12-24'), now),
  faite: isTomorrowAt(t('2026-12-23', '', true), now),
  soir: isEveningAt(now),
  apresMidi: isEveningAt('2026-12-22T17:59'),
  dixHuitHeures: isEveningAt('2026-12-22T18:00'),
}));
""", encoding="utf-8")
    p = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60,
                       env={**os.environ, "TZ": "Europe/Paris"})
    if p.returncode and "strip-types" in p.stderr:
        pytest.skip("Node trop ancien pour --experimental-strip-types")
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout.strip().splitlines()[-1]) == {
        "echeanceDemain": True, "rappelDemain": True, "rappelAujourdhuiEcheanceDemain": False,
        "apresDemain": False, "faite": False, "soir": True, "apresMidi": False, "dixHuitHeures": True,
    }


@pytest.mark.skipif(not NODE, reason="Node requis")
def test_taille_en_go_une_seule_regle(tmp_path):
    # desktopNode.gigabytes sert au PC à GPU (Machines) et aux modèles (DesktopModels) : une seule copie.
    studio = WORK_UI.parent
    assert "function gigabytes" not in (studio / "DesktopModels.tsx").read_text(encoding="utf-8")
    shutil.copy(studio / "desktopNode.ts", tmp_path / "desktopNode.ts")
    (tmp_path / "essai.mts").write_text(
        "import { gigabytes } from './desktopNode.ts';\n"
        "console.log(JSON.stringify([gigabytes(8.5 * 2 ** 30), gigabytes(12.4 * 2 ** 30)]));\n", encoding="utf-8")
    p = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    if p.returncode and "strip-types" in p.stderr:
        pytest.skip("Node trop ancien pour --experimental-strip-types")
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout.strip().splitlines()[-1]) == ["8,5 Go", "12 Go"]



@pytest.mark.skipif(not NODE, reason="Node requis")
def test_vendredi_soir_le_prochain_jour_qui_a_des_taches(tmp_path):
    """A-048 : demain vide, le bloc du soir montre le premier jour qui a des tâches dans les trois jours (un
    vendredi soir sans rien le week-end : lundi) ; une tâche le samedi reste « demain » ; rien : pas de bloc."""
    shutil.copy(WORK_UI / "rules.ts", tmp_path / "rules.ts")
    (tmp_path / "essai.mts").write_text("""
import { nextDayWithTasks } from './rules.ts';
const friday = '2027-01-08T19:30';
const t = (title, due, remind_at = '', done = false) => ({ title, due, remind_at, done });
const pick = (r) => r && { day: r.day, offset: r.offset, titles: r.tasks.map((x) => x.title) };
console.log(JSON.stringify({
  lundi: pick(nextDayWithTasks([t('rapport', '', '2027-01-11T10:00'), t('fait', '2027-01-09', '', true)], friday)),
  samedi: pick(nextDayWithTasks([t('marché', '2027-01-09'), t('rapport', '', '2027-01-11T10:00')], friday)),
  rien: pick(nextDayWithTasks([t('loin', '2027-01-15')], friday)),
}));
""", encoding="utf-8")
    p = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60,
                       env={**os.environ, "TZ": "Europe/Paris"})
    if p.returncode and "strip-types" in p.stderr:
        pytest.skip("Node trop ancien pour --experimental-strip-types")
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout.strip().splitlines()[-1]) == {
        "lundi": {"day": "2027-01-11", "offset": 3, "titles": ["rapport"]},
        "samedi": {"day": "2027-01-09", "offset": 1, "titles": ["marché"]},
        "rien": None,
    }
