"""Message envoyé pendant que Nova travaille : lu entre deux commandes par le modèle local, à la fin de la tâche par une
IA de code, rendu si le tour s'arrête avant. La conversation se relit dans l'ordre."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from backend import agent as agent_mod
from backend.agent import _ADDED, Agent, _message_tokens, fit_tool_context
from backend.config import settings
from backend.llm import ChatChunk
from backend.memory import MemoryStore
from backend.router import Mode, Router, StreamEvent
from mcp_servers import claude_delegate


async def _noop(*_a, **_k):
    return None


@pytest.fixture
def banc(tmp_path, monkeypatch):
    """Un vrai Agent, un faux modèle : `banc.repond(n, messages)` donne (texte, commandes) de l'étape n."""
    s = settings.model_copy(deep=True)
    s.agent.rag_auto_inject = False
    diffuse: list[dict] = []

    async def broadcast(ev):
        diffuse.append(ev)

    memory = MemoryStore(tmp_path / "m.sqlite3", tmp_path, "http://127.0.0.1:1", "x")
    agent = Agent(s, Router(s, _noop), memory, SimpleNamespace(broadcast=broadcast, ask=_noop))
    moteur = SimpleNamespace(label="PC", model="m", key="desktop", num_ctx=16384)
    b = SimpleNamespace(agent=agent, memory=memory, diffuse=diffuse, vus=[], evenements=[], pendant=None)

    async def route(_mode):
        return SimpleNamespace(engines=[moteur], local_offline=False, desktop_offline=False)

    async def stream(_route, messages, _tools, **_k):
        b.vus.append([dict(m) for m in messages])
        texte, commandes = b.repond(len(b.vus), messages)
        appels = [{"function": {"name": "run_shell", "arguments": {"command": c}}} for c in commandes]
        if b.pendant and not commandes:
            await b.pendant(len(b.vus))
        yield StreamEvent("engine", engine=moteur)
        yield StreamEvent("chunk", engine=moteur, chunk=ChatChunk(content=texte, tool_calls=appels, done=True))

    async def execute(_name, args, *_a, **_k):
        if b.pendant:
            await b.pendant(len(b.vus))
        return json.dumps({"output": args["command"]})

    monkeypatch.setattr(agent.router, "route", route)
    monkeypatch.setattr(agent.router, "stream", stream)
    monkeypatch.setattr(agent, "_execute_tool", execute)
    monkeypatch.setattr(agent_mod, "prefilter", _noop)

    async def send(ev):
        b.evenements.append(ev)

    b.cid = memory.create_conversation("Essai")
    b.lance = lambda texte="Range le dossier", mode=Mode.PC_FIXE: agent.handle(texte, b.cid, mode, send)
    b.garde = lambda: [(m["role"], m["content"]) for m in memory.messages(b.cid)]
    return b


def test_lu_entre_deux_commandes(banc):
    banc.repond = lambda n, _m: [("Je regarde.", ["ls"]), ("", ["mv a b"]), ("C'est rangé, sauf les photos.", [])][n - 1]

    async def pendant(n):
        if n == 1:
            assert await banc.agent.add_to_turn(banc.cid, "add-00000001", "Laisse les photos")
            # Renvoyé (réponse perdue) : gardé une fois.
            assert await banc.agent.add_to_turn(banc.cid, "add-00000001", "Laisse les photos")
    banc.pendant = pendant
    asyncio.run(banc.lance())

    # Le modèle le voit à l'étape suivante, après le résultat de sa commande, sans repartir de zéro.
    roles = [(m["role"], m["content"]) for m in banc.vus[1]][-3:]
    assert roles[0][0] == "tool" and roles[1] == ("system", _ADDED) and roles[2] == ("user", "Laisse les photos")
    assert len(banc.vus) == 3
    # Relue, la conversation est dans l'ordre, et rien n'y est deux fois.
    assert banc.garde() == [("user", "Range le dossier"), ("assistant", "Je regarde."), ("user", "Laisse les photos"),
                            ("assistant", "C'est rangé, sauf les photos.")]
    lus = [e for e in banc.evenements if e["type"] == "user_added"]
    assert len(lus) == 1 and lus[0]["items"] == [{"id": "add-00000001", "text": "Laisse les photos"}]
    attente = [e["queued"] for e in banc.diffuse if "queued" in e]
    assert attente[0] == [{"id": "add-00000001", "text": "Laisse les photos"}] and attente[-1] == []


def test_arrive_pendant_la_derniere_reponse(banc):
    """Nova écrivait déjà sa réponse : elle la finit, puis continue avec le message."""
    banc.repond = lambda n, _m: ("Fini." if n == 1 else "Et voilà le reste.", [])

    async def pendant(n):
        if n == 1:
            assert await banc.agent.add_to_turn(banc.cid, "add-00000001", "Et le reste ?")
    banc.pendant = pendant
    asyncio.run(banc.lance())
    assert banc.garde() == [("user", "Range le dossier"), ("assistant", "Fini."), ("user", "Et le reste ?"),
                            ("assistant", "Et voilà le reste.")]
    assert [m["role"] for m in banc.vus[1]][-2:] == ["assistant", "user"]
    assert sum(e["type"] == "done" for e in banc.evenements) == 1


def test_ia_de_code_a_la_fin_de_sa_tache(banc, monkeypatch):
    """Claude ne lit rien en route : le message part tout seul après, à lui, même en Auto."""
    taches = []

    async def run_claude(_project, task, **_k):
        taches.append(task)
        if len(taches) == 1:
            assert await banc.agent.add_to_turn(banc.cid, "add-00000001", "Lance aussi les tests")
            assert await banc.agent.add_to_turn(banc.cid, "add-00000002", "Et dis-moi le résultat")
        return {"ok": True, "result": f"Tâche {len(taches)} faite."}

    monkeypatch.setattr(claude_delegate, "run_claude", run_claude)
    asyncio.run(banc.lance("@claude corrige le bug", Mode.AUTO))
    assert taches[1:] == ["Lance aussi les tests\n\nEt dis-moi le résultat"]
    assert [r for r, _ in banc.garde()] == ["user", "assistant", "user", "assistant"]
    types = [e["type"] for e in banc.evenements]
    assert types.index("done") < types.index("user_added") < len(types) - 1 - types[::-1].index("done")


def test_limite_atteinte_le_message_n_est_pas_brule(banc, monkeypatch):
    taches = []

    async def run_claude(_project, task, **_k):
        taches.append(task)
        await banc.agent.add_to_turn(banc.cid, "add-00000001", "Continue")
        return {"ok": False, "limit": {"provider": "claude", "message": "limite", "resets_at": None}}

    monkeypatch.setattr(claude_delegate, "run_claude", run_claude)
    asyncio.run(banc.lance("corrige le bug", Mode.CLAUDE))
    assert len(taches) == 1 and banc.cid not in banc.agent._added


def test_repris_avant_d_etre_lu(banc):
    banc.repond = lambda n, _m: ("", ["ls"]) if n == 1 else ("Fini.", [])

    async def pendant(n):
        if n == 1:
            await banc.agent.add_to_turn(banc.cid, "add-00000001", "Non rien")
            assert await banc.agent.remove_added(banc.cid, "add-00000001") == "Non rien"
            assert not await banc.agent.remove_added(banc.cid, "add-00000001")
    banc.pendant = pendant
    asyncio.run(banc.lance())
    assert banc.garde() == [("user", "Range le dossier"), ("assistant", "Fini.")]


def test_tour_fini_ou_arrete_n_en_prend_plus(banc):
    banc.repond = lambda n, _m: ("", ["ls"]) if n == 1 else ("Fini.", [])
    asyncio.run(banc.lance())
    assert not asyncio.run(banc.agent.add_to_turn(banc.cid, "add-00000001", "Trop tard"))

    async def arrete():
        banc.vus.clear()
        pret = asyncio.Event()

        async def pendant(_n):
            await banc.agent.add_to_turn(banc.cid, "add-00000002", "Attends")
            pret.set()
            await asyncio.sleep(30)
        banc.pendant = pendant
        task = asyncio.create_task(banc.lance("Encore"))
        await pret.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    asyncio.run(arrete())
    # Ni dans le fil, ni donné au tour suivant : il attend qu'un écran le remette dans son champ, une seule fois.
    assert "Attends" not in [c for _, c in banc.garde()] and banc.cid not in banc.agent._added
    assert banc.memory.get_meta(banc.cid)["unread"] == [{"id": "add-00000002", "text": "Attends"}]
    assert asyncio.run(banc.agent.remove_added(banc.cid, "add-00000002")) == "Attends"
    assert asyncio.run(banc.agent.remove_added(banc.cid, "add-00000002")) is None


def test_longue_suite_de_commandes_garde_le_message_ajoute():
    messages = [{"role": "system", "content": "consigne"}, {"role": "user", "content": "la question"}]
    for i in range(30):
        messages += [{"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "x", "arguments": {}}}]},
                     {"role": "tool", "tool_name": "x", "content": f"résultat {i} " + "x" * 4000}]
        if i == 3:
            messages += [{"role": "system", "content": _ADDED}, {"role": "user", "content": "message ajouté"}]
    fit_tool_context(messages, 4000, 1)
    assert sum(map(_message_tokens, messages)) <= 4000
    textes = [m["content"] for m in messages]
    assert "la question" in textes and "message ajouté" in textes and "consigne" in textes
    # Jamais un résultat sans son appel.
    for i, m in enumerate(messages):
        if m["role"] == "tool":
            assert messages[i - 1].get("tool_calls") or messages[i - 1]["role"] == "tool"


def test_adresses(banc, monkeypatch):
    from fastapi.testclient import TestClient

    from backend import main

    client = TestClient(main.app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    envoi = {"id": "add-00000001", "text": "Bonjour"}
    assert client.post("/api/chat/inconnue/add", json=envoi).status_code == 409
    monkeypatch.setitem(main.agent._added, "cid-essai", [])
    assert client.post("/api/chat/cid-essai/add", json=envoi).json() == {"ok": True}
    assert main.agent._added["cid-essai"] == [envoi]
    assert client.post("/api/chat/cid-essai/add", json={"id": "add-00000002", "text": "  "}).status_code == 400
    assert client.post("/api/chat/cid-essai/add", json={"id": "../x", "text": "a"}).status_code == 422
    assert client.delete("/api/chat/cid-essai/add/add-00000001").json() == {"ok": True, "text": "Bonjour"}
    assert client.delete("/api/chat/cid-essai/add/add-00000001").json() == {"ok": False, "text": ""}


def test_delegation_refusee_n_est_pas_relancee(banc, monkeypatch):
    """Claude refusé : le message ajouté pendant la question repasse par le choix normal, il ne lance pas Claude."""
    lances = []

    async def run_claude(*_a, **_k):
        lances.append(1)
        return {"ok": True, "result": "fait"}

    async def ask(*_a, **_k):
        await banc.agent.add_to_turn(banc.cid, "add-00000001", "Non, explique-moi juste")
        return SimpleNamespace(approved=False)

    monkeypatch.setattr(claude_delegate, "run_claude", run_claude)
    monkeypatch.setattr(banc.agent.broker, "ask", ask)
    demandes = iter([("claude", False)])
    monkeypatch.setattr(agent_mod, "classify_cloud_intent", lambda *_a: next(demandes, (None, False)))
    banc.repond = lambda _n, _m: ("Voici comment faire.", [])
    asyncio.run(banc.lance("Implémente la page", Mode.AUTO))
    assert not lances
    assert banc.garde()[-2:] == [("user", "Non, explique-moi juste"), ("assistant", "Voici comment faire.")]


@pytest.mark.parametrize("ajout, attendu", [("Continue", "claude"), ("retrouve mon relevé bancaire", "local"),
                                            ("@codex relis la PR", "codex")])
def test_reponse_a_claude_puis_message_ajoute(banc, monkeypatch, ajout, attendu):
    """La réponse à une question de Claude lui revient ; un message ajouté ensuite garde les règles d'Auto."""
    banc.agent.s.router.privacy_keep_local = True
    recus = []

    async def run_claude(_project, task, **_k):
        recus.append(("claude", task))
        if len(recus) == 1:
            await banc.agent.add_to_turn(banc.cid, "add-00000001", ajout)
        return {"ok": True, "result": "Poussé."}

    async def codex(_provider, texte, *_a, finish, **_k):
        recus.append(("codex", texte))
        await finish("Relue.", "Codex")

    monkeypatch.setattr(claude_delegate, "run_claude", run_claude)
    monkeypatch.setattr(banc.agent, "_run_cli_ai", codex)
    monkeypatch.setattr(banc.agent, "_ai_enabled", lambda _p: True)
    monkeypatch.setattr(agent_mod, "is_private", lambda t: "bancaire" in t)
    banc.repond = lambda _n, _m: ("Trouvé ici.", [])
    banc.memory.set_meta(banc.cid, awaiting_ai="claude")
    asyncio.run(banc.lance("oui", Mode.AUTO))
    assert recus[0] == ("claude", "oui")
    assert [qui for qui, _ in recus[1:]] == ([] if attendu == "local" else [attendu])


def test_ia_nommee_en_route_part_a_elle(banc, monkeypatch):
    """« @codex … » ajouté pendant que le modèle local travaille : il n'est pas donné au modèle local."""
    recus = []

    async def codex(_provider, texte, *_a, finish, **_k):
        recus.append(texte)
        await finish("Relu.", "Codex")

    monkeypatch.setattr(banc.agent, "_run_cli_ai", codex)
    monkeypatch.setattr(banc.agent, "_ai_enabled", lambda _p: True)
    banc.repond = lambda n, _m: ("", ["ls"]) if n == 1 else ("Rangé.", [])

    async def pendant(n):
        if n == 1:
            await banc.agent.add_to_turn(banc.cid, "add-00000001", "@codex relis le dernier commit")
    banc.pendant = pendant
    asyncio.run(banc.lance("Range le dossier", Mode.AUTO))
    assert len(banc.vus) == 2 and recus == ["@codex relis le dernier commit"]
    assert [c for r, c in banc.garde() if r == "assistant"] == ["Rangé.", "Relu."]


def test_un_texte_prive_ne_part_pas_avec_un_message_pour_codex(banc, monkeypatch):
    """Deux messages ajoutés, deux destinations : chacun est jugé seul."""
    banc.agent.s.router.privacy_keep_local = True
    recus = []

    async def codex(_provider, texte, *_a, finish, **_k):
        recus.append(texte)
        await finish("Relu.", "Codex")

    monkeypatch.setattr(banc.agent, "_run_cli_ai", codex)
    monkeypatch.setattr(banc.agent, "_ai_enabled", lambda _p: True)
    banc.repond = lambda n, _m: ("", ["ls"]) if n == 1 else (f"Local {n}.", [])

    async def pendant(n):
        if n == 1:
            await banc.agent.add_to_turn(banc.cid, "add-00000001", "mon mot de passe du wifi est X, note-le")
            await banc.agent.add_to_turn(banc.cid, "add-00000002", "@codex relis le dernier commit")
    banc.pendant = pendant
    asyncio.run(banc.lance("Range le dossier", Mode.AUTO))
    assert recus == ["@codex relis le dernier commit"]
    assert [c for r, c in banc.garde() if r == "assistant"] == ["Local 2.", "Local 3.", "Relu."]


@pytest.mark.parametrize("prive_d_abord", [True, False])
def test_la_suite_revient_a_claude_malgre_un_texte_prive(banc, monkeypatch, prive_d_abord):
    banc.agent.s.router.privacy_keep_local = True
    taches = []
    ajouts = ["rappelle-moi mon mot de passe", "corrige aussi le test"]

    async def run_claude(_project, task, **_k):
        taches.append(task)
        if len(taches) == 1:
            for i, texte in enumerate(ajouts if prive_d_abord else ajouts[::-1]):
                await banc.agent.add_to_turn(banc.cid, f"add-0000000{i}", texte)
        return {"ok": True, "result": "Fait."}

    monkeypatch.setattr(claude_delegate, "run_claude", run_claude)
    banc.repond = lambda _n, _m: ("Gardé ici.", [])
    asyncio.run(banc.lance("@claude corrige le bug", Mode.AUTO))
    assert taches[1:] == ["corrige aussi le test"] and len(banc.vus) == 1


def test_deux_tours_dans_la_meme_conversation(banc, monkeypatch):
    """Une appli externe relance sa demande pendant la première : chaque tour garde sa liste, aucun ne boucle."""
    taches = []

    async def essai():
        premier, second = asyncio.Event(), asyncio.Event()

        async def run_claude(_project, task, **_k):
            taches.append(task)
            if len(taches) > 5:
                raise RuntimeError("boucle")
            if task == "un":
                await banc.agent.add_to_turn(banc.cid, "add-00000001", "Ajouté au premier")
                premier.set()
                await second.wait()
            elif task == "deux":
                second.set()
            return {"ok": True, "result": "fait"}

        monkeypatch.setattr(claude_delegate, "run_claude", run_claude)
        a = asyncio.create_task(banc.lance("un", Mode.CLAUDE))
        await premier.wait()
        await asyncio.wait_for(asyncio.gather(a, banc.lance("deux", Mode.CLAUDE)), 5)
    asyncio.run(essai())
    assert sorted(taches) == ["Ajouté au premier", "deux", "un"]


def test_arrete_juste_apres_la_lecture(banc, monkeypatch):
    """Arrêt pendant que « lu » se diffuse : le message est déjà dans la conversation."""
    async def run_claude(*_a, **_k):
        await banc.agent.add_to_turn(banc.cid, "add-00000001", "Et la suite")
        return {"ok": True, "result": "Fait."}

    async def send(ev):
        if ev["type"] == "user_added":
            raise asyncio.CancelledError

    monkeypatch.setattr(claude_delegate, "run_claude", run_claude)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(banc.agent.handle("Commence", banc.cid, Mode.CLAUDE, send))
    assert ("user", "Et la suite") in banc.garde()
    assert not banc.memory.get_meta(banc.cid).get("unread")


def test_message_lu_apres_une_longue_suite_tient_dans_le_contexte(banc, monkeypatch):
    """Lu une fois la réponse finie : la consigne et la question restent, les vieux résultats s'effacent."""
    async def execute(*_a, **_k):
        return "x" * 9000

    monkeypatch.setattr(banc.agent, "_execute_tool", execute)
    banc.repond = lambda n, _m: ("", [f"cat {n}"]) if n < 6 else ("Bilan.", [])

    async def pendant(n):
        if n == 6:
            await banc.agent.add_to_turn(banc.cid, "add-00000001", "Regarde ce journal " + "y" * 13000)
    banc.pendant = pendant
    asyncio.run(banc.lance())
    dernier = banc.vus[6]
    outils = len(json.dumps(banc.agent.tools(), ensure_ascii=False)) // 3
    assert sum(map(_message_tokens, dernier)) <= max(16384 - outils - 2048, 16384 // 3)
    textes = [m["content"] for m in dernier]
    assert dernier[0]["role"] == "system" and "Range le dossier" in textes
    assert textes[-1].startswith("Regarde ce journal")


def test_client_ollama_une_seule_fin(banc, monkeypatch):
    """Un message ajouté depuis le Studio pendant une réponse à une appli externe : la fin se dit une fois, en dernier."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend import ollama_api

    taches = []

    async def run_claude(_project, task, **_k):
        taches.append(task)
        if len(taches) == 1:
            cid = next(iter(banc.agent._added))
            assert await banc.agent.add_to_turn(cid, "add-00000001", "Lance aussi les tests")
        return {"ok": True, "result": f"Tâche {len(taches)} faite."}

    monkeypatch.setattr(claude_delegate, "run_claude", run_claude)
    app = FastAPI()
    app.include_router(ollama_api.build_router(banc.agent))
    r = TestClient(app).post("/ollama/api/chat", json={
        "model": "nova-claude", "messages": [{"role": "user", "content": "corrige"}]})
    lignes = [json.loads(x) for x in r.text.splitlines()]
    assert len(taches) == 2
    assert [x["done"] for x in lignes].count(True) == 1 and lignes[-1]["done"]
    assert "Tâche 1 faite.\n\nTâche 2 faite." in "".join(x["message"]["content"] for x in lignes)
