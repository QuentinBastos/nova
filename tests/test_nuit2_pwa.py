"""Studio en appli du téléphone (PWA) et hors connexion : ce que le service worker (livekit_app/public/sw.js) et la file
des tâches ajoutées pendant une coupure (livekit_app/components/studio/work/api.ts) attendent du backend.
Les parcours au navigateur sont dans e2e/tests/pwa-hors-connexion.spec.ts."""

import re
from pathlib import Path

from starlette.testclient import TestClient

from backend import work

ROOT = Path(__file__).resolve().parents[1]
SW = (ROOT / "livekit_app" / "public" / "sw.js").read_text(encoding="utf-8")


def _client() -> TestClient:
    from backend.main import app

    return TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420", headers={"X-Nova": "1"})


def test_file_hors_connexion_renvoyee_deux_fois_une_seule_tache():
    c = _client()
    body = {"title": "Ajout hors ligne", "client_id": "a1b2c3d4e5f60718", "remind_at": "2099-03-02T09:00"}
    first = c.post("/api/todos", json=body)
    again = c.post("/api/todos", json=body)
    assert first.status_code == again.status_code == 200
    assert first.json()["id"] == again.json()["id"]
    assert sum(t["title"] == "Ajout hors ligne" for t in c.get("/api/todos").json()) == 1


def test_titre_trop_long_refuse_en_400_et_non_en_5xx():
    # 400 : la file la retire et dit « Tâche refusée par Nova ». Un 5xx la garderait en attente pour toujours.
    r = _client().post("/api/todos", json={"title": "x" * 600, "client_id": "0f0e0d0c0b0a0908"})
    assert r.status_code == 400
    assert "Titre trop long" in r.json()["detail"]


def test_bouton_d_une_notification_d_une_tache_supprimee_rend_404():
    # Le service worker reçoit 404 : c'est « déjà traitée ailleurs », pas « Nova injoignable ».
    c = _client()
    t = work.todo_add(title="Supprimée ailleurs")
    work.todo_delete(t["id"])
    for change in ({"done": True, "from_notification": True}, {"snooze_minutes": 60, "from_notification": True}):
        assert c.patch(f"/api/todos/{t['id']}", json=change).status_code == 404


def test_reporter_depuis_une_notification_une_tache_deja_faite_ne_la_rouvre_pas():
    c = _client()
    t = work.todo_add(title="Faite ailleurs", remind_at="2099-03-02T09:00")
    c.patch(f"/api/todos/{t['id']}", json={"done": True})
    r = c.patch(f"/api/todos/{t['id']}", json={"snooze_minutes": 60, "from_notification": True}).json()
    assert r["done"] is True and r["remind_at"] == "2099-03-02T09:00"


def test_boutons_du_service_worker_et_du_backend_d_accord():
    # Actions des rappels : les noms que sw.js propose sont ceux qu'il traite, avec le drapeau from_notification.
    offered = set(re.findall(r"action: '(todo-[a-z]+)'", SW))
    handled = set(re.findall(r"event\.action === '(todo-[a-z]+)'", SW))
    assert offered == handled == {"todo-done", "todo-snooze"}
    assert SW.count("from_notification: true") == 2
    # Seules les ouvertures de page passent par la page « Nova injoignable » ; l'API garde ses propres erreurs.
    assert "event.request.mode !== 'navigate'" in SW
