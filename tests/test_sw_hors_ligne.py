"""Service worker : page « Nova injoignable » à la place de l'erreur du navigateur (essais JavaScript par node)."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

SW = Path(__file__).resolve().parent.parent / "livekit_app" / "public" / "sw.js"
NODE = shutil.which("node")

_HARNESS = r"""
const fs = require('fs');
const vm = require('vm');
const [swPath, mode, net, ua] = process.argv.slice(2);
const handlers = {};
const self = {
  addEventListener: (name, fn) => { handlers[name] = fn; },
  skipWaiting: () => {}, clients: { claim: async () => {} }, navigator: { userAgent: ua },
  location: { origin: 'https://nova.example' }, registration: {},
};
const fetch = async () => {
  if (net === 'network') throw new TypeError('Failed to fetch');
  return new Response('page de Nova', { status: Number(net) });
};
vm.runInNewContext(fs.readFileSync(swPath, 'utf8'), { self, fetch, console, URL, Number, JSON, Response });
(async () => {
  let answered = null;
  handlers.fetch({ request: { mode, url: 'https://nova.example/' }, respondWith: (p) => { answered = p; } });
  if (!answered) { console.log(JSON.stringify({ intercepted: false })); return; }
  const res = await answered;
  console.log(JSON.stringify({ intercepted: true, status: res.status, body: await res.text() }));
})();
"""

ANDROID = "Mozilla/5.0 (Linux; Android 16; Pixel 10 Pro) Chrome/140"
IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 19_0 like Mac OS X) Safari/605"


def _run(tmp_path: Path, mode: str, net: str, ua: str = ANDROID) -> dict:
    harness = tmp_path / "harness.cjs"
    harness.write_text(_HARNESS, encoding="utf-8")
    out = subprocess.run([NODE, str(harness), str(SW), mode, net, ua], capture_output=True, text=True,
                         encoding="utf-8", timeout=30, check=True)
    return json.loads(out.stdout)


pytestmark = pytest.mark.skipif(NODE is None, reason="node absent")


def test_tailscale_coupe_page_nova_avec_bouton(tmp_path):
    r = _run(tmp_path, "navigate", "network")
    assert r["intercepted"] and r["status"] == 503
    assert "Nova injoignable" in r["body"] and "Tailscale est-il activé" in r["body"]
    assert "Ouvrir Tailscale" in r["body"] and "package=com.tailscale.ipn" in r["body"]
    # Lien accepté du web par Tailscale (BROWSABLE) : l'écran MAIN/LAUNCHER renvoyait vers la fiche Play Store.
    assert "intent://navigate/main/devices#Intent;scheme=tailscale;" in r["body"]
    assert "LAUNCHER" not in r["body"]
    assert "Réessayer" in r["body"] and "<svg" in r["body"]   # planète écrite dans la page, rien à télécharger
    assert "\u2014" not in r["body"]   # pas de tiret cadratin


def test_iphone_sans_bouton_android(tmp_path):
    r = _run(tmp_path, "navigate", "network", IPHONE)
    assert "Nova injoignable" in r["body"] and "Ouvrir Tailscale" not in r["body"]


def test_nova_arrete_sur_la_machine_maison(tmp_path):
    r = _run(tmp_path, "navigate", "502")
    assert r["status"] == 503 and "Nova ne répond pas" in r["body"] and "Ouvrir Tailscale" not in r["body"]


def test_page_normale_et_api_intactes(tmp_path):
    ok = _run(tmp_path, "navigate", "200")
    assert ok["status"] == 200 and ok["body"] == "page de Nova"
    assert _run(tmp_path, "cors", "network") == {"intercepted": False}   # appels à l'API : pas touchés
    assert _run(tmp_path, "navigate", "401")["status"] == 401             # appairage : réponse d'origine


def test_nouvel_essai_automatique(tmp_path):
    """Retour depuis Tailscale : la page vérifie tout de suite puis toutes les 2 secondes tant qu'elle est affichée,
    par une requête légère, et ne se recharge que quand Nova répond."""
    body = _run(tmp_path, "navigate", "network")["body"]
    assert "La page se recharge toute seule dès que Nova répond." in body
    assert "setInterval(probe, 2000)" in body and "method: 'HEAD'" in body
    assert "if (r.ok) location.reload()" in body
    assert "document.visibilityState !== 'visible'" in body and "'visibilitychange'" in body
