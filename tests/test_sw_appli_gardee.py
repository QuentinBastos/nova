"""Appli gardée sur l'appareil par le service worker (livekit_app/public/sw.js) : ouverte quand Nova ne répond pas,
jamais à la place d'une page fraîche. Le vrai fichier tourne dans node, avec un faux réseau et de faux caches.
Le parcours au navigateur est dans e2e/tests/pwa-hors-connexion.spec.ts."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SW = ROOT / "livekit_app" / "public" / "sw.js"
STUDIO = ROOT / "livekit_app" / "components" / "studio"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node absent")

_HARNESS = r"""
const fs = require('fs');
const vm = require('vm');
const [swPath, origin, scenario] = process.argv.slice(2);

// ---- faux caches (mêmes règles que ceux du navigateur, pour ce que sw.js utilise)
const stores = new Map();
const pathOf = (r) => new URL(typeof r === 'string' ? r : r.url, origin).pathname;
const cacheOf = (name) => ({
  match: async (r) => stores.get(name)?.get(pathOf(r))?.clone(),
  put: async (r, res) => { stores.get(name).set(pathOf(r), res); },
});
const caches = {
  keys: async () => [...stores.keys()],
  open: async (name) => { if (!stores.has(name)) stores.set(name, new Map()); return cacheOf(name); },
  delete: async (name) => stores.delete(name),
  match: async (r) => {
    for (const name of stores.keys()) { const hit = await cacheOf(name).match(r); if (hit) return hit; }
  },
};

// ---- faux réseau : net.mode « ok », « down » (échec), « hang » (jamais de réponse) ou un code HTTP
const net = { mode: 'ok', build: 'a', broken: null, log: [], cacheControl: 'public, max-age=31536000, immutable' };
const page = (b) => `<html><link rel="stylesheet" href="/_next/static/css/${b}.css"/>` +
  `<script src="/_next/static/chunks/commun.js"></script><script src="/_next/static/chunks/app/page-${b}.js"></script>build ${b}</html>`;
const fetch = async (r) => {
  const path = pathOf(r);
  net.log.push(path);
  if (net.mode === 'hang') return new Promise(() => {});
  if (net.mode === 'down') throw new TypeError('Failed to fetch');
  if (net.mode !== 'ok') return new Response('relais', { status: net.mode });
  if (path === '/') return new Response(page(net.build), { status: 200 });
  if (net.broken && path.includes(net.broken)) return new Response('absent', { status: 404 });
  return new Response(`contenu ${path}`, { status: 200, headers: { 'Cache-Control': net.cacheControl } });
};

const handlers = {};
const loc = new URL(origin);
const self = {
  addEventListener: (name, fn) => { handlers[name] = fn; },
  skipWaiting: () => {}, clients: { claim: async () => {} }, navigator: { userAgent: 'Android' },
  location: { origin: loc.origin, hostname: loc.hostname }, registration: {}, caches,
};
// Délai de l'ouverture raccourci : 4 s deviennent 40 ms.
const fast = (fn, ms, ...a) => setTimeout(fn, ms / 100, ...a);
vm.runInNewContext(fs.readFileSync(swPath, 'utf8'),
  { self, fetch, console, URL, Number, JSON, Response, setTimeout: fast });

async function install() {
  const waits = [];
  handlers.install({ waitUntil: (p) => waits.push(p) });
  await Promise.all(waits);
}
async function ask(path, mode = 'cors', method = 'GET') {
  const waits = [];
  let answered = null;
  handlers.fetch({
    request: { mode, method, url: loc.origin + path },
    respondWith: (p) => { answered = p; }, waitUntil: (p) => waits.push(p),
  });
  if (!answered) return null;
  const res = await answered;
  const out = { status: res.status, body: await res.text() };
  if (net.mode !== 'hang') while (waits.length) await waits.shift();
  return out;
}
const open = (path = '/') => ask(path, 'navigate');
const kept = () => Object.fromEntries([...stores].map(([, m], i) => [i, [...m.keys()].sort()]));

const scenarios = {
  async ouverture() {
    await install();
    const after = kept();
    net.mode = 'down';
    return { after, page: await open('/?view=todo'), css: await ask('/_next/static/css/a.css'),
      image: await ask('/icons/nova-mark.svg'), share: await open('/share?text=x') };
  },
  async sans_rien() { net.mode = 'down'; await install(); return { page: await open(), kept: kept() }; },
  async relais() { await install(); net.mode = 502; const page = await open(); return { page }; },
  async muet() { await install(); net.mode = 'hang'; return { page: await open() }; },
  async en_ligne() {
    await install();
    net.build = 'b';
    const page = await open();
    const after = kept();
    net.mode = 'down';
    return { page, after, offline: await open(), log: net.log };
  },
  async mise_a_jour_ratee() {
    await install();
    net.build = 'b'; net.broken = 'page-b';
    const page = await open();
    const after = kept();
    net.mode = 'down';
    return { page, after, offline: await open(), js: await ask('/_next/static/chunks/app/page-a.js') };
  },
  async a_la_demande() {
    await install();
    await ask('/_next/static/chunks/editeur.js');
    net.cacheControl = 'no-store';
    await ask('/_next/static/chunks/dev.js');
    net.mode = 'down';
    const editor = await ask('/_next/static/chunks/editeur.js');
    let dev = 'servi';
    try { await ask('/_next/static/chunks/dev.js'); } catch { dev = 'échec'; }
    return { editor, dev };
  },
  async api() {
    await install();
    const seen = [await ask('/backend/api/todos'), await ask('/backend/api/todos', 'cors', 'POST')];
    return { seen, kept: kept() };
  },
  async portail() {
    net.mode = 200;   // page 200 sans fichier de Nova
    await install();
    await open();
    return { kept: kept() };
  },
};
scenarios[scenario]().then((r) => { console.log(JSON.stringify(r)); process.exit(0); });
"""
REMOTE = "https://nova.example.ts.net:8430"
APP_A = ["/", "/_next/static/chunks/app/page-a.js", "/_next/static/chunks/commun.js", "/_next/static/css/a.css",
         "/icons/nova-mark.svg"]
APP_B = [p.replace("page-a", "page-b").replace("css/a", "css/b") for p in APP_A]


@pytest.fixture
def sw(tmp_path):
    harness = tmp_path / "harness.cjs"
    harness.write_text(_HARNESS, encoding="utf-8")

    def run(scenario: str, origin: str = REMOTE) -> dict:
        out = subprocess.run([NODE, str(harness), str(SW), origin, scenario], capture_output=True, text=True,
                             encoding="utf-8", timeout=30)
        assert out.returncode == 0 and out.stdout, out.stderr
        return json.loads(out.stdout)

    return run


def test_ouverte_sans_reseau_des_la_premiere_visite(sw):
    r = sw("ouverture")
    assert r["after"] == {"0": APP_A}
    assert r["page"]["status"] == 200 and "build a" in r["page"]["body"]
    assert r["css"]["body"] == "contenu /_next/static/css/a.css" and r["image"]["status"] == 200
    # Autre page que l'accueil : pas gardée, la page d'aide reste.
    assert r["share"]["status"] == 503 and "Nova injoignable" in r["share"]["body"]


def test_rien_de_garde_page_d_aide(sw):
    r = sw("sans_rien")
    assert r["page"]["status"] == 503 and "Ouvrir Tailscale" in r["page"]["body"] and r["kept"] == {}


def test_interface_arretee_derriere_tailscale(sw):
    assert "build a" in sw("relais")["page"]["body"]


def test_connexion_sans_reponse_n_attend_pas(sw):
    assert "build a" in sw("muet")["page"]["body"]


def test_en_ligne_toujours_la_page_fraiche_et_un_seul_cache(sw):
    r = sw("en_ligne")
    assert "build b" in r["page"]["body"] and "build b" in r["offline"]["body"]
    assert r["after"] == {"0": APP_B}   # ancienne version effacée
    assert r["log"].count("/_next/static/chunks/commun.js") == 1   # fichier commun pas retéléchargé


def test_version_a_moitie_telechargee_jamais_servie(sw):
    r = sw("mise_a_jour_ratee")
    assert "build b" in r["page"]["body"]   # en ligne : la page de Nova, telle quelle
    assert r["after"] == {"0": APP_A} and "build a" in r["offline"]["body"]
    assert r["js"]["status"] == 200


def test_fichier_charge_a_la_demande_garde_sauf_en_developpement(sw):
    r = sw("a_la_demande")
    assert r["editor"]["status"] == 200 and r["dev"] == "échec"


def test_jamais_une_reponse_du_backend(sw):
    r = sw("api")
    assert r["seen"] == [None, None]
    assert not any("backend" in p for paths in r["kept"].values() for p in paths)


def test_page_qui_n_est_pas_nova_pas_gardee(sw):
    assert sw("portail")["kept"] == {}


@pytest.mark.parametrize("origin", ["http://127.0.0.1:8430", "http://localhost:8430"])
def test_machine_maison_garde_la_page_d_aide(sw, origin):
    r = sw("sans_rien", origin)
    assert "L’interface de Nova ne tourne pas sur cette machine" in r["page"]["body"]
    assert sw("api", origin)["kept"] == {}


def test_date_des_donnees_gardees(tmp_path):
    """Appli rouverte sans réseau le lendemain : « 18 h 04 » seul passerait pour aujourd'hui."""
    shutil.copy(STUDIO / "work" / "when.ts", tmp_path / "when.ts")
    (tmp_path / "essai.mts").write_text("""
import { whenRead } from './when.ts';
const at = (...a: [number, number, number, number, number]) => new Date(...a).getTime();
const now = at(2026, 9, 26, 9, 0);   // lendemain d'un changement d'heure (jour de 25 h)
console.log(JSON.stringify([at(2026, 9, 26, 8, 5), at(2026, 9, 25, 0, 30), at(2026, 9, 24, 23, 59)]
  .map((t) => whenRead(t, now))));
""", encoding="utf-8")
    p = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60,
                       env={**os.environ, "TZ": "Europe/Paris"})
    if p.returncode and "strip-types" in p.stderr:
        pytest.skip("Node trop ancien pour --experimental-strip-types")
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout) == ["8\u00a0h\u00a005", "hier à 0\u00a0h\u00a030", "24 oct. à 23\u00a0h\u00a059"]


def test_lien_tailscale_identique_dans_le_bandeau_et_la_page():
    link = r"'(intent://[^']+)'"
    assert re.search(link, SW.read_text(encoding="utf-8")).group(1) == \
        re.search(link, (STUDIO / "offline.ts").read_text(encoding="utf-8")).group(1)
