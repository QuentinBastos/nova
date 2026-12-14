"""Outils (shell, fichiers) et API Ollama / OpenAI : écrasements, bac à sable, discussions externes."""

import asyncio
import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import devices, oskit
from backend.memory import MemoryStore
from backend.ollama_api import remember_shown, resolve_conversation
from backend.router import Mode
from mcp_servers import files_tools
from mcp_servers.macos_tools import classify_shell
from mcp_servers.registry import REGISTRY, _is_destructive_shell


# ---------------------------------------------------------------- shell
@pytest.fixture
def macos(monkeypatch):
    monkeypatch.setattr(oskit, "IS_WIN", False)
    monkeypatch.setattr(oskit, "shell_sandbox", lambda: ("sandbox-exec", ""))


@pytest.fixture
def linux_sans_bac(monkeypatch):
    monkeypatch.setattr(oskit, "IS_WIN", False)
    monkeypatch.setattr(oskit, "IS_LINUX", True)
    monkeypatch.setattr(oskit, "shell_sandbox", lambda: (None, "absent"))


def _destructive(cmd: str) -> bool:
    why = classify_shell(cmd)
    return bool(why and _is_destructive_shell(why))


@pytest.mark.parametrize("cmd", [
    "ls *(e:'echo X':)", "ls *(e{'echo X'})", "ls $(pwd) *(e:'rm -rf x':)",
    "X=$'*\\x28e:echo X:\\x29'; ls ${~X}", "ls $~X", "rm -rf ~/x $(true)",
    "echo \\$'\\' *(e:'echo PWN':)", "echo $$'\\'' *(e:'echo PWN':)", "echo hi # $'\\'\nls *(e:'kill -9 1234':)",
])
def test_qualificatif_de_glob_zsh_destructif(macos, cmd):
    assert _destructive(cmd)


@pytest.mark.parametrize("cmd", ['echo "${(e)X}"', "LANG=C; ls", "HOME=/tmp/x git diff", "/tmp/x/ls"])
def test_expansions_et_chemins_valides(macos, cmd):
    assert classify_shell(cmd) is not None


@pytest.mark.parametrize("cmd", ["grep -E '(ab)' f", "find . \\( -name a -o -name b \\)", "LC_ALL=C sort f",
                                 "/bin/ls -la", "ls -la"])
def test_lecture_toujours_libre(macos, cmd):
    assert classify_shell(cmd) is None


@pytest.mark.parametrize("cmd", ["LESSOPEN='touch x %s' less f", "tree -o ~/.bashrc /etc", "PATH=/tmp/evil ls",
                                 "/tmp/evil/ls", "file -C -m x", "sort --out=x y", "less -o journal f",
                                 "sort -ro x f", "sort -uo x f"])
def test_linux_sans_bac_a_sable(linux_sans_bac, cmd):
    assert classify_shell(cmd) is not None


@pytest.mark.parametrize("cmd", ["ls -la", "cat f", "tree -L 2", "less f"])
def test_linux_sans_bac_lecture(linux_sans_bac, cmd):
    assert classify_shell(cmd) is None


@pytest.mark.parametrize("cmd", [
    "networksetup -setairportpower en0 off", "networksetup -setdnsservers Wi-Fi 1.1.1.1", "scutil --nc stop X",
    "scutil --set HostName x", "echo x | scutil", "sysctl -w kern.x=1", "sysctl kern.x=1", "hostname x",
    "date 010100002030", "ifconfig en0 down", "journalctl --vacuum-time=1s", "journalctl --rotate",
    "nvidia-smi --gpu-reset", "nvidia-smi -pl 100",
])
def test_reglages_du_systeme_valides(macos, cmd):
    assert classify_shell(cmd) is not None


@pytest.mark.parametrize("cmd", [
    "networksetup -listallnetworkservices", "networksetup -getairportpower en0", "scutil --dns", "scutil --nc list",
    "sysctl hw.memsize", "hostname", "date", "date +%H:%M", "ifconfig en0", "journalctl -u nova -n 50",
    "nvidia-smi", "nvidia-smi --query-gpu=name --format=csv", "nvidia-smi -q -i 0",
])
def test_reglages_en_lecture(macos, cmd):
    assert classify_shell(cmd) is None


# ---------------------------------------------------------------- fichiers
def _ctx() -> dict:
    return {"permission_mode": "auto"}


def test_deplacement_vers_un_dossier_ne_ecrase_pas_sans_question(tmp_path: Path):
    (tmp_path / "dl").mkdir()
    (tmp_path / "docs").mkdir()
    (tmp_path / "dl" / "facture.pdf").write_text("NOUVELLE", encoding="utf-8")
    (tmp_path / "docs" / "facture.pdf").write_text("ANCIENNE", encoding="utf-8")
    args = {"operations": [{"src": str(tmp_path / "dl" / "facture.pdf"), "dst": str(tmp_path / "docs")}]}
    assert REGISTRY["files_move_batch"].confirmation_reason(args, _ctx())


def test_deux_fichiers_du_lot_vers_la_meme_cible(tmp_path: Path):
    for d, content in (("a", "photo A"), ("b", "photo B")):
        (tmp_path / d).mkdir()
        (tmp_path / d / "IMG_1.jpg").write_text(content, encoding="utf-8")
    (tmp_path / "Photos").mkdir()
    ops = [{"src": str(tmp_path / d / "IMG_1.jpg"), "dst": str(tmp_path / "Photos")} for d in ("a", "b")]
    assert REGISTRY["files_move_batch"].confirmation_reason({"operations": ops}, _ctx())
    out = files_tools.files_move_batch([files_tools.MoveOp(**op) for op in ops])
    assert not out["ok"] and len(out["moved"]) == 1 and len(out["errors"]) == 1
    assert (tmp_path / "Photos" / "IMG_1.jpg").read_text(encoding="utf-8") == "photo A"
    assert (tmp_path / "b" / "IMG_1.jpg").read_text(encoding="utf-8") == "photo B"


def test_deplacement_sans_conflit_sans_question(tmp_path: Path):
    (tmp_path / "x.txt").write_text("x", encoding="utf-8")
    (tmp_path / "rangement").mkdir()
    args = {"operations": [{"src": str(tmp_path / "x.txt"), "dst": str(tmp_path / "rangement")}]}
    assert REGISTRY["files_move_batch"].confirmation_reason(args, _ctx()) is None


def test_pdf_sans_poppler_le_dit(tmp_path: Path, monkeypatch):
    pdf = tmp_path / "paie.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    monkeypatch.setattr(files_tools.shutil, "which", lambda _name: None)
    out = asyncio.run(files_tools.files_read_document(str(pdf)))
    assert "pdftotext" in out["error"]


def test_documents_binaires_refuses(tmp_path: Path):
    docx = tmp_path / "lettre.docx"
    docx.write_bytes(b"PK\x03\x04\x00\x00")
    assert "error" in asyncio.run(files_tools.files_read_document(str(docx)))
    blob = tmp_path / "data.bin"
    blob.write_bytes(b"abc\x00def")
    assert "error" in asyncio.run(files_tools.files_read_document(str(blob)))
    note = tmp_path / "note.txt"
    note.write_text("bonjour", encoding="utf-8")
    assert asyncio.run(files_tools.files_read_document(str(note)))["content"] == "bonjour"
    windows = tmp_path / "export.csv"
    windows.write_text("nom;prix\ncafé;2\n", encoding="utf-16")
    assert asyncio.run(files_tools.files_read_document(str(windows)))["content"] == "nom;prix\ncafé;2\n"


# ---------------------------------------------------------------- discussions externes
@pytest.fixture
def store(tmp_path: Path) -> MemoryStore:
    (tmp_path / "mem").mkdir()
    return MemoryStore(tmp_path / "t.sqlite3", tmp_path / "mem", "http://127.0.0.1:1", "x")


def _first(store, user, shown, caller=""):
    msgs = [{"role": "user", "content": user}]
    cid = resolve_conversation(msgs, store, caller)
    remember_shown(cid, store, msgs, shown, caller)
    return cid


def test_marque_d_outil_retrouvee(store):
    shown = "\n\n> ⚙ mémoire · en cours\n\nSalut ! Que veux-tu ?"
    a = _first(store, "Salut", shown)
    suite = [{"role": "user", "content": "Salut"}, {"role": "assistant", "content": shown},
             {"role": "user", "content": "suite A"}]
    assert resolve_conversation(suite, store) == a


def test_deux_cles_ne_partagent_pas_une_discussion(store):
    a = _first(store, "Salut", "Bonjour !", caller="cle-a")
    b = _first(store, "Salut", "Bonjour !", caller="cle-b")
    suite = [{"role": "user", "content": "Salut"}, {"role": "assistant", "content": "Bonjour !"},
             {"role": "user", "content": "et après"}]
    assert resolve_conversation(suite, store, "cle-a") == a
    assert resolve_conversation(suite, store, "cle-b") == b


def test_premier_echange_commun_departage_par_le_second(store):
    _first(store, "Salut", "Bonjour !")
    _first(store, "Salut", "Bonjour !")   # même appelant, même premier échange : couple ambigu
    t2 = [{"role": "user", "content": "Salut"}, {"role": "assistant", "content": "Bonjour !"},
          {"role": "user", "content": "Question A"}]
    a = resolve_conversation(t2, store)
    remember_shown(a, store, t2, "Réponse A")
    t2b = [*t2[:2], {"role": "user", "content": "Question B"}]
    b = resolve_conversation(t2b, store)
    remember_shown(b, store, t2b, "Réponse B")
    assert a != b
    t3 = [*t2, {"role": "assistant", "content": "Réponse A"}, {"role": "user", "content": "encore"}]
    assert resolve_conversation(t3, store) == a


# ---------------------------------------------------------------- API OpenAI
class _Broker:
    def __init__(self):
        self.listeners: list = []
        self.futures: dict = {}

    async def ask(self, cid: str) -> bool:
        fid = uuid.uuid4().hex
        self.futures[fid] = asyncio.get_running_loop().create_future()
        for listener in list(self.listeners):
            await listener({"type": "confirm_request", "id": fid, "conversation_id": cid,
                            "reason": "Commande shell", "args": {"command": "rm x"}})
        try:
            return await asyncio.wait_for(self.futures[fid], 5)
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
        if "supprime" in text:
            ok = await self.broker.ask(cid)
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
def api(store):
    from backend.openai_api import _suspended, build_router

    broker = _Broker()
    agent = _Agent(store, broker)
    agent.router = _Router()
    app = FastAPI()
    app.include_router(build_router(agent, broker, agent.router, object()))
    _suspended.clear()
    with TestClient(app) as client:
        yield client, agent
    _suspended.clear()


def _say(client, messages, **headers):
    r = client.post("/v1/chat/completions", json={"model": "nova-auto", "messages": messages}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["choices"][0]["message"]["content"]


def _voice() -> dict[str, str]:
    """En-tête de l'agent vocal (jeton ~/.nova/voice_token)."""
    return {"Authorization": f"Bearer {devices.ensure_voice_token()}"}


def test_oui_sans_en_tete_atteint_la_demande(api):
    client, agent = api
    first = [{"role": "user", "content": "supprime x"}]
    question = _say(client, first, **_voice())
    assert "Tu confirmes" in question
    done = _say(client, [*first, {"role": "assistant", "content": question}, {"role": "user", "content": "oui"}],
                **_voice())
    assert "Fait" in done and len(agent.handled) == 1


def test_une_autre_cle_ne_valide_pas_la_session_vocale(api):
    client, agent = api
    token, _ = devices.register("Clé de test", "api")
    question = _say(client, [{"role": "user", "content": "supprime x"}],
                    **{"x-nova-session": "livekit-salon", **_voice()})
    assert "Tu confirmes" in question
    other = _say(client, [{"role": "user", "content": "oui"}],
                 **{"x-nova-session": "livekit-salon", "Authorization": f"Bearer {token}"})
    assert "Fait" not in other
    assert agent.handled[-1][1] != "livekit-salon"
    # Un client natif sans jeton ne nomme plus la session vocale ni n'y répond.
    assert "Fait" not in _say(client, [{"role": "user", "content": "oui"}], **{"x-nova-session": "livekit-salon"})
    assert agent.handled[-1][1] != "livekit-salon"
    done = _say(client, [{"role": "user", "content": "oui"}], **{"x-nova-session": "livekit-salon", **_voice()})
    assert "Fait" in done


def test_phrase_ordinaire_ne_change_pas_le_mode(api):
    client, agent = api
    reply = _say(client, [{"role": "user", "content": "Je passe sur Claude demain, résume-moi le ticket"}])
    assert reply == "Bien reçu." and agent.router.mode == Mode.AUTO
    # Écrit (sans x-nova-spoken), l'ordre ne change pas le mode : seulement à la voix.
    assert _say(client, [{"role": "user", "content": "Passe en mode Mac."}]) == "Bien reçu."
    assert agent.router.mode == Mode.AUTO
    # À la voix d'un client sans jeton (autre programme de la machine) : pas davantage.
    assert _say(client, [{"role": "user", "content": "Passe en mode Mac."}], **{"x-nova-spoken": "1"}) == "Bien reçu."
    assert _say(client, [{"role": "user", "content": "Passe en mode Mac."}],
                **{"x-nova-spoken": "1", **_voice()}) == "Mode mac."
    assert agent.router.mode == Mode.MAC_ONLY and agent.memory.kv_get("mode") == Mode.MAC_ONLY.value


def test_post_texte_d_une_autre_page_refuse(api):
    client, agent = api
    body = '{"model": "nova-auto", "messages": [{"role": "user", "content": "salut"}]}'
    r = client.post("/v1/chat/completions", content=body,
                    headers={"content-type": "text/plain;charset=UTF-8", "origin": "http://127.0.0.1:3000"})
    assert r.status_code == 415 and not agent.handled


# ---------------------------------------------------------------- passe 2
@pytest.mark.parametrize("cmd", ["ls $(env rm -rf x)", "ls $(mv a b)", 'ls $(sh -c "rm x")', "ls `unlink f`"])
def test_substitution_jugee_sur_la_commande_interne(macos, cmd):
    why = classify_shell(cmd)
    # Relue avec la commande entière, comme le font l'agent et le registre.
    assert why and _is_destructive_shell(why, cmd)


@pytest.mark.parametrize("cmd", ["Stop-Process -Name x", "taskkill /F /IM x", "reg delete HKCU\\Software\\x",
                                 "Clear-Disk 1", "Remove-Partition -DiskNumber 1", "format D:", "Move-Item a b",
                                 "iex $x", "Invoke-Expression $x"])
def test_windows_suppressions_reconnues(monkeypatch, cmd):
    monkeypatch.setattr(oskit, "IS_WIN", True)
    assert "suppression" in classify_shell(cmd)


@pytest.mark.parametrize("cmd", ["Get-Process | Format-Table", "Get-Date -Format yyyy", "reg query HKCU"])
def test_windows_lecture_pas_classee_suppression(monkeypatch, cmd):
    monkeypatch.setattr(oskit, "IS_WIN", True)
    assert "suppression" not in classify_shell(cmd)


def test_move_batch_accepte_les_dict_de_parse_args(tmp_path):
    from mcp_servers.registry import parse_args

    (tmp_path / "dl").mkdir()
    (tmp_path / "tri").mkdir()
    (tmp_path / "dl" / "a.txt").write_text("x", encoding="utf-8")
    spec = REGISTRY["files_move_batch"]
    args = parse_args(spec, {"operations": [{"src": str(tmp_path / "dl" / "a.txt"), "dst": str(tmp_path / "tri")}]})
    out = files_tools.files_move_batch(**args)
    assert out["ok"] is True and (tmp_path / "tri" / "a.txt").exists()


def test_modele_auto_sans_pc_fixe():
    from backend.ollama_api import VIRTUAL_MODELS

    assert "PC fixe" not in VIRTUAL_MODELS["nova-auto"][1]
