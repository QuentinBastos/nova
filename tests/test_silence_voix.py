"""Conversation vocale : fin de phrase décidée par le volume du micro (livekit_app/components/studio/silence.ts),
jouée dans node avec des volumes simulés par tranches de 100 ms."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

SILENCE_TS = Path(__file__).resolve().parent.parent / "livekit_app" / "components" / "studio" / "silence.ts"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node absent")

SCRIPT = """
import { SilenceWatch } from './silence.ts';
const scenarios = JSON.parse(process.argv[2]);
const out = {};
for (const [name, levels] of Object.entries(scenarios)) {
  const w = new SilenceWatch();
  let verdict = 'listening', at = 0;
  for (const [i, rms] of levels.entries()) {
    verdict = w.feed(rms);
    if (verdict !== 'listening') { at = (i + 1) * 100; break; }
  }
  out[name] = [verdict, at];
}
console.log(JSON.stringify(out));
"""


def _run(tmp_path, scenarios):
    shutil.copy(SILENCE_TS, tmp_path / "silence.ts")
    (tmp_path / "essai.mts").write_text(SCRIPT, encoding="utf-8")
    p = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts"),
                        json.dumps(scenarios)], capture_output=True, text=True, encoding="utf-8", timeout=30,
                       env={**os.environ})
    if p.returncode and "strip-types" in p.stderr:
        pytest.skip("Node trop ancien pour --experimental-strip-types")
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def speech(seconds, loud=0.2, gap=0.004):
    """Parole : des mots de 300 ms séparés de 100 ms de blanc."""
    return [gap if i % 4 == 3 else loud for i in range(int(seconds * 10))]


def test_fin_de_phrase(tmp_path):
    quiet = [0.004] * 40
    r = _run(tmp_path, {
        # On parle dès l'ouverture du micro : la phrase n'est pas jetée.
        "tout_de_suite": speech(1.5) + quiet,
        # Un temps de réflexion avant de parler.
        "apres_un_blanc": [0.004] * 20 + speech(2) + quiet,
        # Longue phrase de 6 s : pas coupée au milieu (les blancs entre les mots ne font pas 1,3 s).
        "longue": speech(6) + quiet,
        # Rue ou pièce bruyante : le bruit de fond seul n'est pas de la parole.
        "bruit_seul": [0.05] * 90,
        "bruit_puis_parole": [0.05] * 20 + speech(2, loud=0.3, gap=0.05) + [0.05] * 40,
        "rien": [0.003] * 90,
        # « Oui » dit dès l'ouverture du micro : compté une fois le bruit de fond connu.
        "oui_tout_de_suite": speech(0.4) + quiet,
    })
    assert r["tout_de_suite"] == ["done", 2800]      # 1,5 s de parole + 1,3 s de silence
    assert r["apres_un_blanc"] == ["done", 5200]   # la parole simulée finit par un blanc de 100 ms
    assert r["longue"] == ["done", 7200]
    assert r["bruit_seul"] == ["nothing", 7000]
    assert r["bruit_puis_parole"][0] == "done"
    assert r["rien"] == ["nothing", 7000]
    assert r["oui_tout_de_suite"] == ["done", 1600]   # 0,3 s de parole + 1,3 s de silence
