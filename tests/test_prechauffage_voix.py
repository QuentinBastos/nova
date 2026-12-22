"""Conversation vocale : au bip, Nova charge ses modèles pendant qu'on parle (chat du mode en cours, recherche dans
la mémoire, voix). Rien n'est chargé pour les modes en ligne ni pour le mode Privé. Ollama est simulé."""

import asyncio

import pytest

from backend import llm, main
from backend.router import Mode, Route


@pytest.fixture
def warmed(monkeypatch):
    seen: list[str] = []

    async def preload():
        seen.append("voix")

    async def route(mode):
        return Route([main.router.desktop_engine()])

    async def warmup(engine):
        seen.append(f"chat:{engine.key}")
        return 0.1

    async def embed(base, model, texts):
        seen.append("mémoire")
        return [[0.0]]

    monkeypatch.setattr(main.voice, "preload", preload)
    monkeypatch.setattr(main.router, "route", route)
    monkeypatch.setattr(llm, "warmup", warmup)
    monkeypatch.setattr(llm, "embed", embed)
    return seen


@pytest.mark.parametrize("mode,chat", [(Mode.AUTO, True), (Mode.PC_FIXE, True), (Mode.CLAUDE, False),
                                       (Mode.PRIVE, False)])
def test_modeles_charges_au_bip(warmed, monkeypatch, mode, chat):
    monkeypatch.setattr(main.router, "mode", mode)
    monkeypatch.setattr(main.settings.agent, "rag_auto_inject", True)
    asyncio.run(main.warm_for_talk())
    assert sorted(warmed) == sorted(["voix", "mémoire"] + (["chat:desktop"] if chat else []))


def test_une_panne_n_empeche_pas_le_reste(warmed, monkeypatch):
    async def down(engine):
        raise OSError("PC éteint")

    monkeypatch.setattr(llm, "warmup", down)
    monkeypatch.setattr(main.router, "mode", Mode.AUTO)
    asyncio.run(main.warm_for_talk())
    assert "voix" in warmed and "mémoire" in warmed


def test_le_journal_dit_quelle_partie_a_echoue(warmed, monkeypatch, caplog):
    async def down(engine):
        raise OSError("PC éteint")

    monkeypatch.setattr(llm, "warmup", down)
    monkeypatch.setattr(main.router, "mode", Mode.AUTO)
    with caplog.at_level("INFO", logger="nova"):
        asyncio.run(main.warm_for_talk())
    lines = [r.getMessage() for r in caplog.records if "Préchauffage" in r.getMessage()]
    assert lines == ["Préchauffage de la conversation vocale, modèle de chat : PC éteint"]
