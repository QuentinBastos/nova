import asyncio

from backend import work


def test_auteur_des_actions(monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")
    assert work.current_actor() == "claude-code-cli"
    monkeypatch.setenv("NOVA_ACTOR", "claude-nova")
    assert work.current_actor() == "claude-nova"


def test_journal_des_actions(monkeypatch):
    monkeypatch.setenv("NOVA_ACTOR", "gemini-cli")

    @work._writes
    async def ticket_step(number, step, done=True):
        return {"number": number}

    @work._writes
    async def ticket_set_status(number, status):
        raise RuntimeError("GitHub refuse")

    asyncio.run(ticket_step(42, "1"))
    try:
        asyncio.run(ticket_set_status(42, "fait"))
    except RuntimeError:
        pass
    acts = work.ticket_activity(42)
    assert acts[0]["actor_label"] == "Gemini CLI" and acts[0]["action"] == "étape 2 cochée"
    assert all("statut" not in a["action"] for a in acts)            # une écriture échouée n'est pas notée
    assert work.last_activity_map()[42]["external"] is True
