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


@pytest.mark.skipif(not NODE, reason="Node requis")
def test_debut_de_serie_mensuelle_garde_le_31(tmp_path):
    """« le 31 de chaque mois » tapé en avril : premier rappel le 30 avril, série du 31 mars (envoyée au backend,
    qui repart du 31). Tapé le 30 avril après 9 h : 31 mai, pas 30 mai. « chaque mois » tapé un 31 après 9 h :
    30 du mois suivant, série de ce 31. Un rappel ordinaire n'a pas de début de série à part."""
    shutil.copy(WORK_UI / "when.ts", tmp_path / "when.ts")
    (tmp_path / "essai.mts").write_text("""
import { parseWhen } from './when.ts';
const p = (t, n) => { const r = parseWhen(t, new Date(n)); return [r.remindAt, r.recurAnchor ?? null]; };
console.log(JSON.stringify([
  p('loyer le 31 de chaque mois', '2027-04-12T10:00'),
  p('loyer le 31 de chaque mois', '2027-04-30T10:00'),
  p('relevé chaque mois', '2027-03-31T10:00'),
  p('sport tous les lundis', '2027-04-12T10:00'),
  p('loyer le 15 de chaque mois', '2027-04-12T10:00'),
  p('loyer le 31 de chaque mois à minuit', '2027-05-05T10:00'),
]));
""", encoding="utf-8")
    p = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60,
                       env={**os.environ, "TZ": "Europe/Paris"})
    if p.returncode and "strip-types" in p.stderr:
        pytest.skip("Node trop ancien pour --experimental-strip-types")
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout.strip().splitlines()[-1]) == [
        ["2027-04-30T09:00", "2027-03-31T09:00"],
        ["2027-05-31T09:00", "2027-03-31T09:00"],
        ["2027-04-30T09:00", "2027-03-31T09:00"],
        ["2027-04-19T09:00", "2027-04-12T09:00"],
        ["2027-04-15T09:00", None],
        ["2027-06-01T00:00", None],   # « à minuit » : rappel le lendemain du 31, pas de début de série à part
    ]


@pytest.mark.skipif(not NODE, reason="Node requis")
def test_erreur_reseau_dite_en_francais(tmp_path):
    """Réseau coupé (« Failed to fetch », « Load failed », « NetworkError… »), délai dépassé, réponse pas en JSON :
    une phrase en français. Un vrai bug (TypeError d'un autre genre) ou un message de Nova restent tels quels."""
    shutil.copy(WORK_UI.parent / "http.ts", tmp_path / "http.ts")
    (tmp_path / "essai.mts").write_text("""
import { errorText } from './http.ts';
const named = (name) => Object.assign(new Error('The operation was aborted.'), { name });
console.log(JSON.stringify([
  errorText(new TypeError('Failed to fetch')),
  errorText(new TypeError('Load failed'), true),
  errorText(new TypeError('NetworkError when attempting to fetch resource.')),
  errorText(named('TimeoutError')),
  errorText(named('AbortError')),
  errorText(new SyntaxError('Unexpected token < in JSON')),
  errorText(new TypeError('x is undefined')),
  errorText(new Error('Note introuvable')),
  errorText(null, true),
]));
""", encoding="utf-8")
    p = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    if p.returncode and "strip-types" in p.stderr:
        pytest.skip("Node trop ancien pour --experimental-strip-types")
    assert p.returncode == 0, p.stderr
    off = "Nova injoignable, vérifie la connexion à la machine maison"
    assert json.loads(p.stdout.strip().splitlines()[-1]) == [
        off, off, off, off, "demande interrompue", "réponse illisible de Nova", "x is undefined",
        "Note introuvable", "Erreur inattendue",
    ]


@pytest.mark.skipif(not NODE, reason="Node requis")
def test_le_29_02_sans_annee_comme_le_29_fevrier(tmp_path):
    """« le 29/02 » sans année : la prochaine année bissextile, comme « le 29 février » (avant : rien, et la date
    restait dans le titre). Les autres dates en chiffres ne changent pas."""
    shutil.copy(WORK_UI / "when.ts", tmp_path / "when.ts")
    (tmp_path / "essai.mts").write_text("""
import { parseWhen, stripWhen } from './when.ts';
const now = new Date(2027, 0, 10, 12, 0);
const w = (t: string, n = now) => { const r = parseWhen(t, n); return r ? [r.remindAt, stripWhen(t, r.match)] : null; };
console.log(JSON.stringify([
  w('Anniversaire de Léa le 29/02'), w('Anniversaire de Léa le 29 février'),
  w('Rdv le 15/01 à 10h'), w('Rdv le 05/01'), w('Rdv le 12/12/2026'), w('Le 31/02 rien'),
]));
""", encoding="utf-8")
    p = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60,
                       env={**os.environ, "TZ": "Europe/Paris"})
    if p.returncode and "strip-types" in p.stderr:
        pytest.skip("Node trop ancien pour --experimental-strip-types")
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout.strip().splitlines()[-1]) == [
        ["2028-02-29T09:00", "Anniversaire de Léa"], ["2028-02-29T09:00", "Anniversaire de Léa"],
        ["2027-01-15T10:00", "Rdv"], ["2028-01-05T09:00", "Rdv"], None, None,
    ]


@pytest.mark.skipif(not NODE, reason="Node requis")
def test_refus_sans_detail_en_francais(tmp_path):
    """Une réponse refusée sans message du backend : une phrase claire (« Nova ne répond pas »), plus « Erreur 500 »
    ni un code seul. Le code reste entre parenthèses pour le dépannage."""
    studio = ROOT / "livekit_app" / "components" / "studio"
    shutil.copy(studio / "http.ts", tmp_path / "http.ts")
    (tmp_path / "essai.mts").write_text("""
import { httpMessage } from './http.ts';
console.log(JSON.stringify([httpMessage(503), httpMessage(500, true), httpMessage(413), httpMessage(401),
  httpMessage(418)]));
""", encoding="utf-8")
    p = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    if p.returncode and "strip-types" in p.stderr:
        pytest.skip("Node trop ancien pour --experimental-strip-types")
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout.strip().splitlines()[-1]) == [
        "Nova ne répond pas (redémarrage en cours ?) (503)",
        "Nova a rencontré une erreur (voir son journal) (500)",
        "fichier trop gros (413)",
        "accès refusé : cet appareil n’est peut-être plus appairé (401)",
        "réponse inattendue de Nova (418)",
    ]
    import re
    bruts = [f"{f.relative_to(studio)}:{n}" for f in studio.rglob("*.ts*")
             for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1)
             if re.search(r"rreur \$\{\w+\.status\}|: `\$\{r\.status\}`", line)]
    assert bruts == []


def test_envoi_a_la_fermeture_mesure_en_octets():
    """keepalive est limité à 64 Ko en octets : une page d'emojis ou de chinois les dépasse bien avant 64 000
    caractères, et l'envoi trop gros échouait sans rien envoyer (dernière frappe perdue en quittant la page)."""
    src = (WORK_UI.parent / "notes" / "NotesView.tsx").read_text(encoding="utf-8")
    assert "body.length < 60_000" not in src
    assert "new TextEncoder().encode(body).length < 60_000" in src


@pytest.mark.skipif(not NODE, reason="Node requis")
def test_machines_en_une_ligne(tmp_path):
    """Sous « Machines » : tout va, la seule qui manque, ou combien sont allumées ; état du PC en trois mots."""
    shutil.copy(WORK_UI.parent / "desktopNode.ts", tmp_path / "desktopNode.ts")
    (tmp_path / "essai.mts").write_text("""
import { desktopState, desktopVram, machinesSummary, seenWhen } from './desktopNode.ts';
const midi = +new Date(2026, 11, 26, 12), hier = (() => { const h = new Date(); h.setDate(h.getDate() - 1); h.setHours(7, 29); return +h / 1000; })();
const m = (label, on, off) => ({ label, on, off });
const ia = (on) => m('IA locale', on, 'coupée'), pc = (on) => m('PC', on, 'en veille'), c = (on) => m('Claude', on, 'hors ligne');
const d = (x) => desktopState({ online: true, power_on: true, ...x }).text;
console.log(JSON.stringify({
  lignes: [[ia(true), pc(true), c(true)], [ia(true), pc(false), c(true)], [ia(false), pc(false), c(true)],
           [ia(true), pc(false), c(true), m('Voix', false, 'éteinte')], [ia(false), c(false)],
           [ia(false), { ...m('PC', false, 'allumé, IA coupée'), warn: true }, c(true)]].map(machinesSummary),
  pc: [d({ model_loaded: true }), d({ loaded_models: [{ name: 'x', vram_bytes: 1 }], private_loaded: true }), d({}),
       d({ online: false }), d({ waking: true }), d({ online: false, power_on: false }),
       d({ online: false, power_on: false, awake_offline: true }), d({ online: false, power_on: false, sleep_asked: true }),
       d({ online: false, power_on: false, seen_at: hier, unreachable: true }),
       d({ online: false, power_on: false, seen_at: hier })],
  vu: [seenWhen(+new Date(2026, 11, 26, 7, 9) / 1000, midi), seenWhen(+new Date(2026, 11, 25, 7, 29) / 1000, midi),
       seenWhen(+new Date(2026, 11, 3, 23, 5) / 1000, midi)],
  place: [desktopVram({ loaded_models: [{ name: 'x', vram_bytes: 18 * 2 ** 30 }] }), desktopVram({})],
}));
""", encoding="utf-8")
    p = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    if p.returncode and "strip-types" in p.stderr:
        pytest.skip("Node trop ancien pour --experimental-strip-types")
    assert p.returncode == 0, p.stderr
    out = json.loads(p.stdout.strip().splitlines()[-1])
    assert out["lignes"] == ["Tout est allumé", "PC en veille", "1 sur 3 allumée", "2 sur 4 allumées",
                             "Tout est éteint", "PC allumé, IA coupée"]
    assert out["pc"] == ["Allumé, modèle chargé", "Allumé, modèle Privé chargé", "Allumé, modèle pas chargé",
                         "Allumé, IA coupée", "Réveil en cours", "Ne répond pas", "Allumé, hors Tailscale", "En veille",
                         "Injoignable, vu hier à 7 h 29", "Ne répond pas, vu hier à 7 h 29"]
    assert out["vu"] == ["à 7 h 09", "hier à 7 h 29", "le 3 décembre à 23 h 05"]
    assert out["place"] == ["18 Go", ""]
