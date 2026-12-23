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


def test_debut_de_serie_passe_par_l_api():
    """Le Studio envoie le début de série (« le 31 de chaque mois » tapé en avril) : la fois suivante tombe le 31."""
    from starlette.testclient import TestClient

    from backend.main import app

    client = TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    t = client.post("/api/todos", json={"title": "Loyer par l'API", "remind_at": "2099-04-30T09:00", "recur": "mois",
                                         "recur_anchor": "2099-03-31T09:00"}).json()
    try:
        assert work.todo_update(t["id"], done=True)["remind_at"] == "2099-05-31T09:00"
    finally:
        work.todo_delete(t["id"])


def test_ajout_hors_connexion_cree_une_seule_tache():
    """Nova Studio renvoie un ajout fait hors connexion dont la réponse s'est perdue : la même tâche, pas un doublon."""
    from starlette.testclient import TestClient

    from backend.main import app

    client = TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")
    body = {"title": "Acheter du pain", "client_id": "0123456789abcdef"}
    first = client.post("/api/todos", json=body).json()
    again = client.post("/api/todos", json=body).json()
    assert again["id"] == first["id"] and "client_id" not in first
    assert [t["title"] for t in work.todo_list()].count("Acheter du pain") == 1
    # Sans identifiant, deux ajouts font deux tâches ; un identifiant mal formé est refusé.
    a, b = work.todo_add("Sans identifiant"), work.todo_add("Sans identifiant")
    assert a["id"] != b["id"]
    assert client.post("/api/todos", json={"title": "x", "client_id": "pas-un-id"}).status_code == 422
    assert client.patch(f"/api/todos/{first['id']}", json={"done": True, "client_id": "fedcba9876543210"}).json()["done"]
