"""Relecture n°4, lot sécurité : écritures de Claude Code hors de son dossier ou dans un fichier protégé validées
en Auto (S1)."""

import asyncio
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.agent import Agent
from backend.config import settings

HOME = Path.home()
YES = SimpleNamespace(approved=True, always_session=True)


def _decider(mode: str = "auto", cwd: Path | str | None = None, answer=None):
    asked: list[tuple[str, str]] = []
    answer = answer or SimpleNamespace(approved=False)

    async def ask(name, args, reason, risk="", conversation_id=None, **_k):
        asked.append((reason, risk))
        return answer

    fake = SimpleNamespace(permission_mode=mode, confirm_critical_external=True, broker=SimpleNamespace(ask=ask),
                           _session_allowed={})

    def decide(tool, args, conversation_id="c"):
        allow, _ = asyncio.run(Agent.decide_external(fake, tool, args, conversation_id=conversation_id,
                                                     cwd=str(cwd) if cwd is not None else None))
        return allow, bool(asked and asked.pop())

    return decide


@pytest.fixture
def projet(tmp_path):
    root = tmp_path / "projet"
    (root / "src").mkdir(parents=True)
    (root / ".git" / "hooks").mkdir(parents=True)
    return root


@pytest.mark.parametrize("tool,key", [("Write", "file_path"), ("Edit", "file_path"), ("MultiEdit", "file_path"),
                                      ("NotebookEdit", "notebook_path")])
def test_ecriture_dans_le_projet_libre_en_auto(projet, tool, key):
    decide = _decider(cwd=projet)
    assert decide(tool, {key: str(projet / "src" / "main.py")}) == (True, False)
    # Chemin relatif : part du dossier de travail
    assert decide(tool, {key: "src/autre.py"}) == (True, False)


@pytest.mark.parametrize("tool", ["Write", "Edit", "MultiEdit"])
def test_ecriture_hors_du_projet_validee_en_auto(projet, tmp_path, tool):
    decide = _decider(cwd=projet)
    assert decide(tool, {"file_path": str(tmp_path / "ailleurs.txt")}) == (False, True)
    assert decide(tool, {"file_path": "../ailleurs.txt"}) == (False, True)
    assert decide(tool, {"file_path": str(projet)}) == (False, True)   # le dossier lui-même n'est pas un fichier


def test_lien_symbolique_vers_l_exterieur_suivi(projet, tmp_path):
    (tmp_path / "dehors").mkdir()
    os.symlink(tmp_path / "dehors", projet / "lien")
    decide = _decider(cwd=projet)
    assert decide("Write", {"file_path": str(projet / "lien" / "x.sh")}) == (False, True)


@pytest.mark.parametrize("rel", [".zshrc", ".bashrc", ".profile", ".zprofile", ".bash_profile",
                                 "Library/LaunchAgents/com.x.plist", ".config/fish/config.fish"])
def test_fichiers_du_dossier_personnel_proteges_meme_depuis_le_dossier_personnel(rel):
    # Le dossier de travail par défaut de Claude est ~ : ces fichiers y sont pourtant validés.
    decide = _decider(cwd=HOME)
    assert decide("Write", {"file_path": str(HOME / rel)}) == (False, True)
    assert decide("Edit", {"file_path": f"~/{rel}"}) == (False, True)


@pytest.mark.parametrize("rel", [".git/hooks/pre-commit", ".git/config", ".claude/settings.json",
                                 "sous/.claude/commands/x.md", "config.local.yaml"])
def test_fichiers_proteges_dans_le_projet(projet, rel):
    decide = _decider(cwd=projet)
    assert decide("Write", {"file_path": str(projet / rel)}) == (False, True)


def test_donnees_de_nova_protegees(projet):
    data = Path(settings.data_path)
    decide = _decider(cwd=data.parent)
    assert decide("Write", {"file_path": str(data / "app_token")}) == (False, True)


def test_toujours_ne_couvre_pas_un_fichier_protege(projet, tmp_path):
    decide = _decider(cwd=projet, answer=YES)
    assert decide("Write", {"file_path": str(tmp_path / "a.txt")}) == (True, True)
    # « Toujours » donné pour une écriture hors du projet : la suivante passe…
    assert decide("Write", {"file_path": str(tmp_path / "b.txt")}) == (True, False)
    # … mais jamais celle d'un hook de git.
    assert decide("Write", {"file_path": str(projet / ".git" / "hooks" / "pre-push")}) == (True, True)


def test_mode_sans_limite_inchange(projet, tmp_path):
    decide = _decider(mode="unrestricted", cwd=projet)
    assert decide("Write", {"file_path": str(tmp_path / "a.txt")}) == (True, False)


def test_regles_ask_de_claude_code_pour_les_ecritures_protegees():
    from mcp_servers.claude_delegate import _secret_read_rules

    rules = _secret_read_rules()
    for rule in ("Edit(~/.zshrc)", "Edit(~/.bashrc)", "Edit(~/Library/LaunchAgents/**)", "Edit(**/.git/hooks/**)",
                 "Edit(**/.claude/**)", "Edit(**/config.local.yaml)"):
        assert rule in rules
    assert any(r.startswith("Edit(//") and r.endswith("/**)") for r in rules)


# ---------------------------------------------------------------- S2 / S4 : qui tranche une demande sur /v1
import uuid  # noqa: E402

from fastapi import FastAPI  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

from backend import devices  # noqa: E402
from backend.router import Mode  # noqa: E402

LOCAL = ("127.0.0.1", 50000)


class _Broker:
    """Courtier factice : `studio` simule une réponse donnée dans le Studio (appareil appairé)."""

    def __init__(self):
        self.listeners: list = []
        self.futures: dict = {}
        self.studio: bool | None = None

    async def ask(self, cid: str, **extra) -> bool:
        fid = uuid.uuid4().hex
        fut = asyncio.get_running_loop().create_future()
        self.futures[fid] = fut
        for listener in list(self.listeners):
            await listener({"type": "confirm_request", "id": fid, "conversation_id": cid,
                            "reason": "Commande shell", "args": {"command": "x"}, **extra})
        if self.studio is not None:
            asyncio.get_running_loop().call_later(0.05, lambda: fut.done() or fut.set_result(self.studio))
        try:
            return await asyncio.wait_for(fut, 5)
        except TimeoutError:
            return False

    def resolve(self, fid: str, approved: bool) -> None:
        fut = self.futures.pop(fid, None)
        if fut and not fut.done():
            fut.set_result(approved)


class _Agent:
    def __init__(self, memory, broker):
        self.memory, self.broker, self.handled = memory, broker, []

    async def handle(self, text, cid, mode, send, history=None, spoken=False):
        self.handled.append((text, cid))
        extra = {"destructive": True} if "supprime" in text else {"risk": "external_critical"} if "envoie" in text \
            else {"risk": "write_local"}
        if any(w in text for w in ("supprime", "envoie", "écris")):
            ok = await self.broker.ask(cid, **extra)
            await send({"type": "token", "text": " Fait." if ok else " Annulé."})
        else:
            await send({"type": "token", "text": "Bien reçu."})


class _Router:
    mode = Mode.AUTO

    async def broadcast(self, _event):
        pass

    async def status_payload(self):
        return {}


@pytest.fixture
def api(tmp_path):
    from backend.memory import MemoryStore
    from backend.openai_api import _suspended, build_router

    broker = _Broker()
    (tmp_path / "mem").mkdir()
    agent = _Agent(MemoryStore(tmp_path / "m.sqlite3", tmp_path / "mem", "http://127.0.0.1:1", "x"), broker)
    agent.router = _Router()
    app = FastAPI()
    app.include_router(build_router(agent, broker, agent.router, object()))
    _suspended.clear()
    with TestClient(app) as client:
        yield client, agent, broker, _suspended
    _suspended.clear()


def _say(client, text, **headers):
    r = client.post("/v1/chat/completions", json={"model": "nova-auto", "messages": [{"role": "user", "content": text}]},
                    headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["choices"][0]["message"]["content"]


def _voice() -> dict[str, str]:
    return {"Authorization": f"Bearer {devices.ensure_voice_token()}", "x-nova-session": "livekit-salon"}


def test_voix_tranche_une_ecriture_simple(api):
    client, _agent, _broker, suspended = api
    assert "Tu confirmes" in _say(client, "écris x", **_voice())
    assert suspended
    assert "Fait" in _say(client, "oui", **_voice())


@pytest.mark.parametrize("text", ["supprime x", "envoie le mail"])
def test_voix_ne_tranche_ni_suppression_ni_action_critique(api, text):
    client, _agent, broker, suspended = api
    broker.studio = True   # validée dans le Studio
    reply = _say(client, text, **_voice())
    assert "À valider dans le Studio" in reply and "Tu confirmes" not in reply and "Fait" in reply
    assert not suspended


def test_voix_suppression_refusee_dans_le_studio(api):
    client, _agent, broker, suspended = api
    broker.studio = False
    reply = _say(client, "supprime x", **_voice())
    assert "Annulé" in reply and not suspended


def test_cle_api_ne_tranche_jamais_sa_demande(api):
    client, _agent, broker, suspended = api
    token, _ = devices.register("Clé de test", "api")
    broker.studio = True
    reply = _say(client, "écris x", Authorization=f"Bearer {token}")
    assert "À valider dans le Studio" in reply and "Tu confirmes" not in reply and "Fait" in reply
    assert not suspended


def test_client_sans_jeton_ne_tranche_pas(api):
    client, _agent, broker, suspended = api
    broker.studio = False
    reply = _say(client, "écris x")
    assert "À valider dans le Studio" in reply and "Annulé" in reply and not suspended


def test_jeton_vocal_limite_a_v1():
    from backend.main import app

    client = TestClient(app, client=LOCAL, base_url="http://127.0.0.1:8420")
    token = devices.ensure_voice_token()
    assert devices.ensure_voice_token() == token   # gardé d'un démarrage à l'autre
    r = client.get("/api/devices", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 403 and "agent vocal" in r.json()["detail"]
    assert client.get("/ollama/api/tags", headers={"Authorization": f"Bearer {token}"}).status_code == 403
    assert client.get("/v1/models", headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_destructif_signale_au_courtier():
    from backend.agent import ConfirmBroker

    events = []

    async def collect(event):
        events.append(event)

    async def run():
        broker = ConfirmBroker(collect, timeout_s=1)
        task = asyncio.create_task(broker.ask("run_shell", {"command": "rm -rf x"}, "Supprimer", destructive=True))
        await asyncio.sleep(0.01)
        broker.deny_all()
        await task

    asyncio.run(run())
    assert events[0]["destructive"] is True


def test_run_shell_destructif_reconnu():
    from mcp_servers.registry import REGISTRY

    spec = REGISTRY["run_shell"]
    assert spec.destructive({"command": "rm -rf ~/x"}, "rm -rf ~/x")
    assert not spec.destructive({"command": "ls"}, None)


# ---------------------------------------------------------------- S3 : origines exactes du Studio
@pytest.fixture
def origins(monkeypatch):
    from backend import main, oskit

    async def remote(_ui):
        return ["https://maison.tailnet-x.ts.net:8430/"]

    monkeypatch.setattr(oskit, "remote_urls", remote)
    monkeypatch.setattr(main, "_remote_origins", set())
    monkeypatch.setattr(main, "_remote_checked", 0.0)
    return main


@pytest.mark.parametrize("origin", ["http://127.0.0.1:8430", "http://localhost:8430", "http://[::1]:8430",
                                   "tauri://localhost", "http://tauri.localhost", "https://tauri.localhost", None, ""])
def test_origines_du_studio_acceptees(origins, origin):
    assert asyncio.run(origins._origin_ok(origin))


@pytest.mark.parametrize("origin", ["http://127.0.0.1:3000", "http://localhost:9999", "https://127.0.0.1:8430",
                                    "https://autre.tailnet-x.ts.net:8430", "https://maison.tailnet-x.ts.net",
                                    "http://maison.tailnet-x.ts.net:8430", "http://100.64.1.2:8430",
                                    "https://exemple.test", "null"])
def test_autres_origines_refusees(origins, origin):
    assert not asyncio.run(origins._origin_ok(origin))


def test_origine_tailscale_du_studio(origins):
    assert asyncio.run(origins._origin_ok("https://maison.tailnet-x.ts.net:8430"))
    assert asyncio.run(origins._origin_ok("https://MAISON.tailnet-x.ts.net:8430"))


def test_page_d_un_autre_port_ne_valide_rien(origins):
    from starlette.websockets import WebSocketDisconnect

    client = TestClient(origins.app, client=LOCAL, base_url="http://127.0.0.1:8420")
    token, _ = devices.register("Navigateur", "browser")
    r = client.post("/api/memory/note", json={"title": "x", "text": "y"},
                    headers={"origin": "http://127.0.0.1:3000", "Authorization": f"Bearer {token}"})
    assert r.status_code == 403
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/ws?token={token}", headers={"origin": "http://localhost:5173"}) as ws:
            ws.receive_json()
    with client.websocket_connect(f"/ws?token={token}", headers={"origin": "http://127.0.0.1:8430"}) as ws:
        ws.send_json({"type": "ping"})
        while ws.receive_json().get("type") != "pong":
            pass


# ---------------------------------------------------------------- S2 : agent vocal et installation
ROOT = Path(__file__).resolve().parent.parent


def test_agent_vocal_jeton_nom_et_conversation_par_appel():
    source = (ROOT / "voice_agent" / "agent.py").read_text(encoding="utf-8")
    assert "voice_token" in source and 'api_key="local"' not in source
    assert "agent_name=AGENT_NAME" in source
    # Une conversation par appel : un tour Privé ne verrouille pas les appels suivants dans la même salle.
    assert 'session_id = f"livekit-{ctx.room.name[:40]}-{ctx.job.id}"' in source
    assert 'setdefault("LIVEKIT_API_KEY", "devkey")' not in source


@pytest.mark.parametrize("script", ["install.sh", "install_mac.sh"])
def test_installation_sans_mode_dev(script):
    source = (ROOT / "scripts" / script).read_text(encoding="utf-8")
    code = "\n".join(line for line in source.splitlines() if not line.lstrip().startswith("#"))
    assert "--dev" not in code.replace("--dev /dev", "")   # bwrap --dev /dev n'est pas LiveKit
    assert "devkey" not in code
    assert 'LK_ARGS=(--config' in source and "livekit_keys" in source
