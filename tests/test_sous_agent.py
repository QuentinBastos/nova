"""Sous-agent de l'IA locale (outil « explore ») : il lit à part, dans son propre contexte, et l'assistante n'en reçoit
que la conclusion. Il ne fait que lire, quel que soit le mode de permission."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import explore, oskit
from backend.agent import Agent
from backend.config import settings
from backend.llm import ChatChunk, EngineError
from backend.memory import MemoryStore
from backend.router import Mode, Router, StreamEvent
from mcp_servers.registry import REGISTRY


async def _noop(*_a, **_k):
    return None


def appel(nom, **args):
    return {"function": {"name": nom, "arguments": args}}


@pytest.fixture
def banc(tmp_path, monkeypatch):
    s = settings.model_copy(deep=True)
    s.agent.rag_auto_inject = False
    demandes: list[tuple] = []

    async def ask(nom, args, raison, **_k):
        demandes.append((nom, args, raison))
        return SimpleNamespace(approved=False, always_session=False)

    memory = MemoryStore(tmp_path / "m.sqlite3", tmp_path, "http://127.0.0.1:1", "x")
    agent = Agent(s, Router(s, _noop), memory, SimpleNamespace(broadcast=_noop, ask=ask))
    agent.permission_mode = "auto"
    moteur = SimpleNamespace(label="PC", model="m", key="desktop", num_ctx=16384)
    b = SimpleNamespace(agent=agent, memory=memory, envois=[], demandes=demandes, principal=[], sous=[],
                        etapes=[], dossier=tmp_path)

    async def route(_mode):
        return SimpleNamespace(engines=[moteur], local_offline=False, desktop_offline=False)

    async def stream(_route, messages, tools, **_k):
        """L'assistante délègue puis répond ; le sous-agent suit `b.etapes` (texte, ou liste d'appels)."""
        yield StreamEvent("engine", engine=moteur)
        copie = json.loads(json.dumps(messages))
        if messages[0]["content"].startswith("Tu es un sous-agent"):
            b.sous.append((copie, [t["function"]["name"] for t in tools]))
            etape = b.etapes.pop(0) if len(b.etapes) > 1 else b.etapes[0]
            if isinstance(etape, Exception):
                raise etape
        else:
            b.principal.append((copie, [t["function"]["name"] for t in tools]))
            etape = [appel("explore", task="Trouve le mot de passe Wi-Fi des invités dans notes.txt")] \
                if len(b.principal) == 1 else "Voilà."
        chunk = ChatChunk(content=etape, done=True) if isinstance(etape, str) else ChatChunk(tool_calls=etape, done=True)
        yield StreamEvent("chunk", engine=moteur, chunk=chunk)

    monkeypatch.setattr(agent.router, "route", route)
    monkeypatch.setattr(agent.router, "stream", stream)

    async def envoi(ev):
        b.envois.append(ev)

    def tour(etapes):
        b.etapes = list(etapes)
        b.cid = memory.create_conversation("Essai")
        asyncio.run(agent.handle("Cherche", b.cid, Mode.PC_FIXE, envoi))
        return next(m["content"] for m in b.principal[1][0] if m["role"] == "tool")
    b.tour = tour
    return b


def test_seule_la_conclusion_revient(banc):
    fichier = banc.dossier / "notes.txt"
    fichier.write_text("LIGNE SECRÈTE À NE PAS RECOPIER\nLe Wi-Fi des invités est au dos de la box.\n", encoding="utf-8")
    rendu = banc.tour([[appel("files_read_document", path=str(fichier))], "Au dos de la box (notes.txt, ligne 2)."])
    assert rendu == "Conclusion du sous-agent (1 lecture) :\nAu dos de la box (notes.txt, ligne 2)."
    # Le sous-agent ne voit que sa consigne, l'assistante que sa conclusion.
    premiers = banc.sous[0][0]
    assert [m["role"] for m in premiers] == ["system", "user"] and premiers[1]["content"].startswith("Trouve le mot de passe")
    assert "LIGNE SECRÈTE" in banc.sous[1][0][-1]["content"]
    assert "LIGNE SECRÈTE" not in json.dumps(banc.principal, ensure_ascii=False)
    assert banc.memory.messages(banc.cid)[-1]["content"] == "Voilà."


def test_une_seule_ligne_a_l_ecran(banc):
    banc.tour([[appel("files_list", directory=str(banc.dossier))], [appel("memory_search", query="box")], "Rien."])
    cartes = [e for e in banc.envois if e["type"] == "tool"]
    assert {e["name"] for e in cartes} == {"explore"}
    assert [e["state"] for e in cartes] == ["running", "progress", "progress", "done"]
    assert cartes[0]["args"]["task"].startswith("Trouve") and cartes[2]["text"] == "fouille sa mémoire · box (2)"
    assert cartes[-1]["preview"].endswith("Rien.")


def test_ses_outils_ne_font_que_lire(banc):
    banc.tour(["Fini."])
    outils = banc.sous[0][1]
    assert outils == [n for n in explore.TOOLS if n in REGISTRY] and len(outils) == len(explore.TOOLS)
    assert "explore" not in outils and "explore" in banc.principal[0][1]
    assert all(REGISTRY[n].risk == "read" for n in outils if n != "run_shell")


@pytest.mark.parametrize("mode", ["ask", "auto", "unrestricted"])
def test_rien_n_est_ecrit_quel_que_soit_le_mode(banc, mode):
    """Refusé d'office, sans même demander : ni commande, ni outil d'écriture, ni coffre, ni sous-sous-agent."""
    banc.agent.permission_mode = mode
    cible = banc.dossier / "garde.txt"
    cible.write_text("là", encoding="utf-8")
    rendu = banc.tour([[appel("run_shell", command=f"rm {cible}"), appel("run_shell", command=f"echo x > {cible}"),
                        appel("memory_write", path="x.md", content="x"), appel("files_trash", paths=[str(cible)]),
                        appel("bitwarden_list"), appel("explore", task="encore"),
                        appel("delegate_to_claude_code", task="x", project_path="~")], "Refusé."])
    assert "(0 lecture)" in rendu and cible.read_text(encoding="utf-8") == "là" and not banc.demandes
    refus = [m["content"] for m in banc.sous[1][0] if m["role"] == "tool"]
    assert len(refus) == 7 and all('"error"' in r and ("lire" in r or "Outil inconnu" in r) for r in refus)


@pytest.mark.parametrize("commande", [
    "sort {f} -o {f}", "sort -ro {f} {f}", "uniq {f} {f}2", "sed -n 'w {f}' {f}", "tree -o {f}", "less -o {f} {f}",
    "cd {d} && sort garde.txt -o garde.txt", "cat {f} | tee {f}2", "cat {f} | uniq - {f}", "uniq {d}/*.txt",
    "uniq {d}/{{garde,autre}}.txt", "uniq -- {f} {f}2",
])
def test_ecriture_deguisee_refusee(banc, commande):
    """Le bac à sable du Mac laisse écrire dans les dossiers temporaires : le sous-agent ne compte pas dessus."""
    cible = banc.dossier / "garde.txt"
    cible.write_text("b\na\n", encoding="utf-8")
    banc.tour([[appel("run_shell", command=commande.format(f=cible, d=banc.dossier))], "Refusé."])
    assert "refusée" in banc.sous[1][0][-1]["content"]
    assert cible.read_text(encoding="utf-8") == "b\na\n" and [p.name for p in banc.dossier.glob("garde*")] == ["garde.txt"]


@pytest.mark.parametrize("args", [{"command": "git log -5", "cwd": ["~"]}, {"command": "cd /tmp && ls", "cwd": 5},
                                  {"command": 3}, {}])
def test_arguments_de_travers(banc, args):
    banc.tour([[appel("run_shell", **args)], "Fini."])
    assert "Arguments invalides" in banc.sous[1][0][-1]["content"]
    assert banc.memory.messages(banc.cid)[-1]["content"] == "Voilà."


def test_outils_retires_de_la_configuration(banc):
    banc.agent.s.agent.local_tools = [n for n in banc.agent.s.agent.local_tools
                                      if n not in {"web_search", "run_shell", "files_search"}]
    banc.tour([[appel("web_search", query="x"), appel("run_shell", command="ls")], "Fini."])
    assert banc.sous[0][1] == ["files_read_document", "memory_search", "memory_read", "note_search", "note_read"]
    assert all("Outil inconnu" in m["content"] for m in banc.sous[1][0] if m["role"] == "tool")


def test_message_ajoute_en_route(banc):
    """« C'est dans tel dossier » écrit pendant qu'il cherche : il conclut, et l'assistante lit le message."""
    async def ecrit(_ev):
        if _ev["type"] == "tool" and _ev["state"] == "progress" and not banc.envois:
            banc.envois.append(_ev)
            await banc.agent.add_to_turn(banc.cid, "add-00000001", "C'est dans ~/boutique")
    banc.etapes = [[appel("files_list", directory=str(banc.dossier))], "Pas trouvé."]
    banc.cid = banc.memory.create_conversation("Essai")
    asyncio.run(banc.agent.handle("Cherche", banc.cid, Mode.PC_FIXE, ecrit))
    assert len(banc.sous) == 2 and banc.sous[1][1] == [] and banc.sous[1][0][-1]["content"] == explore.CLOSE
    assert "C'est dans ~/boutique" in [m["content"] for m in banc.principal[1][0] if m["role"] == "user"]


def test_moteur_qui_reprend_et_attente(banc, monkeypatch):
    """Le PC est pris : c'est dit, et l'autre moteur garde la main ensuite au lieu de retenter le PC à chaque lecture."""
    pc, mac = (SimpleNamespace(label=n, key=k, model="m", num_ctx=16384) for n, k in (("PC", "desktop"), ("Mac", "mac")))
    route = SimpleNamespace(engines=[pc, mac])
    dits, ordres = [], []

    async def stream(r, *_a, **_k):
        ordres.append([e.key for e in r.engines])
        if r.engines[0] is pc:
            yield StreamEvent("waiting", engine=pc)
            yield StreamEvent("fallback", engine=mac, previous=pc, reason="occupé")
        yield StreamEvent("engine", engine=mac)
        yield StreamEvent("chunk", engine=mac, chunk=ChatChunk(content="Oui.", done=True))

    async def say(texte):
        dits.append(texte)
    monkeypatch.setattr(banc.agent.router, "stream", stream)

    async def essai():
        for _ in range(2):
            assert await banc.agent._explore_step(route, [], [], say) == ("Oui.", [])
    asyncio.run(essai())
    assert ordres == [["desktop", "mac"], ["mac", "desktop"]]
    assert dits == ["attend que PC ait fini ailleurs", "continue avec Mac", "reprend sa recherche"]


@pytest.mark.skipif(oskit.IS_WIN, reason="chaque commande est validée sous Windows, donc refusée ici")
def test_commande_de_lecture(banc):
    """Un fichier du dépôt : sous Linux, le bac à sable montre un /tmp vide aux commandes."""
    source = Path(explore.__file__)
    banc.tour([[appel("run_shell", command=f"grep -n MAX_STEPS {source.name}", cwd=str(source.parent))], "Trouvé."])
    assert "MAX_STEPS = " in banc.sous[1][0][-1]["content"] and not banc.demandes


@pytest.mark.skipif(oskit.IS_WIN, reason="chaque commande est validée sous Windows, donc refusée ici")
def test_en_demander_la_commande_est_validee(banc):
    """Le mode Demander vaut aussi pour lui."""
    banc.agent.permission_mode = "ask"
    banc.tour([[appel("run_shell", command="ls")], "Refusé."])
    assert [d[0] for d in banc.demandes] == ["run_shell"]


def test_tourne_en_rond_puis_conclut(banc):
    banc.tour([[appel("files_list", directory=str(banc.dossier))]] * 3 + ["Rien trouvé."])
    dernier, outils = banc.sous[-1]
    assert len(banc.sous) == 4 and outils == [] and dernier[-1]["content"] == explore.CLOSE


def test_trop_de_lectures(banc, monkeypatch):
    monkeypatch.setattr(explore, "MAX_STEPS", 3)
    etapes = [[appel("files_list", directory=str(banc.dossier), limit=i)] for i in (1, 2, 3)]
    assert "3 lectures" in banc.tour([*etapes, "Voici ce que j'ai."])


@pytest.mark.parametrize("etapes", [[""], [EngineError("moteur éteint")]])
def test_echec_rendu_a_l_assistante(banc, monkeypatch, etapes):
    monkeypatch.setattr(asyncio, "sleep", _noop)
    assert "fais la recherche toi-même" in json.loads(banc.tour(etapes))["error"]
    assert banc.memory.messages(banc.cid)[-1]["content"] == "Voilà."
    assert [e for e in banc.envois if e["type"] == "tool"][-1]["state"] == "done"


def test_longue_lecture_tient_dans_sa_place(banc):
    for i in range(6):
        (banc.dossier / f"{i}.txt").write_text(f"fichier {i} " + "mot " * 8000, encoding="utf-8")
    banc.tour([[appel("files_read_document", path=str(banc.dossier / f"{i}.txt"))] for i in range(6)] + ["Lu."])
    assert all(sum(len(m["content"]) // 3 for m in messages) < 16384 for messages, _ in banc.sous)
    assert all(m[1]["content"].startswith("Trouve") for m, _ in banc.sous)   # sa consigne reste toujours


def test_mauvais_appel_et_outil_retire(banc):
    async def essai():
        return await banc.agent._explore({"task": ""}, None, {}, "m", _noop)
    assert "Arguments invalides" in asyncio.run(essai())
    banc.agent.s.agent.local_tools = ["memory_search"]
    assert [t["function"]["name"] for t in banc.agent.tools()][:1] == ["memory_search"]


def test_travaille_dans_la_copie(banc, monkeypatch):
    """Conversation avec sa copie de travail : ses chemins y sont traduits, et sa consigne le dit."""
    from backend import agent as agent_mod
    copie = {"path": str(banc.dossier)}
    monkeypatch.setattr(agent_mod.worktrees, "note", lambda _wt: "TU ES DANS LA COPIE")
    vus = []

    def dans(wt, nom, args):
        vus.append((wt, nom))
        return {**args, "directory": str(banc.dossier)}
    monkeypatch.setattr(agent_mod, "_in_copy", dans)
    monkeypatch.setattr(banc.agent, "_copy_in", lambda _cid: copie)
    banc.tour([[appel("files_list", directory="/ailleurs")], "Fini."])
    assert "TU ES DANS LA COPIE" in banc.sous[0][0][0]["content"] and vus == [(copie, "files_list")]


@pytest.mark.skipif(oskit.IS_WIN or getattr(__import__("os"), "geteuid", lambda: 0)() == 0, reason="droits POSIX")
@pytest.mark.parametrize("commande", ["cd {d}/ferme/dedans && ls", "git -C {d}/ferme/dedans log"])
def test_dossier_interdit(banc, commande):
    """Une commande dans un dossier fermé est rendue en erreur au sous-agent ; la réponse va au bout."""
    ferme = banc.dossier / "ferme"
    (ferme / "dedans").mkdir(parents=True)
    ferme.chmod(0)
    try:
        banc.tour([[appel("run_shell", command=commande.format(d=banc.dossier))], "Fini."])
    finally:
        ferme.chmod(0o755)
    assert '"error"' in banc.sous[1][0][-1]["content"]
    assert banc.memory.messages(banc.cid)[-1]["content"] == "Voilà."
