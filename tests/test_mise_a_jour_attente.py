"""Mise à jour « quand Nova aura fini » et « quand même » : attente gardée dans les données, départ seul quand
plus rien ne tourne (garde-fous revérifiés), annulation, arrêt des tours avant une mise à jour forcée."""

import asyncio
import json
import os
import time

import pytest
from starlette.testclient import TestClient

from backend import openai_api, updater

LOCAL = ("127.0.0.1", 50000)
GUARD = {"X-Nova": "1"}


@pytest.fixture
def client():
    from backend.main import app

    return TestClient(app, client=LOCAL, base_url="http://127.0.0.1:8420")


@pytest.fixture
def launched(monkeypatch, data_dir):
    """update.sh jamais lancé pour de vrai : les lancements sont notés ici, et rien d'autre ne bloque."""
    calls: list[list[str]] = []
    monkeypatch.setattr(updater, "supported", lambda: (True, ""))
    monkeypatch.setattr(updater.native, "build_status", lambda: {"state": "none"})
    monkeypatch.setattr(updater, "dirty", lambda: False)
    monkeypatch.setattr(updater.subprocess, "Popen", lambda argv, *a, **k: calls.append(argv))
    monkeypatch.setattr(openai_api, "_voice_seen", 0.0)
    for name in ("update-status.json", "update-pending.json"):
        (data_dir / name).unlink(missing_ok=True)
    yield calls
    for name in ("update-status.json", "update-pending.json"):
        (data_dir / name).unlink(missing_ok=True)


# Pid d'un update.sh vivant : celui de ces tests.
LIVE = os.getpid()


def _busy_turn(monkeypatch, cid="conv-test", **fields):
    from backend import main

    monkeypatch.setitem(main.agent.activity, cid, {"conversation_id": cid, **fields})


def test_attente_puis_depart_quand_tout_est_fini(client, launched, monkeypatch, data_dir):
    from backend import main

    _busy_turn(monkeypatch, label="Nova écrit la réponse")
    r = client.post("/api/update", json={"mode": "idle"}, headers=GUARD)
    assert r.status_code == 200 and r.json()["pending"]["state"] == "waiting"
    assert launched == []
    # Gardée dans les données : un autre appareil (ou le backend relancé) la voit.
    saved = json.loads((data_dir / "update-pending.json").read_text(encoding="utf-8"))
    assert saved["action"] == "update" and saved["state"] == "waiting"
    state = client.get("/api/update/status").json()
    assert state["pending"]["state"] == "waiting" and state["busy"]["count"] == 1

    busy = lambda: main._busy()["text"]  # noqa: E731
    assert asyncio.run(updater.run_pending(busy)) is None   # toujours occupée : on attend
    assert launched == []
    main.agent.activity.pop("conv-test")
    assert asyncio.run(updater.run_pending(busy)) == {"ok": True}
    assert launched and launched[-1][-1].endswith("update.sh")
    assert updater.pending() is None and updater.status()["state"] == "running"


def test_attente_retour_en_arriere(client, launched, monkeypatch):
    monkeypatch.setattr(updater, "previous", lambda: {"from": "1111111", "to": "2222222", "at": None})
    _busy_turn(monkeypatch)
    r = client.post("/api/update/rollback", json={"mode": "idle"}, headers=GUARD)
    assert r.json()["pending"]["action"] == "rollback"
    asyncio.run(updater.run_pending(lambda: ""))
    assert launched[-1][-1] == "--rollback"


def test_sans_travail_en_cours_part_tout_de_suite(client, launched):
    r = client.post("/api/update", json={"mode": "idle"}, headers=GUARD)
    assert r.json() == {"ok": True} and len(launched) == 1 and updater.pending() is None


def test_annuler_l_attente(client, launched, monkeypatch):
    _busy_turn(monkeypatch)
    client.post("/api/update", json={"mode": "idle"}, headers=GUARD)
    assert client.post("/api/update/cancel", headers=GUARD).json() == {"ok": True, "started": False}
    assert updater.pending() is None
    assert asyncio.run(updater.run_pending(lambda: "")) is None and launched == []
    assert client.post("/api/update/cancel", headers=GUARD).json() == {"ok": False, "started": False}


def test_attente_persistee_relue_apres_redemarrage(launched, data_dir):
    """Le fichier seul suffit : c'est ce que retrouve un backend relancé."""
    (data_dir / "update-pending.json").write_text(
        json.dumps({"action": "update", "state": "waiting", "at": 1.0}), encoding="utf-8")
    assert updater.pending()["state"] == "waiting"
    asyncio.run(updater.run_pending(lambda: ""))
    assert len(launched) == 1
    # Fichier abîmé ou action inconnue : aucune attente.
    (data_dir / "update-pending.json").write_text('{"action": "rm -rf", "state": "waiting"}', encoding="utf-8")
    assert updater.pending() is None


def test_garde_fous_revérifiés_au_depart(launched, monkeypatch, data_dir):
    updater.wait("update")
    # Devenue impossible pendant l'attente (Docker, Windows, dépôt retiré…) : échec clair, rien de lancé.
    monkeypatch.setattr(updater, "supported", lambda: (False, "scripts/update.sh introuvable"))
    failed = asyncio.run(updater.run_pending(lambda: ""))
    assert failed["state"] == "failed" and "update.sh introuvable" in failed["message"]
    assert launched == [] and updater.pending()["state"] == "failed"
    # Un échec ne repart pas tout seul.
    monkeypatch.setattr(updater, "supported", lambda: (True, ""))
    assert asyncio.run(updater.run_pending(lambda: "")) is None and launched == []


def test_reconstruction_de_nova_studio_fait_attendre(launched, monkeypatch):
    """Comptée par le travail en cours (main._busy) : l'attente ne part pas, et ne devient pas un échec."""
    from backend import main

    updater.wait("update")
    monkeypatch.setattr(updater.native, "build_status", lambda: {"state": "running"})
    assert asyncio.run(updater.run_pending(lambda: main._busy()["text"])) is None
    assert launched == [] and updater.pending()["state"] == "waiting"


def test_attendre_accepte_pendant_une_reconstruction(client, launched, monkeypatch):
    """Une reconstruction de Nova Studio en cours : « Attendre la fin » met en attente au lieu de refuser."""
    from backend import main

    monkeypatch.setattr(updater.native, "build_status", lambda: {"state": "running"})
    _busy_turn(monkeypatch)
    r = client.post("/api/update", json={"mode": "idle"}, headers=GUARD)
    assert r.status_code == 200 and r.json()["pending"]["state"] == "waiting"
    main.agent.activity.pop("conv-test")
    busy = lambda: main._busy()["text"]  # noqa: E731
    assert asyncio.run(updater.run_pending(busy)) is None and launched == []
    monkeypatch.setattr(updater.native, "build_status", lambda: {"state": "ok"})
    assert asyncio.run(updater.run_pending(busy)) == {"ok": True}


def test_reconstruction_seule_propose_d_attendre(client, launched, monkeypatch):
    """Rien d'autre ne tourne : la reconstruction compte comme du travail en cours, l'interface propose les trois
    choix (refus de « tout de suite », puis attente acceptée)."""
    monkeypatch.setattr(updater.native, "build_status", lambda: {"state": "running"})
    busy = client.get("/api/update/status").json()["busy"]
    assert busy["build"] and busy["count"] == 1 and busy["text"] == "la reconstruction de Nova Studio"
    r = client.post("/api/update", json={"mode": "now"}, headers=GUARD)
    assert r.status_code == 409 and "reconstruire" in r.json()["detail"]
    r = client.post("/api/update", json={"mode": "idle"}, headers=GUARD)
    assert r.json()["pending"]["state"] == "waiting" and launched == []


def test_echec_de_l_attente_notifie_une_fois(launched, monkeypatch):
    """Personne ne regarde peut-être : la raison part en notification, une seule fois."""
    monkeypatch.setattr(updater, "PENDING_EVERY_S", 0)
    updater.wait("update")
    monkeypatch.setattr(updater, "supported", lambda: (False, "scripts/update.sh introuvable"))
    told: list[str] = []

    async def on_failed(action: str, message: str) -> None:
        told.append(message)

    async def scenario():
        loop = asyncio.create_task(updater.pending_forever(lambda: "", on_failed))
        for _ in range(20):
            await asyncio.sleep(0.01)
        loop.cancel()

    asyncio.run(scenario())
    assert len(told) == 1 and "update.sh introuvable" in told[0] and launched == []


def test_attente_refusee_si_impossible(client, launched, monkeypatch):
    monkeypatch.setattr(updater, "previous", lambda: None)
    _busy_turn(monkeypatch)
    r = client.post("/api/update/rollback", json={"mode": "idle"}, headers=GUARD)
    assert r.status_code == 409 and "Pas de version précédente" in r.json()["detail"]
    assert updater.pending() is None


def test_tout_de_suite_refuse_pendant_le_travail(client, launched, monkeypatch):
    _busy_turn(monkeypatch)
    r = client.post("/api/update", json={"mode": "now"}, headers=GUARD)
    assert r.status_code == 409 and launched == []


def test_quand_meme_arrete_les_tours_puis_lance(client, launched, monkeypatch):
    from backend import main

    stopped = []

    async def session():
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            stopped.append(True)
            main.agent.activity.pop("conv-claude", None)   # comme agent.handle à l'arrêt
            raise

    async def scenario():
        task = asyncio.create_task(session())
        main._runs["conv-claude"] = task
        main.agent.activity["conv-claude"] = {"conversation_id": "conv-claude", "ticket": 12, "engine": ""}
        await asyncio.sleep(0)
        try:
            assert main._busy()["text"] == "1 tâche (dont 1 session Claude Code)"
            return await main._update("update", main.UpdateBody(mode="force"))
        finally:
            main._runs.pop("conv-claude", None)
            main.agent.activity.pop("conv-claude", None)

    assert asyncio.run(scenario()) == {"ok": True}
    assert stopped == [True] and len(launched) == 1


def test_quand_meme_ne_perd_pas_le_travail_du_depot(client, launched, monkeypatch):
    """Dépôt de Nova modifié : rien n'est arrêté ni lancé (update.sh refuserait, le travail resterait en plan)."""
    from backend import main

    monkeypatch.setattr(updater, "dirty", lambda: True)
    _busy_turn(monkeypatch)
    cancelled = []
    monkeypatch.setattr(main, "_stop_all_turns", lambda: cancelled.append(True))
    r = client.post("/api/update", json={"mode": "force"}, headers=GUARD)
    assert r.status_code == 409 and "non commitées" in r.json()["detail"]
    assert cancelled == [] and launched == []


def test_quand_meme_modifications_laissees_par_une_session(client, launched, monkeypatch):
    from backend import main

    states = iter([False, True])   # propre avant l'arrêt, modifié après
    monkeypatch.setattr(updater, "dirty", lambda: next(states))
    _busy_turn(monkeypatch)

    async def stop() -> None:
        return None
    monkeypatch.setattr(main, "_stop_all_turns", stop)
    r = client.post("/api/update", json={"mode": "force"}, headers=GUARD)
    assert r.status_code == 409 and "ne rien perdre" in r.json()["detail"] and launched == []
    assert "mise à jour annulée" in r.json()["detail"]


def test_revenir_quand_meme_modifications_laissees_dit_retour(client, launched, monkeypatch):
    from backend import main

    monkeypatch.setattr(updater, "previous", lambda: {"from": "1111111", "to": "2222222", "at": None})
    states = iter([False, True])
    monkeypatch.setattr(updater, "dirty", lambda: next(states))
    _busy_turn(monkeypatch)

    async def stop() -> None:
        return None
    monkeypatch.setattr(main, "_stop_all_turns", stop)
    r = client.post("/api/update/rollback", json={"mode": "force"}, headers=GUARD)
    assert r.status_code == 409 and "retour annulé pour ne rien perdre" in r.json()["detail"] and launched == []


def test_conversation_vocale_comptee(client, launched, monkeypatch):
    import time

    monkeypatch.setattr(openai_api, "_voice_seen", time.time())
    busy = client.get("/api/update/status").json()["busy"]
    assert busy["voice"] and busy["count"] == 1 and busy["text"] == "une conversation vocale"
    # Silence de plus de quelques minutes : l'appel est tenu pour fini.
    assert not openai_api.voice_live(time.time() + openai_api.VOICE_IDLE_S + 1)
    r = client.post("/api/update", json={"mode": "now"}, headers=GUARD)
    assert r.status_code == 409 and launched == []


def test_sans_corps_reste_tout_de_suite(client, launched):
    """Les anciens clients (sans mode) lancent tout de suite, comme avant."""
    assert client.post("/api/update", headers=GUARD).json() == {"ok": True}


def test_voix_vue_au_prechauffage(client, launched, monkeypatch):
    from backend import main

    async def nothing(*a, **k):
        return None

    monkeypatch.setattr(main.voice, "preload", nothing)
    monkeypatch.setattr(main.agent, "prime", nothing)
    assert not main._busy()["voice"]
    from backend import devices

    # Préchauffage d'un autre client (sans le jeton de l'agent vocal) : pas un appel vocal.
    assert client.post("/v1/prime", json={}).status_code == 200
    assert not main._busy()["voice"]
    assert client.post("/v1/prime", json={}, headers={"Authorization": f"Bearer {devices.ensure_voice_token()}"}
                       ).status_code == 200
    assert main._busy()["voice"]


def _spoken_turn(client, monkeypatch, **headers):
    from backend import main

    async def handle(text, session, mode, put, **k):
        await put({"type": "token", "text": "Bien reçu."})

    monkeypatch.setattr(main.agent, "handle", handle)
    r = client.post("/v1/chat/completions", headers={"x-nova-spoken": "1", **headers},
                    json={"model": "nova-auto", "messages": [{"role": "user", "content": "Bonjour"}]})
    assert r.status_code == 200, r.text


def test_voix_vue_a_un_tour_parle_local(client, launched, monkeypatch):
    from backend import main

    from backend import devices

    _spoken_turn(client, monkeypatch, **{"x-nova-session": "livekit-salon",
                                         "Authorization": f"Bearer {devices.ensure_voice_token()}"})
    assert main._busy()["voice"]


def test_tour_parle_d_un_appareil_ne_compte_pas_comme_voix(client, launched, monkeypatch):
    """Un appareil appairé (clé API) qui envoie x-nova-spoken n'est pas l'agent vocal de la machine maison."""
    from backend import devices, main

    token, _ = devices.register("Clé de test", "api")
    _spoken_turn(client, monkeypatch, Authorization=f"Bearer {token}")
    assert not main._busy()["voice"]


def test_tour_de_la_salle_vocale_compte_comme_voix(client, launched, monkeypatch):
    from backend import main

    _busy_turn(monkeypatch, cid="livekit-salon")
    busy = main._busy()
    assert busy["voice"] and busy["tasks"] == 0 and busy["count"] == 1 and busy["text"] == "une conversation vocale"


def test_sessions_de_plusieurs_ia_de_code(client, launched, monkeypatch):
    from backend import main

    _busy_turn(monkeypatch, cid="conv-a", engine="Claude Code")
    _busy_turn(monkeypatch, cid="conv-b", engine="Codex")
    _busy_turn(monkeypatch, cid="livekit-salon")
    monkeypatch.setattr(updater.native, "build_status", lambda: {"state": "running"})
    assert main._busy()["text"] == ("2 tâches (dont 2 sessions d'IA de code), une conversation vocale et la "
                                    "reconstruction de Nova Studio")
    main.agent.activity.pop("conv-b")
    main.agent.activity.pop("livekit-salon")
    assert main._busy()["text"] == "1 tâche (dont 1 session Claude Code) et la reconstruction de Nova Studio"


def test_tour_de_ticket_sur_un_autre_moteur_reste_une_tache(client, launched, monkeypatch):
    """Dans la conversation d'un ticket, le routeur ou un modèle local répond : une tâche, pas une session."""
    from backend import main

    _busy_turn(monkeypatch, cid="conv-a", ticket=12, engine="Routeur")
    assert main._busy()["text"] == "1 tâche"
    _busy_turn(monkeypatch, cid="conv-b", ticket=13, engine="Claude Code")
    busy = main._busy()
    assert busy["sessions"] == 1 and busy["text"] == "2 tâches (dont 1 session Claude Code)"


def test_quand_meme_pendant_une_conversation_vocale(client, launched, monkeypatch):
    """« Mettre à jour quand même » coupe l'appel : la voix ne retient pas la mise à jour, « tout de suite » si."""
    from backend import main

    monkeypatch.setattr(openai_api, "_voice_seen", time.time())
    assert main._busy()["voice"]
    r = client.post("/api/update", json={"mode": "now"}, headers=GUARD)
    assert r.status_code == 409 and launched == []
    r = client.post("/api/update", json={"mode": "force"}, headers=GUARD)
    assert r.status_code == 200 and r.json() == {"ok": True} and len(launched) == 1


def test_depot_modifie_pendant_l_attente_echoue_avec_notification(launched, monkeypatch):
    """Une session laisse des modifications non commitées dans le dépôt de Nova : update.sh refuserait, sans le
    dire à personne. L'attente devient un échec, avec sa raison (bandeau, notification), et rien n'est lancé."""
    updater.wait("update")
    monkeypatch.setattr(updater, "dirty", lambda: True)
    failed = asyncio.run(updater.run_pending(lambda: ""))
    assert failed["state"] == "failed" and failed["message"].startswith("La mise à jour n'a pas pu partir. ")
    assert "non commitées" in failed["message"]
    assert launched == [] and updater.pending()["state"] == "failed"


def test_attendre_accepte_un_depot_modifie(client, launched, monkeypatch):
    """La session en cours commite souvent à la fin : un dépôt modifié ne refuse pas l'attente, il est revu au
    départ (et « tout de suite » le refuse)."""
    monkeypatch.setattr(updater, "dirty", lambda: True)
    _busy_turn(monkeypatch)
    r = client.post("/api/update", json={"mode": "idle"}, headers=GUARD)
    assert r.json()["pending"]["state"] == "waiting"
    from backend import main

    main.agent.activity.pop("conv-test")
    r = client.post("/api/update", json={"mode": "now"}, headers=GUARD)
    assert r.status_code == 409 and "non commitées" in r.json()["detail"] and launched == []


def _finish(data_dir, state, message):
    (data_dir / "update-status.json").write_text(json.dumps({"state": state, "at": 2.0, "message": message}),
                                                 encoding="utf-8")


def test_echec_d_une_mise_a_jour_partie_seule(launched, data_dir):
    """Partie seule, elle échoue (dépôt divergé, étape cassée puis retour) : l'attente devient un échec notifié,
    comme un refus au départ, même après un redémarrage du backend (suivi gardé dans les données)."""
    updater.wait("update")
    assert asyncio.run(updater.run_pending(lambda: "")) == {"ok": True}
    assert updater.pending() is None   # partie : plus rien n'attend, l'interface suit la mise à jour
    assert asyncio.run(updater.run_pending(lambda: "")) is None   # toujours en cours
    _finish(data_dir, "failed", "La version locale a divergé (commits locaux) : mise à jour annulée")
    failed = asyncio.run(updater.run_pending(lambda: ""))
    assert failed["state"] == "failed" and "divergé" in failed["message"]
    assert updater.pending()["state"] == "failed" and len(launched) == 1


def test_reussite_d_une_mise_a_jour_partie_seule(launched, data_dir):
    updater.wait("update")
    asyncio.run(updater.run_pending(lambda: ""))
    _finish(data_dir, "ok", "Nova est passée de 1111111 à 2222222")
    assert asyncio.run(updater.run_pending(lambda: "")) is None
    assert not (data_dir / "update-pending.json").exists()


def test_attente_laisse_le_temps_de_voir_un_appel_au_demarrage(launched, monkeypatch):
    """Backend relancé pendant un appel vocal : rien ne le montre avant sa phrase suivante, la mise à jour attendue
    ne part pas tout de suite."""
    monkeypatch.setattr(updater, "PENDING_EVERY_S", 0)
    updater.wait("update")

    async def on_failed(action: str, message: str) -> None:
        return None

    async def scenario():
        loop = asyncio.create_task(updater.pending_forever(lambda: "", on_failed, settle_s=3600))
        for _ in range(10):
            await asyncio.sleep(0.01)
        loop.cancel()

    asyncio.run(scenario())
    assert launched == [] and updater.pending()["state"] == "waiting"


def test_travail_nouveau_refuse_pendant_la_mise_a_jour(client, launched, monkeypatch):
    """Le redémarrage de la fin couperait ce qui commence maintenant : chat, réponse depuis une notification,
    voix et relance après une limite attendent la nouvelle version."""
    from backend import main

    assert client.post("/api/update", headers=GUARD).json() == {"ok": True}
    r = client.post("/api/chat", json={"text": "Bonjour"}, headers=GUARD)
    assert r.status_code == 503 and r.json()["detail"] == updater.UPDATING
    cid = main.memory.ensure_conversation(None, "Test mise à jour")
    r = client.post(f"/api/chat/{cid}/reply", json={"text": "Oui"}, headers=GUARD)
    assert r.status_code == 503

    async def handle(*a, **k):
        pytest.fail("tour lancé pendant la mise à jour")

    monkeypatch.setattr(main.agent, "handle", handle)
    r = client.post("/v1/chat/completions", headers={"x-nova-spoken": "1", "x-nova-session": "livekit-salon"},
                    json={"model": "nova-auto", "messages": [{"role": "user", "content": "Bonjour"}]})
    assert "se met à jour" in r.json()["choices"][0]["message"]["content"]
    r = client.post("/ollama/api/chat", json={"model": "nova-auto", "stream": False,
                                              "messages": [{"role": "user", "content": "Bonjour"}]})
    assert r.status_code == 503 and r.json()["error"] == updater.UPDATING

    queue = [{"cid": cid, "at": 0, "provider": "claude"}]
    monkeypatch.setattr(main, "_resume_queue", lambda: queue)
    monkeypatch.setattr(main, "_launch_turn", lambda *a: pytest.fail("relance pendant la mise à jour"))
    asyncio.run(main._resume_due())


def test_deux_lancements_en_meme_temps_un_seul_update_sh(launched, monkeypatch):
    """Double clic sur le bandeau, ou attente qui part pendant qu'un autre appareil lance : chaque lancement tourne
    dans un fil, et les garde-fous prennent du temps (git status). Un seul update.sh part."""
    import threading
    import time

    def slow_dirty() -> bool:
        time.sleep(0.05)
        return False

    monkeypatch.setattr(updater, "dirty", slow_dirty)
    results: list[str] = []

    def go() -> None:
        try:
            updater.launch("update")
            results.append("lancée")
        except RuntimeError as exc:
            results.append(str(exc))

    threads = [threading.Thread(target=go) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(launched) == 1
    assert sorted(results) == ["Une mise à jour est déjà en cours", "lancée"]


def test_attente_annulee_juste_avant_le_depart(launched, monkeypatch):
    """Annulée sur un autre appareil entre la lecture de l'attente et le départ : rien ne part."""
    updater.wait("update")
    real = updater._advance

    def cancel_then_advance(*a):
        updater.cancel_pending()
        return real(*a)

    monkeypatch.setattr(updater, "_advance", cancel_then_advance)
    assert asyncio.run(updater.run_pending(lambda: "")) is None and launched == []


def test_echec_d_un_retour_attendu_titre_de_la_notification(monkeypatch):
    from backend import alerts

    sent: list[str] = []

    async def notify(title, body, url, tag, reply=None):
        sent.append(title)

    monkeypatch.setattr(alerts, "_notify", notify)
    asyncio.run(alerts.update_blocked("rollback", "Le retour à la version précédente n'a pas pu partir."))
    asyncio.run(alerts.update_blocked("update", "La mise à jour n'a pas pu partir."))
    assert sent == ["Retour à la version précédente en échec", "Mise à jour de Nova en échec"]


def test_quand_meme_arrete_aussi_les_tours_hors_studio(client, launched, monkeypatch):
    """Tours du WebSocket, de /v1 et de /ollama (appareils appairés) : pas dans _runs, arrêtés quand même."""
    from backend import main
    from backend.router import Mode

    stopped = []

    async def work(text, cid, *a, **k):
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            stopped.append(cid)
            raise

    monkeypatch.setattr(main.agent, "_handle", work)

    async def nothing(ev):
        return None

    async def scenario():
        cid = main.memory.ensure_conversation(None, "Tour du WebSocket")
        task = asyncio.create_task(main.agent.handle("Bonjour", cid, Mode.AUTO, nothing))
        await asyncio.sleep(0.01)
        assert task in main.agent.turns and main._busy()["tasks"] == 1
        out = await main._update("update", main.UpdateBody(mode="force"))
        assert task.cancelled() and task not in main.agent.turns
        return cid, out

    cid, out = asyncio.run(scenario())
    assert out == {"ok": True} and stopped == [cid] and len(launched) == 1


def test_quand_meme_attend_que_tout_soit_arrete(launched):
    """Un tour encore en route après le délai pourrait écrire dans le dépôt pendant la mise à jour : rien ne part."""
    from backend import main

    async def stubborn():
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            await asyncio.sleep(0.5)   # processus d'IA de code lent à s'arrêter

    async def scenario():
        task = asyncio.create_task(stubborn())
        main._runs["conv-lente"] = task
        await asyncio.sleep(0)
        try:
            with pytest.raises(RuntimeError, match="encore en train de s'arrêter"):
                await main._stop_all_turns(timeout=0.05)
        finally:
            main._runs.pop("conv-lente", None)
            await task

    asyncio.run(scenario())
    assert launched == []


def test_websocket_ne_lance_aucun_tour(client, monkeypatch):
    """Le WebSocket ne porte pas de chat (tour sans la garde d'un seul tour par conversation) : un message
    « chat » y est ignoré, le tour passe par /api/chat."""
    from backend import main

    # Sans le faux Popen de `launched` : l'ouverture du WebSocket lance de vrais sous-processus (état des modes).
    monkeypatch.setattr(main, "_native_local", lambda conn: True)

    async def handle(*a, **k):
        pytest.fail("tour lancé par le WebSocket")

    monkeypatch.setattr(main.agent, "handle", handle)
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "chat", "text": "Bonjour"})
        ws.send_json({"type": "ping"})
        while ws.receive_json().get("type") != "pong":
            pass


def test_travail_refuse_des_le_debut_du_lancement(client, launched, monkeypatch):
    """« Quand même » attend que les tâches s'arrêtent (jusqu'à 15 s) : pendant ce temps, rien de nouveau ne
    commence (chat, réponse, relance après une limite), et l'attente d'un autre appareil ne part pas en premier."""
    from backend import main

    cid = main.memory.ensure_conversation(None, "Test lancement")
    with updater.starting():
        assert updater.blocking() and not updater.running()
        assert client.post("/api/chat", json={"text": "Bonjour"}, headers=GUARD).status_code == 503
        assert client.post(f"/api/chat/{cid}/reply", json={"text": "Oui"}, headers=GUARD).status_code == 503
        monkeypatch.setattr(main, "_resume_queue", lambda: [{"cid": cid, "at": 0, "provider": "claude"}])
        monkeypatch.setattr(main, "_launch_turn", lambda *a: pytest.fail("relance pendant le lancement"))
        asyncio.run(main._resume_due())
        updater.wait("update")
        assert asyncio.run(updater.run_pending(lambda: "")) is None and launched == []
        with pytest.raises(RuntimeError, match="déjà en cours"):
            with updater.starting():
                pass
    assert not updater.blocking()


def test_reconstruction_de_nova_studio_refusee_pendant_la_mise_a_jour(client, launched, monkeypatch):
    """update.sh change les sources de native_app/ : une reconstruction lancée pendant son lancement ou pendant qu'il
    tourne publierait une appli faite de deux versions."""
    monkeypatch.setattr(updater.native, "start_build", lambda **k: pytest.fail("reconstruction pendant la mise à jour"))
    with updater.starting():
        r = client.post("/api/native/build", json={}, headers=GUARD)
        assert r.status_code == 409 and r.json()["detail"] == updater.UPDATING
    assert client.post("/api/update", headers=GUARD).json() == {"ok": True}
    r = client.post("/api/native/build", json={"force": True}, headers=GUARD)
    assert r.status_code == 409 and r.json()["detail"] == updater.UPDATING


def test_travail_relu_juste_avant_le_depart(launched):
    """Du travail accepté juste avant le lancement, pas encore compté : vu au dernier moment, rien ne part. Partie
    de l'attente, elle continue d'attendre au lieu d'échouer."""
    with pytest.raises(updater.Busy, match="1 tâche"):
        updater.launch("update", lambda: "1 tâche")
    assert launched == [] and updater.status()["state"] == "none"
    updater.wait("update")
    work = iter(["", "1 tâche"])   # libre à la lecture sur la boucle, occupée au départ
    assert asyncio.run(updater.run_pending(lambda: next(work))) is None
    assert launched == [] and updater.pending()["state"] == "waiting"


def test_annuler_une_attente_deja_partie(client, launched, data_dir):
    """« Annuler » touché juste après le départ : rien n'est annulé (update.sh tourne), le suivi reste, et un échec
    est quand même dit."""
    updater.wait("update")
    assert asyncio.run(updater.run_pending(lambda: "")) == {"ok": True}
    assert client.post("/api/update/cancel", headers=GUARD).json() == {"ok": False, "started": True}
    assert json.loads((data_dir / "update-pending.json").read_text(encoding="utf-8"))["state"] == "started"
    _finish(data_dir, "failed", "Dépôt injoignable : mise à jour annulée (voir logs/update.log)")
    failed = asyncio.run(updater.run_pending(lambda: ""))
    assert failed["state"] == "failed" and "injoignable" in failed["message"]


@pytest.mark.skipif(os.name == "nt", reason="os.kill(pid, 0) termine le processus sous Windows")
def test_script_tue_en_route_ne_bloque_pas_nova(client, launched, data_dir, monkeypatch):
    """update.sh tué sans écrire son issue (redémarrage du service, manque de mémoire, coupure) : son pid ne
    tourne plus, ou, après un redémarrage de la machine, est repris par un autre processus. Nova reprend le travail
    aussitôt et l'état se lit comme un échec."""
    def exists(pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True

    gone = next(pid for pid in range(99_000, 1, -1) if not exists(pid))
    status = data_dir / "update-status.json"
    status.write_text(json.dumps({"state": "running", "action": "rollback", "pid": gone, "at": time.time()}),
                      encoding="utf-8")
    assert not updater.running() and not updater.blocking()
    st = client.get("/api/update/status").json()
    assert st["state"] == "failed" and st["message"].startswith("Le retour à la version précédente s'est arrêté")
    status.write_text(json.dumps({"state": "running", "pid": LIVE, "at": time.time()}), encoding="utf-8")
    assert updater.running() and updater.blocking()
    # Machine redémarrée depuis (coupure de courant) : le pid, vivant, appartient maintenant à un autre processus.
    monkeypatch.setattr(updater, "_booted_at", lambda: time.time() - 10)
    status.write_text(json.dumps({"state": "running", "pid": LIVE, "at": time.time() - 60}), encoding="utf-8")
    assert not updater.running() and not updater.blocking()


def test_travail_refuse_jusqu_a_la_relance_des_services(launched, data_dir):
    """update.sh écrit son issue juste avant de relancer les services : tant qu'il est là, le travail nouveau
    reste refusé (la relance le couperait), sans que la mise à jour compte encore comme en cours."""
    status = data_dir / "update-status.json"
    for state in ("ok", "rolled_back"):
        status.write_text(json.dumps({"state": state, "pid": LIVE, "at": time.time()}), encoding="utf-8")
        assert updater.blocking() and not updater.running()
    # Issue d'un update.sh d'avant ce suivi (sans pid) : rien ne bloque.
    status.write_text(json.dumps({"state": "ok", "at": time.time()}), encoding="utf-8")
    assert not updater.blocking()


def test_update_sh_qui_ne_demarre_pas(launched, monkeypatch, data_dir):
    """Popen en échec : l'état d'avant revient, rien ne reste « en cours »."""
    def boom(*a, **k):
        raise OSError("bash introuvable")

    monkeypatch.setattr(updater.subprocess, "Popen", boom)
    with pytest.raises(RuntimeError, match="n'a pas pu démarrer"):
        updater.launch("update")
    assert updater.status()["state"] == "none" and not updater.blocking()


def test_etape_longue_d_un_update_sh_vivant_reste_en_cours(launched, data_dir, monkeypatch):
    """git fetch bloqué, build lent : l'état n'est pas réécrit pendant plus de 30 min, mais update.sh tourne. Aucune
    seconde mise à jour ne part à côté (une attente attend encore), mais Nova ne refuse plus le travail."""
    status = data_dir / "update-status.json"
    old = time.time() - updater.RUNNING_STALE_S - 60
    # Machine démarrée bien avant (une machine de CI peut avoir démarré il y a moins de 30 min).
    monkeypatch.setattr(updater, "_booted_at", lambda: 0.0)
    status.write_text(json.dumps({"state": "running", "pid": LIVE, "at": old}), encoding="utf-8")
    assert updater.running() and not updater.blocking()
    with pytest.raises(RuntimeError, match="déjà en cours"):
        updater.launch("update")
    # Une attente ne part pas à côté non plus : elle attend encore, sans échouer.
    (data_dir / "update-pending.json").write_text(json.dumps({"action": "update", "state": "waiting", "at": old}),
                                                  encoding="utf-8")
    assert asyncio.run(updater.run_pending(lambda: "")) is None and updater.pending()["state"] == "waiting"
    assert launched == []
    # Sans pid (update.sh d'avant ce suivi), l'âge seul décide ; avec, un plafond de dernier recours.
    status.write_text(json.dumps({"state": "running", "at": old}), encoding="utf-8")
    assert not updater.running()
    status.write_text(json.dumps({"state": "running", "pid": LIVE,
                                  "at": time.time() - updater.RUNNING_PID_STALE_S - 60}), encoding="utf-8")
    assert not updater.running()


def test_tour_arrete_pendant_sa_premiere_diffusion_ne_reste_pas_occupe(monkeypatch):
    """La première diffusion d'activité peut traîner (téléphone lent) : le tour est déjà compté dans agent.turns
    (« quand même » l'arrête), et arrêté là, il ne laisse pas de tâche fantôme qui bloquerait toute mise à jour."""
    from backend import main
    from backend.router import Mode

    async def nothing(ev):
        return None

    async def scenario():
        gate = asyncio.Event()

        async def slow_broadcast(ev):
            if ev.get("active"):   # la première seulement : celle de la fin passe
                await gate.wait()

        monkeypatch.setattr(main.agent.broker, "broadcast", slow_broadcast)
        before = main._busy()["tasks"]   # ce que d'autres tests auraient laissé
        cid = main.memory.ensure_conversation(None, "Diffusion lente")
        task = asyncio.create_task(main.agent.handle("Bonjour", cid, Mode.AUTO, nothing))
        await asyncio.sleep(0.01)
        assert task in main.agent.turns and main._busy()["tasks"] == before + 1
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert task not in main.agent.turns and cid not in main.agent.activity
        assert main._busy()["tasks"] == before

    asyncio.run(scenario())


def test_effacer_un_echec_deja_vu_ne_revient_pas(client, launched, data_dir):
    """Partie de l'attente, elle échoue et la page qui la suivait le montre : « Effacer » l'efface aussi au backend,
    sans notification plus tard. Encore en cours, ou attente créée sur un autre appareil : rien n'est effacé."""
    updater.wait("update")
    assert asyncio.run(updater.run_pending(lambda: "")) == {"ok": True}
    status = data_dir / "update-status.json"
    status.write_text(json.dumps({"state": "running", "pid": LIVE, "at": time.time()}), encoding="utf-8")
    body = {"finished_only": True}
    assert client.post("/api/update/cancel", json=body, headers=GUARD).json() == {"ok": False, "started": True}
    _finish(data_dir, "rolled_back", "Échec : Nova est restée en 1111111")
    assert client.post("/api/update/cancel", json=body, headers=GUARD).json() == {"ok": True, "started": False}
    # Le backend relancé ne trouve plus rien à suivre : aucun échec à notifier.
    assert asyncio.run(updater.run_pending(lambda: "")) is None and updater.pending() is None
    updater.wait("update")
    assert client.post("/api/update/cancel", json=body, headers=GUARD).json() == {"ok": False, "started": False}
    assert updater.pending()["state"] == "waiting"


def test_effacer_seulement_ce_que_la_page_montre(client, launched, data_dir, monkeypatch):
    """Page pas encore relue : « Effacer » d'un vieil échec, ou « Annuler » d'une attente remplacée sur un autre
    appareil, ne touche pas l'attente créée entre-temps. Celle que la page montre s'annule."""
    _busy_turn(monkeypatch)
    old = updater._fail_pending(updater.wait("update"), "La mise à jour n'a pas pu partir. Dépôt injoignable")
    waiting = client.post("/api/update", json={"mode": "idle"}, headers=GUARD).json()["pending"]
    for shown in (old, {"at": waiting["at"] - 1}):
        r = client.post("/api/update/cancel", json={"at": shown["at"]}, headers=GUARD)
        assert r.json() == {"ok": False, "started": False} and updater.pending()["state"] == "waiting"
    r = client.post("/api/update/cancel", json={"at": waiting["at"]}, headers=GUARD)
    assert r.json() == {"ok": True, "started": False} and updater.pending() is None


def test_echec_efface_ne_revient_pas_dans_entretien(client, launched, data_dir):
    """Partie de l'attente puis en échec : « Effacer » l'efface aussi de l'état relu par Entretien, sur tous les
    appareils. Une mise à jour suivante repart d'un état neuf."""
    updater.wait("update")
    asyncio.run(updater.run_pending(lambda: ""))
    _finish(data_dir, "rolled_back", "Échec : Nova est restée en 1111111")
    failed = asyncio.run(updater.run_pending(lambda: ""))
    assert not client.get("/api/update/status").json().get("dismissed")
    r = client.post("/api/update/cancel", json={"at": failed["at"]}, headers=GUARD)
    assert r.json() == {"ok": True, "started": False}
    st = client.get("/api/update/status").json()
    assert st["state"] == "rolled_back" and st["dismissed"] is True and st["pending"] is None
    _finish(data_dir, "failed", "Dépôt injoignable")
    assert not client.get("/api/update/status").json().get("dismissed")
