"""Relecture 2, lot interface : commande d'installation de Claude Code sur macOS avec le Node installé par
Nova (--prefix ~/.local), bandeau « Hors connexion » quand c'est le relais (Next, tailscale serve) qui répond
à la place du backend."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
STUDIO = ROOT / "livekit_app" / "components" / "studio"
NODE = shutil.which("node")


def _node_strips_types() -> bool:
    """Node 22.6 ou plus : exécute un .mts en retirant les types (pas de tsx dans le dépôt)."""
    if not NODE:
        return False
    out = subprocess.run([NODE, "--version"], capture_output=True, text=True, encoding="utf-8").stdout
    m = re.match(r"v(\d+)\.(\d+)", out.strip())
    return bool(m) and (int(m.group(1)), int(m.group(2))) >= (22, 6)


needs_node = pytest.mark.skipif(not _node_strips_types(), reason="Node 22.6 ou plus requis")


def _run_ts(tmp_path: Path, code: str) -> dict:
    f = tmp_path / "essai.mts"
    f.write_text(code, encoding="utf-8")
    r = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(f)],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def _between(src: str, start: str, end: str) -> str:
    i = src.index(start)
    return src[i:src.index(end, i)].replace("export ", "")


# ---------------------------------------------------------------- 1, 3 et 4. Claude Code et le Node de Nova
@pytest.mark.skipif(os.name == "nt", reason="liens symboliques et HOME propres à Unix")
def test_node_de_nova_detecte_par_le_lien_de_local_bin(tmp_path, monkeypatch):
    from backend import setup

    nova_bin = tmp_path / ".local" / "share" / "nova" / "node" / "bin"
    nova_bin.mkdir(parents=True)
    (nova_bin / "node").write_text("#!/bin/sh\n", encoding="utf-8")
    (nova_bin / "node").chmod(0o755)
    local_bin = tmp_path / ".local" / "bin"
    local_bin.mkdir()
    (local_bin / "node").symlink_to(nova_bin / "node")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(setup.oskit, "tool_path", lambda current=None: str(local_bin))
    assert setup._node_from_nova() is True

    # Node de Homebrew (ou tout autre) : la commande simple reste la bonne.
    brew = tmp_path / "homebrew" / "bin"
    brew.mkdir(parents=True)
    (brew / "node").write_text("#!/bin/sh\n", encoding="utf-8")
    (brew / "node").chmod(0o755)
    monkeypatch.setattr(setup.oskit, "tool_path", lambda current=None: str(brew))
    assert setup._node_from_nova() is False

    # Aucun Node : pas de --prefix imposé.
    monkeypatch.setattr(setup.oskit, "tool_path", lambda current=None: str(tmp_path / "vide"))
    assert setup._node_from_nova() is False


def test_etat_de_l_assistant_signale_le_node_de_nova(monkeypatch):
    from backend import setup

    monkeypatch.setattr(setup, "cloud_env", lambda: {})
    monkeypatch.setattr(setup, "_node_from_nova", lambda: True)
    tools = setup.state()["tools"]
    assert tools["node_from_nova"] is True


def test_les_deux_appelants_passent_le_node_de_nova():
    setup_tsx = (STUDIO / "Setup.tsx").read_text(encoding="utf-8")
    guide = (STUDIO / "AiGuideSection.tsx").read_text(encoding="utf-8")
    assert "claudeInstallCommand(hw?.os, initial.tools.node_from_nova)" in setup_tsx
    assert "claudeInstallCommand(hw.os, setup?.tools.node_from_nova)" in guide


@needs_node
def test_commande_d_installation_de_claude_selon_le_node(tmp_path):
    src = (STUDIO / "Setup.tsx").read_text(encoding="utf-8")
    fn = _between(src, "export function claudeInstallCommand", "\n}\n") + "\n}\n"
    out = _run_ts(tmp_path, fn + """
console.log(JSON.stringify({
  macNova: claudeInstallCommand('macos', true),
  macBrew: claudeInstallCommand('macos', false),
  macInconnu: claudeInstallCommand('macos'),
  linux: claudeInstallCommand('linux', false),
  windows: claudeInstallCommand('windows', true),
}));
""")
    assert out["macNova"].startswith("npm install -g --prefix ~/.local @anthropic-ai/claude-code")
    assert "~/.zprofile" in out["macNova"]
    for k in ("macBrew", "macInconnu", "windows"):
        assert out[k].startswith("npm install -g @anthropic-ai/claude-code"), k
    assert "--prefix ~/.local" in out["linux"]
    for v in out.values():
        assert "\u2014" not in v


# ---------------------------------------------------------------- 2. bandeau du tableau : Nova ou GitHub
@needs_node
def test_relais_en_5xx_sans_detail_rend_nova_injoignable(tmp_path):
    src = (STUDIO / "work" / "api.ts").read_text(encoding="utf-8")
    code = _between(src, "export class NovaOfflineError", "export async function call")
    # Phrase d'un refus sans détail (« Introuvable sur la machine maison (404) ») : http.ts, importé par api.ts.
    code = (STUDIO / "http.ts").read_text(encoding="utf-8") + code
    harness = """
const API = '';
const cas: Record<string, () => Promise<Response>> = {
  reseau: async () => { throw new TypeError('Failed to fetch'); },
  next500: async () => new Response('Internal Server Error', { status: 500 }),
  serve502: async () => new Response('', { status: 502 }),
  serve504: async () => new Response('Bad Gateway', { status: 504 }),
  github502: async () => new Response(JSON.stringify({ detail: 'GitHub : quota' }), { status: 502 }),
  introuvable404: async () => new Response('', { status: 404 }),
  refus400: async () => new Response(JSON.stringify({ detail: 'Titre manquant' }), { status: 400 }),
};
const res: Record<string, { offline: boolean; message: string }> = {};
for (const [nom, rep] of Object.entries(cas)) {
  (globalThis as any).fetch = rep;
  try {
    await request('/work/board');
    res[nom] = { offline: false, message: 'ok' };
  } catch (e) {
    res[nom] = { offline: e instanceof NovaOfflineError, message: (e as Error).message };
  }
}
console.log(JSON.stringify(res));
"""
    out = _run_ts(tmp_path, code + harness)
    for nom in ("reseau", "next500", "serve502", "serve504"):
        assert out[nom]["offline"], nom
    assert out["github502"] == {"offline": False, "message": "GitHub : quota"}
    assert out["introuvable404"] == {"offline": False, "message": "Introuvable sur la machine maison (404)"}
    assert out["refus400"] == {"offline": False, "message": "Titre manquant"}
