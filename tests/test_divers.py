import asyncio
from pathlib import Path

import pytest

from backend import alerts, setup
from backend.hardware import recommend
from backend.memory import MemoryStore
from backend.ollama_api import _conversation_id, remember_conversation, resolve_conversation


@pytest.mark.parametrize("ram,gpus,model", [
    (8, [{"unified": True, "vram_gb": None}], "gemma3:4b"),
    (16, [{"unified": True, "vram_gb": None}], "gemma4:12b"),
    (36, [{"unified": True, "vram_gb": None}], "gemma4:26b"),
    (32, [{"unified": False, "vram_gb": 20}], "gemma4:26b"),
    (4, [], None),
])
def test_modele_conseille(ram, gpus, model):
    assert recommend(ram, gpus)["model"] == model


def test_assistant_refuse_les_valeurs_invalides():
    for bad in (dict(tickets_repo="pas un depot"),
                dict(desktop=setup.SetupDesktop(enabled=True, tailscale_ip="")),
                dict(desktop=setup.SetupDesktop(enabled=True, tailscale_ip="1.2.3.4", mac_address="zz"))):
        with pytest.raises(ValueError):
            setup.build_local(setup.SetupBody(**bad))
    out = setup.build_local(setup.SetupBody(tickets_repo="https://github.com/a/b/"))
    assert out["work"]["github_repo"] == "a/b"


@pytest.fixture
def store(tmp_path: Path) -> MemoryStore:
    (tmp_path / "mem").mkdir()
    return MemoryStore(tmp_path / "t.sqlite3", tmp_path / "mem", "http://127.0.0.1:1", "x")


def test_recherche_dans_les_conversations(store):
    a = store.ensure_conversation(None, "Préparer la sortie")
    store.add_message(a, "user", "Relire les notes de version avant vendredi")
    store.ensure_conversation(None, "Recette de crêpes")
    hits = store.list_conversations(query="notes de version")
    assert [h["id"] for h in hits] == [a] and "notes de version" in hits[0]["excerpt"]
    assert store.list_conversations(query="100%_") == []


def test_discussions_externes_separees(store):
    def turn(msgs, reply):
        cid = store.ensure_conversation(resolve_conversation(msgs, store), msgs[0]["content"], create_with_id=True)
        store.add_message(cid, "user", msgs[-1]["content"])
        store.add_message(cid, "assistant", reply)
        remember_conversation(cid, store)
        return cid
    a = turn([{"role": "user", "content": "Salut"}], "Réponse A")
    b = turn([{"role": "user", "content": "Salut"}], "Réponse B")
    assert a != b
    suite = [{"role": "user", "content": "Salut"}, {"role": "assistant", "content": "Réponse A"},
             {"role": "user", "content": "Et ensuite ?"}]
    assert resolve_conversation(suite, store) == a
    # Une conversation d'avant les couples (ancien identifiant) est retrouvée, si elle existe encore.
    ancien = [{"role": "user", "content": "Vieux"}, {"role": "assistant", "content": "inconnu"}]
    vieux = store.ensure_conversation(_conversation_id(ancien), "Vieux", create_with_id=True)
    store.add_message(vieux, "user", "Vieux")
    store.add_message(vieux, "assistant", "inconnu")
    assert resolve_conversation(ancien, store) == vieux == _conversation_id(ancien)


def test_alertes(store, monkeypatch):
    alerts.setup(store)
    sent = []

    async def fake(title, body, url, tag):
        sent.append(title)
    monkeypatch.setattr(alerts, "_notify", fake)

    async def go():
        await alerts.turn_finished("c1", "Ticket", 7, "done", 400)
        await alerts.turn_finished("c2", "Court", None, "done", 30)
        await alerts.turn_finished("c3", "Arrêté", 7, "cancelled", 900)
        await alerts.ticket_status(7, "bloqué", "claude-code-cli")
        await alerts.ticket_status(7, "bloqué", "studio")
    asyncio.run(go())
    assert sent == ["Claude a fini le ticket #7", "Ticket #7 bloqué"]
    with pytest.raises(ValueError):
        alerts.save_settings(morning_time="25h")


@pytest.mark.parametrize("sortie, attendu", [(b"on\n", True), (b"off\n", False), (b"unknown\n", None), (b"", None)])
def test_pc_allume_mais_absent_de_tailscale(monkeypatch, sortie, attendu):
    """Le relais dit si le PC répond sur le réseau de la maison : « éteint » n'est pas « absent de Tailscale »."""
    from backend import desktop

    seen = []

    class Proc:
        async def communicate(self):
            return sortie, b""

    async def fake_exec(*argv, **kwargs):
        seen.append(argv)
        return Proc()
    monkeypatch.setattr(desktop.asyncio, "create_subprocess_exec", fake_exec)
    assert asyncio.run(desktop.lan_presence_via_relay("moi@relais", "AA-BB-CC-DD-EE-FF")) is attendu
    assert "aa:bb:cc:dd:ee:ff" in seen[0][-1]
    with pytest.raises(ValueError):
        asyncio.run(desktop.lan_presence_via_relay("moi@relais", "x'; rm -rf ~ #"))


def test_ocr_sans_le_francais(monkeypatch, tmp_path):
    """Tesseract sans le pack français : repli sur l'anglais au lieu d'un texte vide."""
    import subprocess

    from mcp_servers import files_tools

    calls = []

    def fake_run(argv, **kwargs):
        calls.append(argv[-1])
        ok = argv[-1] == "eng"
        return subprocess.CompletedProcess(argv, 0 if ok else 1, "Bonjour" if ok else "", "" if ok else "Failed loading language 'fra'")
    monkeypatch.setattr(files_tools.subprocess, "run", fake_run)
    assert asyncio.run(files_tools._tesseract(tmp_path / "x.png")) == "Bonjour"
    assert calls == ["fra+eng", "eng"]


def test_abonnement_renvoye_garde_sa_date(data_dir):
    from backend import push

    sub = {"endpoint": "https://push.example/abc", "keys": {"p256dh": "k", "auth": "a"}}
    push.subscribe(sub, "Téléphone", "dev1")
    first = next(s for s in push._load() if s["endpoint"] == sub["endpoint"])["added_at"]
    push.subscribe(sub, "Téléphone", "dev1")
    again = [s for s in push._load() if s["endpoint"] == sub["endpoint"]]
    assert len(again) == 1 and again[0]["added_at"] == first
