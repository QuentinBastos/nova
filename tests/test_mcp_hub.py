"""Connecteurs MCP de l'IA locale (backend/mcp_hub.py), avec un vrai petit serveur MCP lancé en sous-processus :
démarrage en parallèle, état de chaque serveur, relance après une panne, allumer / couper, relecture de mcp.yaml."""

import asyncio
import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from backend import mcp_hub as hub_mod
from backend.mcp_hub import McpHub, _reason, _tool_name

SERVER = textwrap.dedent('''
    import os
    from mcp.server.mcpserver import MCPServer

    m = MCPServer("essai")

    @m.tool()
    def echo(text: str) -> str:
        """Renvoie le texte."""
        return f"écho : {text}"

    @m.tool()
    def pid() -> str:
        """Numéro du processus."""
        return str(os.getpid())

    @m.tool()
    def crash() -> str:
        """Arrête le serveur."""
        os._exit(1)

    if os.environ.get("SLOW"):
        import time
        time.sleep(float(os.environ["SLOW"]))
    m.run()
''')


@pytest.fixture
def config(tmp_path, monkeypatch):
    script = tmp_path / "srv.py"
    script.write_text(SERVER, encoding="utf-8")
    yaml_file = tmp_path / "mcp.yaml"

    def write(extra: str = "") -> None:
        yaml_file.write_text(textwrap.dedent(f"""
            servers:
              essai:
                command: {json.dumps(sys.executable)}
                args: [{json.dumps(str(script))}]
                targets: [local]
                expose: [echo, crash, pid, absent]
              mort:
                command: {json.dumps(str(tmp_path / 'absent-bin'))}
                targets: [local]
              manquant:
                command: x
                requires: {json.dumps(str(tmp_path / 'rien'))}
                targets: [local]
              ailleurs:
                command: x
                targets: [claude]
        """) + textwrap.indent(textwrap.dedent(extra), "  "), encoding="utf-8")

    write()
    monkeypatch.setattr(hub_mod, "CONFIG_FILE", yaml_file)
    from backend.memory import get_store

    get_store().kv_set(hub_mod.DISABLED_KEY, [])
    return write


def _run(coro):
    return asyncio.run(coro)


def test_etat_de_chaque_serveur(config):
    async def go():
        hub = McpHub()
        await hub.start()
        try:
            return {s["name"]: s for s in hub.listing()}, sorted(hub.specs)
        finally:
            await hub.stop()

    states, specs = _run(go())
    assert states["essai"]["state"] == "ready"
    assert states["essai"]["missing"] == ["absent"]           # nom de expose que le serveur n'a pas
    assert states["mort"]["state"] == "error" and "introuvable" in states["mort"]["detail"]
    assert states["manquant"]["state"] == "ignored" and "absent" in states["manquant"]["detail"]
    assert states["ailleurs"]["state"] == "elsewhere"
    assert specs == ["essai_crash", "essai_echo", "essai_pid"]


def test_serveur_relance_apres_une_panne(config):
    async def go():
        hub = McpHub()
        await hub.start()
        try:
            first = await hub.specs["essai_echo"].func(text="salut")
            crashed = await hub.specs["essai_crash"].func()
            after = await hub.specs["essai_echo"].func(text="encore")   # relancé tout seul
            return first, crashed, after, hub.status("essai")["state"]
        finally:
            await hub.stop()

    first, crashed, after, state = _run(go())
    assert first == "écho : salut"
    assert "error" in json.loads(crashed)
    assert after == "écho : encore" and state == "ready"


def test_couper_et_rallumer_pour_l_ia_locale(config):
    async def go():
        hub = McpHub()
        await hub.start()
        try:
            off = await hub.set_enabled("essai", False)
            tools_off = hub.openai_tools()
            hub2 = McpHub()                       # choix gardé : un redémarrage de Nova ne le rallume pas
            await hub2.start()
            kept = hub2.status("essai")["state"]
            await hub2.stop()
            on = await hub.set_enabled("essai", True)
            return off["state"], tools_off, kept, on["state"], len(hub.openai_tools())
        finally:
            await hub.stop()

    off, tools_off, kept, on, count = _run(go())
    assert off == "off" and tools_off == [] and kept == "off"
    assert on == "ready" and count == 3


def test_mcp_yaml_relu_sans_redemarrer(config, tmp_path):
    async def go():
        hub = McpHub()
        await hub.start()
        try:
            config(f"""
              second:
                command: {json.dumps(sys.executable)}
                args: [{json.dumps(str(tmp_path / 'srv.py'))}]
                targets: [local]
                expose: [echo]
            """)
            listing = await hub.reload()
            names = sorted(hub.specs)
            (tmp_path / "mcp.yaml").write_text("servers: [", encoding="utf-8")
            with pytest.raises(Exception):  # noqa: B017 - YAML illisible : l'erreur du lecteur, quelle qu'elle soit
                await hub.reload()
            return {s["name"]: s["state"] for s in listing}, names, sorted(hub.specs)
        finally:
            await hub.stop()

    states, names, after_bad = _run(go())
    assert states["second"] == "ready"
    assert "second_echo" in names
    assert after_bad == names                    # mcp.yaml cassé : ce qui marchait continue


def test_inconnu(config):
    async def go():
        hub = McpHub()
        await hub.start()
        try:
            with pytest.raises(KeyError):
                await hub.restart("personne")
            with pytest.raises(KeyError):
                await hub.set_enabled("personne", False)
        finally:
            await hub.stop()

    _run(go())


def test_noms_d_outils_valides_et_erreurs_lisibles():
    assert _tool_name("srv", "read.file") == "srv_read_file"
    long = _tool_name("serveur", "x" * 80)
    assert len(long) <= 64 and long == _tool_name("serveur", "x" * 80)
    group = ExceptionGroup("unhandled errors in a TaskGroup", [FileNotFoundError(2, "No such file", "/bin/x")])
    assert _reason(group) == "programme introuvable : /bin/x"


def test_api_connecteurs(config):
    from fastapi.testclient import TestClient

    from backend.main import app

    client = TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    r = client.get("/api/mcp")
    assert r.status_code == 200 and isinstance(r.json()["servers"], list)
    # Allumer ou relancer un serveur lance un programme : refusé sans appareil appairé.
    assert client.post("/api/mcp/essai/restart").status_code == 403
    assert client.post("/api/mcp/essai/enabled", json={"enabled": False}).status_code == 403
    assert client.post("/api/mcp/reload").status_code == 403


def test_api_connecteurs_appareil_appaire(config):
    from fastapi.testclient import TestClient

    from backend import devices
    from backend.main import app

    token, _ = devices.register("Studio de test", "browser")
    auth = {"X-Nova": "1", "Authorization": f"Bearer {token}"}
    client = TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    assert client.post("/api/mcp/personne/restart", headers=auth).status_code == 404
    assert client.post("/api/mcp/personne/enabled", json={"enabled": False}, headers=auth).status_code == 404
    r = client.get("/api/mcp", headers=auth)
    assert r.status_code == 200 and r.json()["file"].endswith("mcp.yaml")


def test_mcp_yaml_casse_message_clair(config, tmp_path):
    from fastapi.testclient import TestClient

    from backend import devices
    from backend.main import app

    (tmp_path / "mcp.yaml").write_text("servers: [", encoding="utf-8")
    token, _ = devices.register("Studio de test", "browser")
    auth = {"X-Nova": "1", "Authorization": f"Bearer {token}"}
    client = TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    r = client.post("/api/mcp/essai/restart", headers=auth)
    assert r.status_code == 400 and "mcp.yaml illisible" in r.json()["detail"]


def test_serveur_coupe_jamais_relance_par_un_appel_en_retard(config):
    """Le modèle a choisi l'outil, la validation attend, l'utilisateur coupe le serveur : rien ne repart."""
    async def go():
        hub = McpHub()
        await hub.start()
        try:
            stale = hub.specs["essai_echo"]
            await hub.set_enabled("essai", False)
            out = await stale.func(text="trop tard")
            return out, hub._workers.get("essai")
        finally:
            await hub.stop()

    out, worker = _run(go())
    assert "coupé" in json.loads(out)["error"] and worker is None


def test_serveur_mort_entre_deux_appels_appel_rejoue(config, monkeypatch):
    import os
    import signal

    monkeypatch.setattr(hub_mod, "_IDLE_CHECK_S", 0)

    async def go():
        hub = McpHub()
        await hub.start()
        try:
            first = await hub.specs["essai_pid"].func()
            os.kill(int(first), signal.SIGKILL if hasattr(signal, "SIGKILL") else signal.SIGTERM)
            await asyncio.sleep(0.3)
            after = await hub.specs["essai_echo"].func(text="toujours là")   # pas « Connection closed »
            return after, hub.status("essai")
        finally:
            await hub.stop()

    after, st = _run(go())
    assert after == "écho : toujours là" and st["state"] == "ready"


def test_demarrage_trop_lent_arrete_puis_relancable(config, monkeypatch):
    monkeypatch.setattr(hub_mod, "START_TIMEOUT_S", 1.0)
    config()

    async def go():
        hub = McpHub()
        hub_def = hub_mod.load_servers()["essai"]
        hub_def.env["SLOW"] = "3"
        await hub._start_one(hub_def)
        st = hub.status("essai") if "essai" in hub._defs else None
        worker = hub._workers["essai"]
        await asyncio.sleep(3.5)                     # le serveur aurait fini de démarrer : il a été arrêté
        late = worker.alive
        await hub.stop()
        return worker.error, late, st

    error, late, _ = _run(go())
    assert error.startswith("pas prêt") and late is False


def test_mcp_yaml_de_mauvaise_forme(config, tmp_path):
    (tmp_path / "mcp.yaml").write_text("servers: [a, b]\n", encoding="utf-8")

    async def go():
        hub = McpHub()
        await hub.start()                            # Nova démarre quand même
        return hub.config_error, hub.listing()

    error, listing = _run(go())
    assert "servers" in error and listing == []
    with pytest.raises(ValueError):
        hub_mod.load_servers()


def test_serveurs_propres_a_la_machine(config, tmp_path):
    """mcp.local.yaml (non versionné) ajoute ses serveurs, ou remplace celui du même nom ; absent, rien ne change."""
    local = hub_mod.local_file()
    assert local == tmp_path / "mcp.local.yaml" and not local.exists()
    before = set(hub_mod.load_servers())
    local.write_text(textwrap.dedent(f"""
        servers:
          perso:
            command: {json.dumps(sys.executable)}
            args: ["-c", "pass"]
            targets: [local]
          ailleurs:
            command: autre
            targets: [local]
    """), encoding="utf-8")
    ignored: dict = {}
    defs = hub_mod.load_servers(ignored)
    assert set(defs) == before | {"perso"}
    assert defs["ailleurs"].command == "autre" and defs["ailleurs"].targets == ["local"]
    local.write_text("servers: [perso]\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"mcp\.local\.yaml"):
        hub_mod.load_servers()


def test_fichier_local_jamais_versionne():
    root = Path(__file__).resolve().parent.parent
    out = subprocess.run(["git", "check-ignore", "-q", "mcp.local.yaml"], cwd=root)
    assert out.returncode == 0
