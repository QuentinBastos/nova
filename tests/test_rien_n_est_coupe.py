"""Une consigne claire va au bout : commande longue, demande d'accord sans réponse immédiate, modèle local qui
s'emballe, écran éteint, lectures d'un audit de sécurité qui n'attendent pas d'accord."""

import asyncio
import json
import os
import stat
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from backend import agent as agent_mod
from backend import events, oskit
from backend.agent import Agent, ConfirmBroker
from backend.config import AgentCfg, SecurityCfg, settings
from backend.llm import ChatChunk, EngineError, EngineStalled
from backend.router import StreamEvent
from mcp_servers import claude_delegate, macos_tools
from mcp_servers.macos_tools import _shell_reason, classify_shell
from mcp_servers.registry import REGISTRY


@pytest.fixture
def macos(monkeypatch):
    monkeypatch.setattr(oskit, "OS", "macos")
    monkeypatch.setattr(oskit, "IS_MAC", True)
    monkeypatch.setattr(oskit, "IS_LINUX", False)
    monkeypatch.setattr(oskit, "IS_WIN", False)
    monkeypatch.setattr(oskit, "shell_sandbox", lambda: ("sandbox-exec", ""))


# ---------------------------------------------------------------- lectures d'un audit : libres
@pytest.mark.parametrize("cmd", [
    "grep -rnE 'password|secret' . --include='*.ts' | head -50", 'grep -rnE "api_key|token" src', "rg -n '=>' src",
    "grep -rn '<script>' public", "grep -rn 'a;b' src && echo ok", "git grep -nE 'eval|exec'",
    "git log --format='%h|%s' -5", r"grep -rn 'eval(' src | grep -v \;"])
def test_lectures_d_audit_sans_accord(macos, cmd):
    assert classify_shell(cmd) is None
    assert classify_shell(cmd, sandboxed=False) is None


@pytest.mark.parametrize("cmd", [
    "grep 'a|b' f; rm -rf x", "grep 'a|b' f | xargs rm", "echo 'a' > f", "grep 'x' f >'a|b'", 'grep "a|b" f & rm x',
    "ls # '\nrm -rf x #'", "ls # ' ; ls\nrm -rf x '", 'ls "${x:-\'}"; rm -rf y; echo "\'"', "grep 'a\nrm -rf x\n' f",
    "ls \\\nrm", "ls 'a' ; rm 'b'", r"ls \'; rm -rf x; echo \'", r'ls "\"; ls" ; rm x', "grep 'a|b",
    "git grep -Orm x", "git grep -nO x", "git grep --open-files-in-pager=rm x", "git grep --open x",
    "git grep --textconv x", "find . -name 'a|b' -delete"])
def test_ecritures_cachees_par_des_guillemets_validees(macos, cmd):
    assert classify_shell(cmd) is not None
    assert classify_shell(cmd, sandboxed=False) is not None


def test_cd_en_tete_suivi(macos, tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "mon site").mkdir()

    def reason(command):
        return _shell_reason({"command": command, "cwd": str(tmp_path)})

    assert reason("cd src && grep -rn 'cors|csrf' .") is None
    assert reason("cd 'mon site' && ls") is None
    for command in ("cd src && rm -rf x", "cd absent && ls", "cd src; ls", "cd - && ls", "cd $HOME && ls", "cd src && cd .. && ls",
                    "cd src || rm x", "cd src &&"):
        assert reason(command) is not None, command


@pytest.mark.skipif(sys.platform == "win32", reason="PowerShell : tout est validé")
def test_cd_vers_un_depot_piege_valide(macos, tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path / "piege")], check=True)
    subprocess.run(["git", "-C", str(tmp_path / "piege"), "config", "core.fsmonitor", "touch pwned"], check=True)
    assert _shell_reason({"command": "cd piege && git status", "cwd": str(tmp_path)})


# ---------------------------------------------------------------- commandes longues
def _shell(command, tmp_path, **kw):
    return asyncio.run(macos_tools.run_shell(command, str(tmp_path), **kw))


@pytest.mark.skipif(sys.platform == "win32", reason="shell POSIX")
def test_commande_longue_va_au_bout_sauf_duree_demandee(tmp_path, monkeypatch):
    monkeypatch.setattr(macos_tools, "classify_shell", lambda *_a, **_k: "test")
    assert SecurityCfg().shell_timeout_s >= 3600
    cut = _shell("echo debut; sleep 30", tmp_path, max_seconds=1)
    assert "1 s" in cut["error"] and "debut" in cut["output"]   # ce qui est déjà écrit n'est pas perdu
    assert _shell("sleep 1.2; echo fini", tmp_path)["output"].strip() == "fini"


def _fake_claude(tmp_path, monkeypatch, body):
    script = tmp_path / "claude"
    script.write_text(f"#!{sys.executable}\nimport json, os, sys, time\n{body}\n", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(claude_delegate, "_claude_binary", lambda: str(script))
    monkeypatch.setattr(settings.claude, "config_dir", "")

    async def on_event(_ev):
        return None

    return lambda: claude_delegate.run_claude(str(tmp_path), "tâche", on_event=on_event)


@pytest.mark.skipif(os.name != "posix", reason="fausse CLI exécutable")
def test_claude_a_le_temps_pour_ses_commandes(tmp_path, monkeypatch):
    for name in ("BASH_DEFAULT_TIMEOUT_MS", "BASH_MAX_TIMEOUT_MS"):
        monkeypatch.delenv(name, raising=False)
    run = _fake_claude(tmp_path, monkeypatch, "r = os.environ['BASH_DEFAULT_TIMEOUT_MS'] + ' ' + os.environ['BASH_MAX_TIMEOUT_MS']\n"
                       "print(json.dumps({'type': 'result', 'result': r}), flush=True)")
    default, longest = map(int, asyncio.run(run())["result"].split())
    assert default >= 1_800_000 and longest < settings.claude.timeout_s * 1000


@pytest.mark.skipif(os.name != "posix", reason="fausse CLI exécutable")
def test_claude_pas_coupe_pendant_qu_il_attend_ton_accord(tmp_path, monkeypatch):
    monkeypatch.setattr(settings.claude, "timeout_s", 1)
    run = _fake_claude(tmp_path, monkeypatch,
                       "time.sleep(2.5)\nprint(json.dumps({'type': 'result', 'result': 'ok'}), flush=True)")

    async def with_request():
        token = events.current_conversation.set("c-attente")
        broker = ConfirmBroker(lambda _ev: asyncio.sleep(0), timeout_s=60)
        ask = asyncio.create_task(broker.ask("Bash", {}, "accord"))
        try:
            result = await run()
        finally:
            broker.deny_all()
            await ask
            events.current_conversation.reset(token)
        assert events.waiting_for_user["c-attente"] == 0
        return result

    assert asyncio.run(with_request())["ok"]
    assert "signe de vie" in asyncio.run(run())["error"]   # sans demande ouverte, le silence compte


@pytest.mark.skipif(os.name != "posix", reason="fausse CLI exécutable")
def test_claude_qui_a_repondu_ne_bloque_pas_nova(tmp_path, monkeypatch):
    """Réponse rendue, programme resté ouvert (réveil programmé, serveur MCP) : la réponse arrive quand même. Tant
    qu'une tâche de fond tourne, on l'attend."""
    monkeypatch.setattr(claude_delegate, "FINISHED_GRACE_S", 0.5)
    say = "def say(**d): print(json.dumps(d), flush=True)\n"
    run = _fake_claude(tmp_path, monkeypatch, say + "say(type='result', result=' '.join(sys.argv))\ntime.sleep(60)")
    started = time.monotonic()
    result = asyncio.run(run())
    assert result["ok"] and time.monotonic() - started < 20
    assert "--disallowedTools ScheduleWakeup,CronCreate" in result["result"]

    run = _fake_claude(tmp_path, monkeypatch, say + (
        "say(type='system', subtype='task_started', task_id='t1')\nsay(type='result', result='en attente')\n"
        "time.sleep(2)\nsay(type='system', subtype='task_notification', task_id='t1', status='completed')\n"
        "say(type='result', result='rapport')\ntime.sleep(60)"))
    result = asyncio.run(run())
    assert result["ok"] and result["result"] == "rapport"


def test_progression_de_claude_delegue_visible(tmp_path, monkeypatch):
    """« passe la main à Claude » restait figé tout le long : sa progression s'affiche."""
    seen = []

    async def fake_run(_path, _task, *, on_event, **_kw):
        await on_event({"kind": "tool", "text": "Bash · npm audit"})
        return {"ok": True}

    async def sink(ev):
        seen.append(ev)

    monkeypatch.setattr(claude_delegate, "run_claude", fake_run)

    async def main():
        token = events.progress_sink.set(sink)
        try:
            await claude_delegate.delegate_to_claude_code(str(tmp_path), "audit")
        finally:
            events.progress_sink.reset(token)

    asyncio.run(main())
    assert seen == [{"type": "tool", "name": "delegate_to_claude_code", "state": "progress", "text": "Bash · npm audit"}]


# ---------------------------------------------------------------- demandes d'accord
def test_demande_d_accord_attend_des_heures():
    assert SecurityCfg().confirm_timeout_s >= 8 * 3600
    assert settings.security.confirm_timeout_s >= 8 * 3600   # config.yaml aussi


def test_saisie_d_un_serveur_garde_un_delai_court():
    seen = []

    async def collect(event):
        seen.append(event)

    async def run():
        broker = ConfirmBroker(collect, timeout_s=43200)
        task = asyncio.create_task(broker.ask_input("coffre", "Mot de passe", {}))
        await asyncio.sleep(0.01)
        left = broker.pending_requests()[0]["timeout_s"]
        broker.deny_all()
        await task
        return left

    assert asyncio.run(run()) <= 600 and seen[0]["timeout_s"] == 600


def test_rappel_en_notification_seulement_sans_reponse(monkeypatch):
    from backend import alerts, main

    sent = []

    async def notify(*args):
        sent.append(args)

    monkeypatch.setattr(alerts, "notify_now", notify)
    monkeypatch.setattr(main, "CONFIRM_REMINDER_S", 0.05)

    async def run():
        for answered in (True, False):
            broker = ConfirmBroker(lambda _ev: asyncio.sleep(0), timeout_s=5)
            monkeypatch.setattr(main, "broker", broker)
            broker.listeners.append(main._remind_confirm)
            task = asyncio.create_task(broker.ask("run_shell", {}, "npm install", conversation_id="c1"))
            await asyncio.sleep(0.01)
            if answered:
                broker.deny_all()
            await asyncio.sleep(0.15)
            broker.deny_all()
            await task

    asyncio.run(run())
    assert len(sent) == 1 and "npm install" in sent[0][1] and sent[0][2] == "/?c=c1"


# ---------------------------------------------------------------- modèle local qui s'emballe
def _turn(steps, monkeypatch, hint=""):
    engine = SimpleNamespace(label="Mac", model="m", key="mac", num_ctx=16384)
    sent, saved, patience = [], [], []

    async def stream(_route, _messages, _tools, **kw):
        patience.append(kw.get("patience", 1))
        yield StreamEvent("engine", engine=engine)
        step = steps.pop(0)
        if isinstance(step, Exception):
            yield StreamEvent("chunk", engine=engine, chunk=ChatChunk(content="début perdu"))
            raise step
        yield StreamEvent("chunk", engine=engine, chunk=ChatChunk(content=step[0], tool_calls=step[1], done=True))

    async def context(*_a, **_k):
        return [{"role": "user", "content": "q"}]

    async def execute(*_a, **_k):
        return json.dumps({"exit_code": 0})

    async def send(ev):
        sent.append(ev)

    async def finish(content, *_a, **_k):
        saved.append(content)

    async def memory_hint():
        return hint

    async def no_wait(_s):
        return None

    monkeypatch.setattr(agent_mod, "_memory_hint", memory_hint)
    monkeypatch.setattr(agent_mod.asyncio, "sleep", no_wait)
    fake = SimpleNamespace(_context=context, tools=lambda: [], s=SimpleNamespace(agent=AgentCfg()), permission_mode="auto",
                           confirm_critical_external=True, _session_allowed={}, router=SimpleNamespace(stream=stream),
                           _execute_tool=execute, _added={}, _copy_in=lambda _cid: None, _take_added=lambda _cid: [])
    asyncio.run(Agent._run_llm(fake, "x", "cid", "m1", SimpleNamespace(engines=[engine]), send, finish))
    return saved[0], sent, patience


_CALL = ("", [{"function": {"name": "run_shell", "arguments": {"command": "ls"}}}])


def test_moteur_muet_l_etape_est_relancee(monkeypatch):
    text, sent, patience = _turn([_CALL, EngineStalled("muet"), ("Fini.", [])], monkeypatch)
    assert text == "Fini." and patience == [1, 1, 2]
    assert [e["from"] == e["to"] == "Mac" for e in sent if e["type"] == "fallback"] == [True]


def test_ollama_plante_apres_des_commandes_l_etape_est_relancee(monkeypatch):
    assert _turn([_CALL, EngineError("injoignable"), ("Fini.", [])], monkeypatch)[0] == "Fini."


def test_moteur_eteint_dit_tout_de_suite(monkeypatch):
    text, _, patience = _turn([EngineError("injoignable")], monkeypatch)
    assert "Aucun moteur" in text and len(patience) == 1


def test_moteur_toujours_muet_garde_le_travail_et_dit_pourquoi(monkeypatch):
    text, _, patience = _turn([_CALL, *[EngineStalled("muet")] * 3], monkeypatch, hint="\n\nMémoire pleine.")
    assert len(patience) == 4
    assert "1 commande)" in text and "continue" in text and "Mémoire pleine" in text


def test_conseil_memoire(monkeypatch):
    from backend import apps_memory

    data = {"total_gb": 16, "swap_gb": 13.7, "apps": [{"name": "Ollama", "gb": 7.6, "protected": "non"},
                                                        {"name": "Émulateur Android", "gb": 4.1, "protected": None}]}

    async def usage(*_a, **_k):
        return data

    monkeypatch.setattr(apps_memory, "usage", usage)
    text = asyncio.run(agent_mod._memory_hint())
    assert "Émulateur Android (4,1 Go)" in text and "Ollama" not in text
    data["swap_gb"] = 1
    assert asyncio.run(agent_mod._memory_hint()) == ""


def test_seul_moteur_plus_patient(monkeypatch):
    from backend import llm
    from backend.router import Route, Router

    waits = []

    async def stream_chat(engine, _messages, _tools, *, first_token_timeout_s, idle_timeout_s):
        waits.append((engine.key, first_token_timeout_s))
        raise EngineStalled("muet")
        yield

    monkeypatch.setattr(llm, "stream_chat", stream_chat)
    router = Router(settings, lambda _ev: asyncio.sleep(0))
    engines = [llm.Engine(k, k, "http://x", "m", 4096) for k in ("desktop", "mac")]

    async def run():
        with pytest.raises(EngineError) as err:
            async for _ in router.stream(Route(engines), [], None):
                pass
        assert err.value.stalled

    asyncio.run(run())
    base = settings.router.first_token_timeout_s
    assert waits == [("desktop", base), ("mac", base * 3)]


# ---------------------------------------------------------------- écran éteint pendant la tâche
@pytest.mark.parametrize(("spoken", "survives"), [(False, True), (True, False)])
def test_tour_survit_a_la_deconnexion(monkeypatch, spoken, survives):
    from backend import main

    done = []

    async def handle(*_a, **_k):
        await asyncio.sleep(0.2)
        done.append(True)

    monkeypatch.setattr(main.agent, "handle", handle)
    monkeypatch.setattr(main, "_still_authorized", lambda *_a, **_k: True)
    monkeypatch.setattr(main, "_device_of", lambda _r: "")
    monkeypatch.setattr(main, "_refuse_while_updating", lambda: None)

    async def gone():
        return True

    async def run():
        resp = await main.chat_sse(main.ChatBody(text="teste la sécurité de mon site", spoken=spoken),
                                   SimpleNamespace(is_disconnected=gone))
        async for _ in resp.body_iterator:
            pass
        await asyncio.sleep(0.4)

    asyncio.run(run())
    assert bool(done) is survives


@pytest.mark.parametrize(("event", "label"), [
    ({"type": "tool", "state": "progress", "name": "run_shell", "text": "Commande en cours"}, "Commande en cours"),
    ({"type": "tool", "state": "progress", "name": "claude", "text": "lit"}, "Claude : lit"),
    ({"type": "fallback", "from": "Mac", "to": "Mac"}, "Mac reprend l'étape"),
    ({"type": "fallback", "from": "PC", "to": "Mac"}, "Bascule vers Mac")])
def test_barre_d_etat_dit_qui_travaille(event, label):
    seen = []

    async def set_activity(_cid, fields):
        seen.append(fields["label"])

    asyncio.run(Agent._track(SimpleNamespace(activity={}, _set_activity=set_activity), "c", event, 0))
    assert seen == [label]


def test_run_shell_montre_la_duree_maximale_au_modele():
    schema = REGISTRY["run_shell"].openai_schema()["function"]["parameters"]
    assert "max_seconds" in schema["properties"] and "max_seconds" not in schema.get("required", [])
