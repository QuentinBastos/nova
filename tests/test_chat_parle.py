"""Conversation vocale (écouteurs, « Parler à Nova ») : le Studio demande une réponse faite pour être lue
(spoken), et le chat la transmet à l'agent. Sans spoken, rien ne change."""

from starlette.testclient import TestClient

from backend import main


def _client() -> TestClient:
    return TestClient(main.app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420",
                      headers={"X-Nova": "1"})


def test_reponse_parlee_transmise_a_l_agent(monkeypatch):
    seen = []

    async def handle(text, cid, mode, send, history=None, spoken=False, ticket=None, skill=False, again=False):
        seen.append((text, spoken))
        await send({"type": "token", "text": "Il pleut."})
        await send({"type": "done"})
        return cid

    monkeypatch.setattr(main.agent, "handle", handle)
    client = _client()
    for body in ({"text": "Quel temps fait-il ?", "spoken": True}, {"text": "Et demain ?"}):
        r = client.post("/api/chat", json=body)
        assert r.status_code == 200 and "Il pleut." in r.text
        cid = next(line for line in r.text.splitlines() if "conversation_id" in line)
        main.memory.delete_conversation(cid.split('"conversation_id": "')[1].split('"')[0])
    assert seen == [("Quel temps fait-il ?", True), ("Et demain ?", False)]


def test_sans_mode_le_backend_garde_celui_choisi(monkeypatch):
    """L'appli Android (conversation vocale) et le Studio avant son premier état envoient le message sans mode : le
    backend prend celui choisi (ici Privé), jamais « auto » par défaut, qui pourrait partir vers le cloud. Un mode
    inconnu suit la même règle ; un mode donné est respecté."""
    from backend.router import Mode

    seen = []

    async def handle(text, cid, mode, send, history=None, spoken=False, ticket=None, skill=False, again=False):
        seen.append(mode)
        await send({"type": "done"})
        return cid

    monkeypatch.setattr(main.agent, "handle", handle)
    monkeypatch.setattr(main.router, "mode", Mode.PRIVE)
    client = _client()
    for body in ({"text": "Sans mode", "spoken": True}, {"text": "Mode inconnu", "mode": "turbo"},
                 {"text": "Mode donné", "mode": "mac_only"}):
        r = client.post("/api/chat", json=body)
        assert r.status_code == 200
        cid = next(line for line in r.text.splitlines() if "conversation_id" in line)
        main.memory.delete_conversation(cid.split('"conversation_id": "')[1].split('"')[0])
    assert seen == [Mode.PRIVE, Mode.PRIVE, Mode.MAC_ONLY]
