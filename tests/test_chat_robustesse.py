"""Chat : réponse arrêtée gardée, validations d'un tour arrêté refusées, flux qui donne signe de vie."""

import asyncio

from backend import main


def test_reponse_arretee_gardee(monkeypatch):
    cid = main.memory.ensure_conversation(None, "Arrêt")
    started = asyncio.Event()

    async def _handle(text, conv_id, mode, send, history, spoken, **_k):
        main.memory.add_message(conv_id, "user", text)
        await send({"type": "start", "message_id": "m1", "conversation_id": conv_id, "engine": "Claude"})
        await send({"type": "token", "message_id": "m1", "text": "Voici le début"})
        started.set()
        await asyncio.sleep(60)

    monkeypatch.setattr(main.agent, "_handle", _handle)

    async def go():
        task = asyncio.create_task(main.agent.handle("Bonjour", cid, main.Mode("claude"), lambda ev: asyncio.sleep(0)))
        await started.wait()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(go())
    msgs = [(m["role"], m["content"]) for m in main.memory.messages(cid)]
    assert msgs[0] == ("user", "Bonjour")
    assert msgs[1][0] == "assistant" and msgs[1][1].startswith("Voici le début") and "arrêtée" in msgs[1][1]


def test_reponse_finie_pas_doublee(monkeypatch):
    cid = main.memory.ensure_conversation(None, "Fin")

    async def _handle(text, conv_id, mode, send, history, spoken, **_k):
        await send({"type": "token", "message_id": "m1", "text": "Réponse"})
        main.memory.add_message(conv_id, "assistant", "Réponse", "Claude")
        await send({"type": "done", "message_id": "m1", "conversation_id": conv_id})

    monkeypatch.setattr(main.agent, "_handle", _handle)
    asyncio.run(main.agent.handle("x", cid, main.Mode("claude"), lambda ev: asyncio.sleep(0)))
    assert [m["content"] for m in main.memory.messages(cid)] == ["Réponse"]


def test_arreter_refuse_les_validations_du_tour():
    async def go():
        ask = asyncio.create_task(main.broker.ask("Bash", {"command": "rm -rf build"}, "Claude veut supprimer",
                                                  conversation_id="conv-arret"))
        other = asyncio.create_task(main.broker.ask("Bash", {}, "autre", conversation_id="conv-autre"))
        await asyncio.sleep(0.05)
        out = await main.stop_chat("conv-arret")
        dec = await asyncio.wait_for(ask, 2)
        still = [r["conversation_id"] for r in main.broker.pending_requests()]
        main.broker.deny_conversation("conv-autre")
        await other
        return out, dec, still

    out, dec, still = asyncio.run(go())
    assert out == {"ok": True} and dec.approved is False
    assert still == ["conv-autre"]          # les autres conversations gardent leurs demandes


def test_flux_du_chat_donne_signe_de_vie(monkeypatch):
    """Un tour silencieux (validation en attente) : le flux envoie « : keepalive » au lieu de se taire 30 s."""
    import inspect

    src = inspect.getsource(main.chat_sse)
    assert "keepalive" in src and "wait_for(queue.get(), 15)" in src


def test_reponse_arretee_sans_texte_marquee(monkeypatch):
    """Claude Code n'écrit sa réponse qu'à la fin : arrêté avant, la question ne reste pas seule."""
    cid = main.memory.ensure_conversation(None, "Arrêt sans texte")
    started = asyncio.Event()

    async def _handle(text, conv_id, mode, send, history, spoken, **_k):
        main.memory.add_message(conv_id, "user", text)
        await send({"type": "start", "message_id": "m1", "conversation_id": conv_id, "engine": "Claude Code"})
        started.set()
        await asyncio.sleep(60)

    monkeypatch.setattr(main.agent, "_handle", _handle)

    async def go():
        task = asyncio.create_task(main.agent.handle("Écris", cid, main.Mode("claude"), lambda ev: asyncio.sleep(0)))
        await started.wait()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(go())
    msgs = main.memory.messages(cid)
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[1]["content"] == "*(Réponse arrêtée)*" and msgs[1]["engine"] == "Claude Code"
