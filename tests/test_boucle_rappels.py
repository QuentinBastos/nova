"""Boucle des rappels (reminders_forever) : un rappel arrivé à échéance part sur les trois canaux (machine, Studio,
téléphones), un canal en panne ne prive pas les autres, et un rappel qu'aucun canal n'a pu livrer est retenté avant
d'être abandonné au cinquième tour."""

from __future__ import annotations

import asyncio

import pytest

from backend import main, oskit, push, work


class _Stop(Exception):
    pass


def _run(monkeypatch, pending, fail: set[str], tours: int = 1) -> tuple[list[str], list[int]]:
    sent: list[str] = []
    marked: list[int] = []

    def channel(name):
        async def send(*_a, **_k):
            if name in fail:
                raise RuntimeError(f"{name} en panne")
            sent.append(name)
            return True

        return send

    monkeypatch.setattr(oskit, "notify", channel("machine"))
    monkeypatch.setattr(main, "_broadcast_all", channel("Studio"))
    monkeypatch.setattr(push, "send_all", channel("push"))
    monkeypatch.setattr(work, "todo_pending_reminders", lambda: [] if marked else list(pending))
    monkeypatch.setattr(work, "attention_count", lambda: 0)
    monkeypatch.setattr(work, "todo_mark_reminded", lambda tid, *_a: marked.append(tid) or True)
    main._reminder_tries.clear()
    main._reminder_channels.clear()
    left = {"n": tours}

    async def sleep(_s):
        left["n"] -= 1
        if left["n"] <= 0:
            raise _Stop

    monkeypatch.setattr(main.asyncio, "sleep", sleep)
    with pytest.raises(_Stop):
        asyncio.run(main.reminders_forever())
    return sent, marked


RAPPEL = {"id": 7, "title": "Appeler le garage", "remind_at": "2026-01-05T09:00", "remind_ts": 1.0, "ticket": None}


def test_rappel_part_sur_les_trois_canaux_puis_est_marque(monkeypatch):
    sent, marked = _run(monkeypatch, [RAPPEL], fail=set())
    assert sorted(sent) == ["Studio", "machine", "push"]
    assert marked == [7]


def test_notification_de_la_machine_en_panne_le_telephone_l_a_quand_meme(monkeypatch):
    sent, marked = _run(monkeypatch, [RAPPEL], fail={"machine"})
    assert "push" in sent and "Studio" in sent
    assert marked == [7]


def test_aucun_canal_retente_puis_abandonne_au_cinquieme_tour(monkeypatch):
    _sent, marked = _run(monkeypatch, [RAPPEL], fail={"machine", "Studio", "push"}, tours=4)
    assert marked == [] and main._reminder_tries[(7, 1.0)] == 4
    _sent, marked = _run(monkeypatch, [RAPPEL], fail={"machine", "Studio", "push"}, tours=5)
    assert marked == [7] and (7, 1.0) not in main._reminder_tries


def test_telephone_injoignable_au_reveil_le_rappel_repart_sans_rebanniere(monkeypatch):
    """Vrais retours des canaux : la machine dit vrai (bannière affichée), le push dit combien d'appareils l'ont
    reçu. Mac réveillé à 9 h 12, Wi-Fi pas encore revenu : 0 appareil. Le rappel n'est pas marqué, il repart au
    tour suivant vers le téléphone seulement, sans seconde bannière sur la machine."""
    calls: list[str] = []
    marked: list[int] = []
    phones = iter([0, 1])

    async def machine(*_a, **_k):
        calls.append("machine")
        return True

    async def studio(*_a, **_k):
        calls.append("Studio")

    async def phone(*_a, **_k):
        calls.append("push")
        return next(phones)

    monkeypatch.setattr(oskit, "notify", machine)
    monkeypatch.setattr(main, "_broadcast_all", studio)
    monkeypatch.setattr(push, "send_all", phone)
    monkeypatch.setattr(push, "active_count", lambda: 1)
    monkeypatch.setattr(work, "todo_pending_reminders", lambda: [] if marked else [RAPPEL])
    monkeypatch.setattr(work, "attention_count", lambda: 0)
    monkeypatch.setattr(work, "todo_mark_reminded", lambda tid, *_a: marked.append(tid) or True)
    main._reminder_tries.clear()
    main._reminder_channels.clear()
    left = {"n": 1}

    async def sleep(_s):
        left["n"] -= 1
        if left["n"] <= 0:
            raise _Stop

    monkeypatch.setattr(main.asyncio, "sleep", sleep)
    with pytest.raises(_Stop):
        asyncio.run(main.reminders_forever())
    assert marked == [] and sorted(calls) == ["Studio", "machine", "push"]   # téléphone non joint : pas marqué
    left["n"] = 1
    with pytest.raises(_Stop):
        asyncio.run(main.reminders_forever())
    assert marked == [7] and calls.count("machine") == 1 and calls.count("push") == 2


def test_sans_telephone_la_banniere_de_la_machine_suffit(monkeypatch):
    monkeypatch.setattr(push, "active_count", lambda: 0)
    _sent, marked = _run(monkeypatch, [RAPPEL], fail={"push"})
    assert marked == [7]


def test_rappel_reporte_apres_un_essai_rate_repart_sur_tous_les_canaux(monkeypatch):
    """Essai raté (téléphone injoignable, bannière affichée), puis rappel reporté : il quitte la file. Revenu à sa
    nouvelle heure, il repart sur tous les canaux, essais remis à zéro (avant : push seul, et un « machine » périmé
    pouvait le faire marquer livré sans rien envoyer)."""
    calls: list[str] = []
    marked: list[int] = []
    rounds = iter([[RAPPEL], [], [dict(RAPPEL, remind_at="2026-01-05T10:00", remind_ts=2.0)]])

    async def machine(*_a, **_k):
        calls.append("machine")
        return True

    async def studio(*_a, **_k):
        calls.append("Studio")

    async def phone(*_a, **_k):
        calls.append("push")
        return 0 if calls.count("push") == 1 else 1

    monkeypatch.setattr(oskit, "notify", machine)
    monkeypatch.setattr(main, "_broadcast_all", studio)
    monkeypatch.setattr(push, "send_all", phone)
    monkeypatch.setattr(push, "active_count", lambda: 1)
    monkeypatch.setattr(work, "todo_pending_reminders", lambda: next(rounds))
    monkeypatch.setattr(work, "attention_count", lambda: 0)
    monkeypatch.setattr(work, "todo_mark_reminded", lambda tid, *_a: marked.append(tid) or True)
    main._reminder_tries.clear()
    main._reminder_channels.clear()
    left = {"n": 3}

    async def sleep(_s):
        left["n"] -= 1
        if left["n"] <= 0:
            raise _Stop

    monkeypatch.setattr(main.asyncio, "sleep", sleep)
    with pytest.raises(_Stop):
        asyncio.run(main.reminders_forever())
    assert calls.count("machine") == 2 and calls.count("Studio") == 2   # 9 h, puis 10 h : tous les canaux
    assert marked == [7]


def test_fois_suivante_pendant_un_essai_repart_sur_tous_les_canaux(monkeypatch):
    """Tâche répétée : essai raté (téléphone injoignable, bannière affichée), et la tâche passe à la fois suivante
    avant le tour d'après (sans quitter la file). La nouvelle fois repart aussi sur la machine."""
    calls: list[str] = []
    marked: list[int] = []
    rounds = iter([[RAPPEL], [dict(RAPPEL, remind_at="2026-01-06T09:00", remind_ts=2.0)]])

    async def machine(*_a, **_k):
        calls.append("machine")
        return True

    async def studio(*_a, **_k):
        calls.append("Studio")

    async def phone(*_a, **_k):
        calls.append("push")
        return 0 if calls.count("push") == 1 else 1

    monkeypatch.setattr(oskit, "notify", machine)
    monkeypatch.setattr(main, "_broadcast_all", studio)
    monkeypatch.setattr(push, "send_all", phone)
    monkeypatch.setattr(push, "active_count", lambda: 1)
    monkeypatch.setattr(work, "todo_pending_reminders", lambda: next(rounds))
    monkeypatch.setattr(work, "attention_count", lambda: 0)
    monkeypatch.setattr(work, "todo_mark_reminded", lambda tid, *_a: marked.append(tid) or True)
    main._reminder_tries.clear()
    main._reminder_channels.clear()
    left = {"n": 2}

    async def sleep(_s):
        left["n"] -= 1
        if left["n"] <= 0:
            raise _Stop

    monkeypatch.setattr(main.asyncio, "sleep", sleep)
    with pytest.raises(_Stop):
        asyncio.run(main.reminders_forever())
    assert marked == [7] and calls.count("machine") == 2
    assert main._reminder_tries == {} and main._reminder_channels == {}
