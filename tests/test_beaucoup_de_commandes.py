"""Nova enchaîne beaucoup de commandes sans se bloquer : pas d'arrêt sec, contexte qui tient, vraies boucles
arrêtées avec un bilan, IA de code jamais coupée seulement parce que sa tâche est longue."""

import asyncio
import json
import os
import stat
import sys
from types import SimpleNamespace

import pytest

from backend.agent import _DROPPED, Agent, _message_tokens, fit_tool_context
from backend.config import AgentCfg, settings
from backend.llm import ChatChunk
from backend.router import StreamEvent


def _call(command: str) -> dict:
    return {"function": {"name": "run_shell", "arguments": {"command": command}}}


def _run(reply, execute, *, max_steps: int | None = None, num_ctx: int = 16384):
    """Lance un tour. `reply(n, tools)` donne (texte, appels) de l'étape n. Rend le texte affiché, le texte gardé et
    les messages vus par le modèle à chaque étape."""
    engine = SimpleNamespace(label="Mac", model="m", key="mac", num_ctx=num_ctx)
    seen: list[list[dict]] = []
    shown: list[str] = []
    saved: list[str] = []

    async def stream(route, messages, tools):
        seen.append([dict(m) for m in messages])
        content, calls = reply(len(seen), tools)
        yield StreamEvent("engine", engine=engine)
        yield StreamEvent("chunk", engine=engine, chunk=ChatChunk(content=content, tool_calls=calls, done=True))

    async def context(*_a, **_k):
        return [{"role": "system", "content": "consigne"}, {"role": "user", "content": "ancienne question"},
                {"role": "assistant", "content": "ancienne réponse"}, {"role": "system", "content": "Contexte : lundi"},
                {"role": "user", "content": "la question"}]

    async def execute_tool(_name, args, *_a, **_k):
        return execute(args["command"])

    async def send(ev):
        if ev.get("type") == "token":
            shown.append(ev["text"])

    async def finish(content, *_a, **_k):
        saved.append(content)

    cfg = AgentCfg() if max_steps is None else AgentCfg(max_steps=max_steps)
    fake = SimpleNamespace(_context=context, tools=lambda: [{"type": "function"}], s=SimpleNamespace(agent=cfg),
                           permission_mode="auto", confirm_critical_external=True, _session_allowed={},
                           router=SimpleNamespace(stream=stream), _execute_tool=execute_tool,
                           _added={}, _copy_in=lambda _cid: None, _take_added=lambda _cid: [])
    asyncio.run(Agent._run_llm(fake, "x", "cid", "m1", SimpleNamespace(engines=[engine]), send, finish))
    assert saved == ["".join(shown)]   # ce qui est gardé est ce qui a été affiché
    return saved[0], seen


def test_cent_commandes_d_affilee_sans_arret():
    done: list[str] = []

    def execute(command):
        done.append(command)
        return json.dumps({"exit_code": 0, "output": command + " x" * 10000})

    text, seen = _run(lambda n, _t: ("", [_call(f"echo {n}")]) if n <= 100 else ("Fini.", []), execute)
    assert len(done) == 100
    assert text == "Fini."
    for messages in seen:
        assert sum(map(_message_tokens, messages)) <= 16384 - 2048
        assert messages[0]["content"] == "consigne"
        assert any(m["content"] == "la question" for m in messages)
    # Le modèle voit toujours le résultat de sa dernière commande.
    assert "echo 100" in seen[-1][-1]["content"]


def test_plafond_finit_par_un_bilan():
    def reply(n, tools):
        return ("", [_call(f"echo {n}")]) if tools else ("Voilà où j'en suis.", [])

    text, seen = _run(reply, lambda c: json.dumps({"output": c}), max_steps=5)
    assert len(seen) == 6
    assert text.startswith("Voilà où j'en suis.") and "continue" in text


def test_zero_sans_plafond():
    text, seen = _run(lambda n, _t: ("", [_call(f"echo {n}")]) if n <= 300 else ("Fini.", []),
                      lambda c: json.dumps({"output": c}), max_steps=0)
    assert text == "Fini." and len(seen) == 301


def test_meme_commande_meme_resultat_previent_puis_arrete():
    ticks = iter(range(1000))
    text, seen = _run(lambda _n, tools: ("", [_call("cat absent")]) if tools else ("Fichier absent.", []),
                      lambda _c: json.dumps({"exit_code": 1, "output": "absent", "seconds": next(ticks) / 100}))
    assert len(seen) == 9
    assert any("change d'approche" in m["content"] for m in seen[3])
    assert text.startswith("Fichier absent.") and "même résultat" in text


def test_attendre_un_resultat_qui_change_n_est_pas_une_boucle():
    ticks = iter(range(1000))
    text, _ = _run(lambda n, _t: ("", [_call("etat")]) if n <= 30 else ("Prêt.", []),
                   lambda _c: json.dumps({"output": f"{next(ticks)} %"}))
    assert text == "Prêt."


def test_contexte_garde_les_appels_avec_leurs_resultats():
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "q"}]
    for n in range(200):
        messages += [{"role": "assistant", "content": "", "tool_calls": [_call(f"echo {n}")]},
                     {"role": "tool", "tool_name": "run_shell", "content": "r" * 3000}]
        fit_tool_context(messages, 4000)
        assert sum(map(_message_tokens, messages)) <= 4000
    assert sum(m["content"] == _DROPPED for m in messages) == 1
    rest = [m for m in messages if m["role"] in {"assistant", "tool"}]
    assert [m["role"] for m in rest] == ["assistant", "tool"] * (len(rest) // 2)


def test_contexte_court_reste_intact():
    messages = [{"role": "user", "content": "q"}, {"role": "assistant", "content": "", "tool_calls": [_call("ls")]},
                {"role": "tool", "tool_name": "run_shell", "content": "r" * 3000}]
    before = json.dumps(messages)
    fit_tool_context(messages, 4000)
    assert json.dumps(messages) == before


# ---------------------------------------------------------------- IA de code (Claude, Gemini, Codex, Antigravity)
_LAST = {
    "claude": {"type": "result", "result": "ok", "session_id": "s", "is_error": False},
    "gemini": {"type": "message", "role": "assistant", "content": "ok"},
    "codex": {"type": "item.completed", "item": {"type": "agent_message", "text": "ok"}},
    "antigravity": {"event": "result", "result": {"status": "SUCCESS", "response": "ok"}},
}


def _delegate(name, tmp_path, monkeypatch, body):
    """Fausse CLI : `body`, puis la dernière ligne d'une session réussie."""
    from mcp_servers import antigravity_delegate, claude_delegate, codex_delegate, gemini_delegate

    script = tmp_path / name
    script.write_text(f"#!{sys.executable}\nimport json, sys, time\n{body}\n"
                      f"print({json.dumps(_LAST[name])!r}, flush=True)\n", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    module, binary, run = {
        "claude": (claude_delegate, "_claude_binary", claude_delegate.run_claude),
        "gemini": (gemini_delegate, "_gemini_binary", gemini_delegate.run_gemini),
        "codex": (codex_delegate, "_codex_binary", codex_delegate.run_codex),
        "antigravity": (antigravity_delegate, "_agy_binary", antigravity_delegate.run_antigravity),
    }[name]
    monkeypatch.setattr(module, binary, lambda: str(script))
    monkeypatch.setattr(settings.claude, "config_dir", "")

    async def on_event(_ev):
        return None

    return asyncio.run(run(str(tmp_path), "tâche", on_event=on_event))


@pytest.mark.skipif(os.name != "posix", reason="fausse CLI exécutable")
@pytest.mark.parametrize("name", list(_LAST))
def test_longue_tache_active_pas_coupee_silence_coupe(name, tmp_path, monkeypatch):
    monkeypatch.setattr(getattr(settings, name), "timeout_s", 2)
    active = "for _ in range(12):\n    print(json.dumps({'type': 'x'}), flush=True); time.sleep(0.3)"
    assert _delegate(name, tmp_path, monkeypatch, active)["ok"]
    muted = _delegate(name, tmp_path, monkeypatch, "time.sleep(60)")
    assert not muted["ok"] and "signe de vie" in muted["error"]
