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
    assert marked == [] and main._reminder_tries[7] == 4
    _sent, marked = _run(monkeypatch, [RAPPEL], fail={"machine", "Studio", "push"}, tours=5)
    assert marked == [7] and 7 not in main._reminder_tries
