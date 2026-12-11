"""Relecture 1, lot interface : page hors ligne du service worker (machine maison, iPhone, ordinateur,
notification touchée), drapeau des notifications après un nouvel appairage, bandeau « Hors connexion »."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SW = ROOT / "livekit_app" / "public" / "sw.js"
STUDIO = ROOT / "livekit_app" / "components" / "studio"
NODE = shutil.which("node")

_HARNESS = r"""
const fs = require('fs');
const vm = require('vm');
const [swPath, mode, net, ua, origin] = process.argv.slice(2);
const handlers = {};
const loc = new URL(origin);
const self = {
  addEventListener: (name, fn) => { handlers[name] = fn; },
  skipWaiting: () => {}, clients: { claim: async () => {} }, navigator: { userAgent: ua },
  location: { origin: loc.origin, hostname: loc.hostname }, registration: {},
};
const fetch = async () => {
  if (net === 'network') throw new TypeError('Failed to fetch');
  return new Response('page de Nova', { status: Number(net) });
};
vm.runInNewContext(fs.readFileSync(swPath, 'utf8'), { self, fetch, console, URL, Number, JSON, Response, String });
(async () => {
  let answered = null;
  handlers.fetch({ request: { mode, url: origin + '/' }, respondWith: (p) => { answered = p; } });
  if (!answered) { console.log(JSON.stringify({ intercepted: false })); return; }
  const res = await answered;
  const body = await res.text();
  // Script de la page : une notification touchée (message « nova-open ») mène à la page visée.
  const followed = [];
  const m = body.match(/<script>([\s\S]*?)<\/script>/);
  if (m) {
    for (const target of ['/?ticket=12', 'https://ailleurs.example/x']) {
      const listeners = [];
      const page = {
        navigator: { serviceWorker: { addEventListener: (n, fn) => listeners.push(fn), startMessages: () => {} } },
        location: { href: origin + '/', origin: loc.origin },
        URL,
      };
      vm.runInNewContext(m[1], page);
      listeners.forEach((fn) => fn({ data: { type: 'nova-open', url: target } }));
      followed.push(page.location.href);
    }
  }
  console.log(JSON.stringify({ intercepted: true, status: res.status, body, followed }));
})();
"""

ANDROID = "Mozilla/5.0 (Linux; Android 16; Pixel 10 Pro) Chrome/140"
IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 19_0 like Mac OS X) Safari/605"
MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 15_0) AppleWebKit/605 Chrome/140"
WINDOWS = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/140"
REMOTE = "https://nova.example.ts.net:8430"


def _run(tmp_path: Path, net: str, ua: str, origin: str = REMOTE, mode: str = "navigate") -> dict:
    harness = tmp_path / "harness.cjs"
    harness.write_text(_HARNESS, encoding="utf-8")
    out = subprocess.run([NODE, str(harness), str(SW), mode, net, ua, origin], capture_output=True, text=True,
                         encoding="utf-8", timeout=30, check=True)
    return json.loads(out.stdout)


node_only = pytest.mark.skipif(NODE is None, reason="node absent")


@node_only
@pytest.mark.parametrize("origin", ["http://127.0.0.1:8430", "http://localhost:8430", "http://[::1]:8430"])
@pytest.mark.parametrize("net", ["network", "502"])
def test_machine_maison_ne_parle_pas_de_tailscale(tmp_path, origin, net):
    r = _run(tmp_path, net, MAC, origin)
    assert r["status"] == 503 and "Nova ne répond pas" in r["body"]
    assert "cette machine" in r["body"] and "Nova.app" in r["body"]
    assert "Tailscale" not in r["body"] and "téléphone" not in r["body"] and "Android" not in r["body"]


@node_only
def test_machine_maison_windows_sans_nova_app(tmp_path):
    r = _run(tmp_path, "network", WINDOWS, "http://127.0.0.1:8430")
    assert "cette machine" in r["body"] and "Nova.app" not in r["body"] and "Tailscale" not in r["body"]


@node_only
def test_iphone_consignes_ios(tmp_path):
    r = _run(tmp_path, "network", IPHONE)
    assert "Nova injoignable" in r["body"] and "ce téléphone" in r["body"]
    assert "VPN On Demand" in r["body"] and "Android" not in r["body"] and "Ouvrir Tailscale" not in r["body"]


@node_only
def test_ordinateur_distant_sans_telephone(tmp_path):
    r = _run(tmp_path, "network", MAC)
    assert "Nova injoignable" in r["body"] and "cet appareil" in r["body"]
    assert "téléphone" not in r["body"] and "Android" not in r["body"] and "VPN On Demand" not in r["body"]


@node_only
def test_android_bouton_et_fiche_play_store(tmp_path):
    r = _run(tmp_path, "network", ANDROID)
    assert "Ouvrir Tailscale" in r["body"] and "VPN permanent" in r["body"] and "Play Store" in r["body"]
    assert "\u2014" not in r["body"]


@node_only
def test_nova_arrete_a_distance_sans_panneau_machines(tmp_path):
    r = _run(tmp_path, "502", ANDROID)
    assert "Nova ne répond pas" in r["body"] and "panneau Machines" not in r["body"]
    assert "Nova.app sur un Mac" in r["body"] and "Ouvrir Tailscale" not in r["body"]


@node_only
def test_notification_touchee_depuis_la_page_hors_ligne(tmp_path):
    r = _run(tmp_path, "network", ANDROID)
    # Même origine : la page suit le lien ; autre origine : elle reste où elle est.
    assert r["followed"] == [REMOTE + "/?ticket=12", REMOTE + "/"]


@node_only
def test_page_normale_intacte_sur_la_machine_maison(tmp_path):
    ok = _run(tmp_path, "200", MAC, "http://127.0.0.1:8430")
    assert ok["status"] == 200 and ok["body"] == "page de Nova"
    assert _run(tmp_path, "network", MAC, "http://127.0.0.1:8430", mode="cors") == {"intercepted": False}


def test_nouvel_appairage_oublie_le_drapeau_des_notifications():
    push = (STUDIO / "work" / "push.ts").read_text(encoding="utf-8")
    gate = (STUDIO / "NovaGate.tsx").read_text(encoding="utf-8")
    assert "export function forgetPushAttachment()" in push
    assert "localStorage.removeItem(ATTACHED_KEY)" in push
    paired = gate[gate.index("onPaired={() => {"):]
    assert paired.index("forgetPushAttachment();") < paired.index("}}")


def test_bandeau_hors_connexion_pour_les_tickets():
    api = (STUDIO / "work" / "api.ts").read_text(encoding="utf-8")
    ws = (STUDIO / "work" / "Workspace.tsx").read_text(encoding="utf-8")
    assert "throw new NovaOfflineError(" in api
    assert "setBoardOffline(e instanceof NovaOfflineError)" in api
    assert "boardDown && data.boardOffline" in ws
