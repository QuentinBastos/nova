"""Un nœud qui ne renvoie jamais les en-têtes de /api/chat (chargement du modèle bloqué) ne laisse plus le tour
« réfléchir » sans fin : passé le délai du premier jeton, c'est une EngineError (bascule ou message)."""

import asyncio

import httpx
import pytest

from backend import llm


def test_entetes_jamais_recues(monkeypatch):
    async def never(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(3600)
        return httpx.Response(200)

    async def run() -> None:
        monkeypatch.setattr(llm, "_client", httpx.AsyncClient(transport=httpx.MockTransport(never)))
        engine = llm.Engine("desktop", "PC", "http://pc.test:11434", "m", 4096)
        with pytest.raises(llm.EngineError, match="ne répond pas"):
            async for _ in llm.stream_chat(engine, [{"role": "user", "content": "x"}], first_token_timeout_s=0.2):
                pass

    asyncio.run(asyncio.wait_for(run(), 5))


def test_flux_normal_inchange(monkeypatch):
    async def ok(request: httpx.Request) -> httpx.Response:
        body = b'{"message":{"content":"Salut"},"done":false}\n{"message":{"content":""},"done":true,"eval_count":2,"eval_duration":1000000}\n'
        return httpx.Response(200, content=body)

    async def run() -> list[str]:
        monkeypatch.setattr(llm, "_client", httpx.AsyncClient(transport=httpx.MockTransport(ok)))
        engine = llm.Engine("desktop", "PC", "http://pc.test:11434", "m", 4096)
        return [c.content async for c in llm.stream_chat(engine, [{"role": "user", "content": "x"}],
                                                          first_token_timeout_s=0.5)]

    assert "".join(asyncio.run(run())) == "Salut"
