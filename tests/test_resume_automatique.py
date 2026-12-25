"""Résumé automatique : après une réponse du modèle local, quand la conversation devient presque trop longue. Il garde
les derniers échanges mot pour mot, ne fait attendre personne et ne change rien s'il échoue."""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend import agent as agent_mod
from backend import compaction, main
from backend.agent import Agent
from backend.config import settings
from backend.llm import ChatChunk, EngineError
from backend.memory import MemoryStore
from backend.router import Mode, Router, StreamEvent
from mcp_servers import claude_delegate


async def _noop(*_a, **_k):
    return None


@pytest.fixture
def banc(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_mod, "AUTO_PAUSE_S", 0)
    s = settings.model_copy(deep=True)
    s.agent.rag_auto_inject = False
    s.agent.auto_compact = True
    diffuse: list[dict] = []

    async def broadcast(ev):
        diffuse.append(ev)

    memory = MemoryStore(tmp_path / "m.sqlite3", tmp_path, "http://127.0.0.1:1", "x")
    agent = Agent(s, Router(s, _noop), memory, SimpleNamespace(broadcast=broadcast, ask=_noop))
    moteur = SimpleNamespace(label="PC", model="m", key="desktop", num_ctx=16384)
    b = SimpleNamespace(agent=agent, memory=memory, diffuse=diffuse, resumes=[], bloque=None, rate=None, modes=[])

    async def route(mode):
        b.modes.append(mode)
        return SimpleNamespace(engines=[moteur], local_offline=False, desktop_offline=False)

    async def stream(_route, messages, tools, **_k):
        yield StreamEvent("engine", engine=moteur)
        if messages[0]["content"] == compaction.PROMPT:
            b.resumes.append(messages[1]["content"])
            if b.bloque is not None:
                await b.bloque.wait()
            if b.rate:
                raise EngineError("moteur éteint")
            yield StreamEvent("chunk", engine=moteur, chunk=ChatChunk(content="L'essentiel.", done=True))
        else:
            yield StreamEvent("chunk", engine=moteur, chunk=ChatChunk(content="Fait.", done=True))

    monkeypatch.setattr(agent.router, "route", route)
    monkeypatch.setattr(agent.router, "stream", stream)
    b.cid = memory.create_conversation("Essai")

    def echange(n, taille=400, cid=None):
        for i in range(n):
            memory.add_message(cid or b.cid, "user", f"question {i} " + "a" * taille)
            memory.add_message(cid or b.cid, "assistant", f"réponse {i} " + "b" * taille, "PC", "m")

    async def fini():
        while agent._auto is not None and not agent._auto.done():
            await asyncio.sleep(0.005)

    def tour(texte="Et ensuite ?", mode=Mode.AUTO, cid=None, **k):
        async def go():
            await agent.handle(texte, cid or b.cid, mode, _noop, **k)
            await fini()
        asyncio.run(go())
    b.echange, b.fini, b.tour = echange, fini, tour
    b.reperes = lambda cid=None: [m for m in memory.messages(cid or b.cid) if m["engine"] == compaction.SUMMARY]
    return b


def test_resume_quand_c_est_presque_plein(banc):
    banc.echange(13)
    avant = [m["content"] for m in banc.memory.messages(banc.cid)]
    banc.tour()
    assert len(banc.resumes) == 1 and len(banc.reperes()) == 1
    # Les deux derniers échanges ne sont pas résumés : le modèle les relit mot pour mot.
    assert "question 11 " in banc.resumes[0] and "question 12 " not in banc.resumes[0]
    resume, suite = banc.agent._past(banc.cid)
    assert "L'essentiel." in resume
    assert [m["content"].split(" a")[0] for m in suite if m["role"] == "user"] == ["question 12", "Et ensuite ?"]
    # Rien n'est effacé, et la suite part de là : pas de second résumé au message suivant.
    assert [m["content"] for m in banc.memory.messages(banc.cid)][:26] == avant
    assert [e for e in banc.diffuse if e["type"] == "compacted"] == [
        {"type": "compacted", "conversation_id": banc.cid, "ok": True, "auto": True}]
    assert not any(e.get("stage") == "compact" for e in banc.diffuse)
    banc.tour("Merci")
    assert len(banc.resumes) == 1


def test_le_suivant_complete_le_precedent(banc):
    banc.echange(13)
    banc.tour()
    banc.echange(11)
    banc.tour()
    assert len(banc.resumes) == 2
    assert "L'essentiel." in banc.resumes[1] and "question 12 " in banc.resumes[1]   # laissé tel quel la première fois
    assert "question 11 " + "a" * 400 not in banc.resumes[1].split("</conversation>")[0].split("question 12 ")[0]


@pytest.mark.parametrize("cas", ["court", "coupé", "voix", "client", "claude"])
def test_pas_de_resume(banc, monkeypatch, cas):
    async def run_claude(*_a, **_k):
        return {"ok": True, "result": "Fait."}

    monkeypatch.setattr(claude_delegate, "run_claude", run_claude)
    banc.echange(3 if cas == "court" else 13)
    if cas == "coupé":
        banc.agent.set_auto_compact(False)
        assert banc.memory.kv_get("auto_compact") is False
    banc.tour(mode=Mode.CLAUDE if cas == "claude" else Mode.AUTO, spoken=cas == "voix",
              history=[{"role": "user", "content": "x"}] if cas == "client" else None)
    assert not banc.resumes and not banc.reperes()


def test_gros_dernier_echange_garde(banc):
    """Un long document collé à l'instant : la question suivante porte dessus, il n'est jamais résumé aussitôt."""
    banc.echange(8)
    banc.tour("Voici le document " + "mot " * 6000)
    assert len(banc.resumes) == 1 and "Voici le document" not in banc.resumes[0]
    assert any("Voici le document" in m["content"] for m in banc.agent._past(banc.cid)[1])


def test_echec_ne_change_rien(banc):
    banc.echange(13)
    banc.rate = True
    banc.tour()
    assert len(banc.resumes) == 1 and not banc.reperes()
    assert not [e for e in banc.diffuse if e["type"] == "compacted"]
    banc.rate = None
    banc.tour("Encore")   # réessayé à la réponse suivante
    assert len(banc.reperes()) == 1


@pytest.mark.parametrize("ou", ["ici", "ailleurs"])
def test_un_message_passe_devant(banc, ou):
    """Le résumé en cours s'arrête dès qu'une réponse a besoin du modèle local, et reprend après."""
    banc.echange(13)
    autre = banc.memory.create_conversation("Autre")

    async def essai():
        banc.bloque = asyncio.Event()
        await banc.agent.handle("Et ensuite ?", banc.cid, Mode.AUTO, _noop)
        while not banc.resumes:
            await asyncio.sleep(0.005)
        premier = banc.agent._auto
        # Sa réponse arrive sans attendre le résumé, qui est pourtant bloqué.
        await asyncio.wait_for(banc.agent.handle("Une question", banc.cid if ou == "ici" else autre, Mode.AUTO, _noop), 5)
        assert premier.cancelled() or premier.cancelling()
        assert not banc.reperes()
        banc.bloque.set()
        await banc.fini()
    asyncio.run(essai())
    assert len(banc.resumes) == 2 and len(banc.reperes()) == 1 and not banc.reperes(autre)
    assert not banc.agent.turns


@pytest.mark.parametrize("cas", ["règle", "arrêt"])
def test_reprise_sans_le_modele_local(banc, monkeypatch, cas):
    """Interrompu par un message qui ne finit pas par une réponse du modèle local : fait quand même après lui."""
    banc.echange(13)

    async def essai():
        banc.bloque = asyncio.Event()
        await banc.agent.handle("Et ensuite ?", banc.cid, Mode.AUTO, _noop)
        while not banc.resumes:
            await asyncio.sleep(0.005)
        vrai = banc.agent._handle

        async def sans_modele(*_a, **_k):
            if cas == "arrêt":
                raise asyncio.CancelledError
            return banc.cid
        monkeypatch.setattr(banc.agent, "_handle", sans_modele)
        try:
            await banc.agent.handle("quelle heure est-il ?", banc.cid, Mode.AUTO, _noop)
        except asyncio.CancelledError:
            assert cas == "arrêt"
        monkeypatch.setattr(banc.agent, "_handle", vrai)
        assert not banc.reperes()
        banc.bloque.set()
        await banc.fini()
    asyncio.run(essai())
    assert len(banc.reperes()) == 1


def test_compact_demande_jamais_recouvert(banc):
    """« /compact garde les dates » : un tour qui finit ailleurs pendant ce temps ne relance pas l'automatique."""
    banc.echange(13)

    async def essai():
        banc.agent._due[banc.cid] = Mode.AUTO
        banc.bloque = asyncio.Event()
        demande = asyncio.create_task(banc.agent.compact(banc.cid, Mode.AUTO, "les dates"))
        while not banc.resumes:
            await asyncio.sleep(0.005)
        banc.agent._start_auto()   # fin d'un tour d'une autre conversation
        await asyncio.sleep(0.02)
        assert len(banc.resumes) == 1
        banc.bloque.set()
        assert (await demande)["ok"]
        await banc.fini()
    asyncio.run(essai())
    assert "les dates" in banc.resumes[0] and len(banc.reperes()) == 1
    assert banc.agent._past(banc.cid)[1] == [] and not banc.agent._local_turns


def test_appel_vocal_tranquille(banc, monkeypatch):
    """Pendant un appel, un résumé en attente ne prend pas la carte graphique entre deux phrases, que la réponse vienne
    du modèle local ou d'une règle, et même si un tour écrit finit ailleurs."""
    monkeypatch.setattr(agent_mod, "VOICE_PAUSE_S", 0.3)
    banc.echange(13)
    appel = banc.memory.create_conversation("Appel")
    vrai = banc.agent._handle

    async def regle(*_a, **_k):
        return appel

    async def essai():
        banc.agent._due[banc.cid] = Mode.AUTO
        for tour in ("local", "règle", "local", "règle", "écrit"):
            monkeypatch.setattr(banc.agent, "_handle", regle if tour == "règle" else vrai)
            await banc.agent.handle("Bonjour", appel if tour != "écrit" else None, Mode.AUTO, _noop,
                                    spoken=tour != "écrit")
            await asyncio.sleep(0.12)
            assert not banc.resumes, tour
        await banc.fini()
    asyncio.run(essai())
    assert len(banc.reperes()) == 1


def test_memoire_du_pc_liberee_pendant_une_reponse_de_claude(banc, monkeypatch):
    """Le tour de Claude finit après : le modèle n'est pas rechargé derrière l'utilisateur."""
    banc.echange(13)

    async def run_claude(*_a, **_k):
        await banc.agent.stop_auto()
        return {"ok": True, "result": "Fait."}
    monkeypatch.setattr(claude_delegate, "run_claude", run_claude)

    async def essai():
        banc.agent._due[banc.cid] = Mode.PC_FIXE
        await banc.agent.handle("Continue", banc.cid, Mode.CLAUDE, _noop)
        await banc.fini()
    asyncio.run(essai())
    assert not banc.agent._due and not banc.resumes


def test_compact_arrete_n_est_pas_refait(banc):
    banc.echange(13)

    async def essai():
        banc.agent._due[banc.cid] = Mode.AUTO
        banc.bloque = asyncio.Event()
        demande = asyncio.create_task(banc.agent.compact(banc.cid, Mode.AUTO, "les dates"))
        while not banc.resumes:
            await asyncio.sleep(0.005)
        demande.cancel()
        with pytest.raises(asyncio.CancelledError):
            await demande
        banc.bloque.set()
        await banc.fini()
        await asyncio.sleep(0.02)
    asyncio.run(essai())
    assert len(banc.resumes) == 1 and not banc.reperes()


def test_carte_rendue_avant_la_veille(banc):
    banc.echange(13)

    async def essai():
        banc.bloque = asyncio.Event()
        await banc.agent.handle("Et ensuite ?", banc.cid, Mode.AUTO, _noop)
        while not banc.resumes:
            await asyncio.sleep(0.005)
        await banc.agent.stop_auto()
        assert banc.agent._auto.done() and not banc.agent._due
        await banc.agent.stop_auto()   # plus rien à arrêter
    asyncio.run(essai())
    assert not banc.reperes() and main.desktop.before_free == main.agent.stop_auto


def test_attend_la_fin_d_une_reponse_locale(banc):
    """Le modèle local répond ailleurs : le résumé ne se glisse pas entre deux de ses commandes."""
    banc.echange(13)

    async def essai():
        banc.agent._local_turns.add("autre")
        await banc.agent.handle("Et ensuite ?", banc.cid, Mode.AUTO, _noop)
        assert banc.agent._auto is None and banc.cid in banc.agent._due
        banc.agent._local_turns.clear()
        banc.agent._start_auto()
        await banc.fini()
    asyncio.run(essai())
    assert len(banc.reperes()) == 1


def test_conversation_supprimee_ou_devenue_privee(banc):
    banc.echange(13)

    async def essai():
        for prepare in (lambda c: banc.memory.set_meta(c, private=True), banc.memory.delete_conversation):
            cid = banc.memory.create_conversation("x")
            banc.echange(13, cid=cid)
            prepare(cid)
            banc.agent._due[cid] = Mode.AUTO
            banc.agent._start_auto()
            await banc.fini()
            assert not banc.agent._due
    asyncio.run(essai())
    assert not banc.resumes


def test_garde_sa_place_dans_la_liste(banc):
    banc.echange(13)
    autre = banc.memory.create_conversation("Plus récente")
    banc.memory.add_message(autre, "user", "Bonjour")

    async def essai():
        banc.agent._due[banc.cid] = Mode.AUTO
        banc.agent._start_auto()
        await banc.fini()
    asyncio.run(essai())
    assert banc.reperes()
    dates = {c: banc.memory.conversation_head(c)["updated_at"] for c in (autre, banc.cid)}
    assert dates[autre] > dates[banc.cid]


def test_debut_des_derniers_echanges():
    def m(*roles):
        return [{"role": "user" if r == "u" else "assistant"} for r in roles]
    assert compaction.tail_start(m(*"uauaua"), [10] * 6, 40) == 2
    assert compaction.tail_start(m(*"uauaua"), [10] * 6, 39) == 4
    assert compaction.tail_start(m(*"ua"), [999, 999], 1) == 0
    assert compaction.tail_start(m("a"), [1], 9) == 1


def test_interrupteur():
    client = TestClient(main.app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420",
                        headers={"X-Nova": "1"})
    avant = main.agent.auto_compact
    try:
        assert client.post("/api/settings/auto-compact", json={"enabled": False}).json() == {"auto_compact": False}
        assert main.agent.auto_compact is False and main.memory.kv_get("auto_compact") is False
    finally:
        main.agent.set_auto_compact(avant)


@pytest.mark.parametrize("duree, annonces", [(1, 1), (0, 1)])
def test_veille_du_pc_repoussee_pas_annulee(duree, annonces):
    """Un résumé juste après une longue tâche : la veille automatique prévue a toujours lieu."""
    s = settings.model_copy(deep=True)
    s.router.heavy_task_min_s, s.router.auto_sleep_idle_s = 60, 0
    dits, veilles = [], []

    async def dire(ev):
        dits.append(ev)

    async def dormir():
        veilles.append(1)

    async def essai():
        r = Router(s, dire)
        r.auto_sleep, r.desktop_woken_by_nova, r.sleep_callback = True, True, dormir
        r._desktop_begin()
        r._desktop_end(120)
        r._desktop_begin()          # résumé automatique : court, ou interrompu (0)
        await asyncio.sleep(0.01)
        assert not veilles
        r._desktop_end(duree)
        await asyncio.sleep(0.02)
        r._desktop_begin()
        r._desktop_end(duree)       # tâche courte sans veille prévue : rien
        await asyncio.sleep(0.02)
    asyncio.run(essai())
    assert veilles == [1] and len(dits) <= annonces
