"""Skills du menu « / » : une recette est donnée entière à l'IA et reste courte dans la conversation ; les skills de
Claude Code viennent de lui, avec leurs descriptions."""

import asyncio
import json
import os
import stat
from types import SimpleNamespace

import pytest

from backend import skills
from backend.agent import Agent
from backend.config import settings
from backend.llm import ChatChunk
from backend.memory import MemoryStore
from backend.router import Mode, Router, StreamEvent
from mcp_servers import claude_delegate


async def _noop(*_a, **_k):
    return None


@pytest.fixture
def memoire(tmp_path):
    m = MemoryStore(tmp_path / "m.sqlite3", tmp_path, "http://127.0.0.1:1", "x")
    skills.save(m, "Relis", "Corrige un texte", "Corrige les fautes, sans changer le ton.")
    return m


@pytest.mark.parametrize("ecrit, recu", [
    ("/relis Bonjour a tous", "Corrige les fautes, sans changer le ton.\n\nBonjour a tous"),
    ("  /Relis  ", "Corrige les fautes, sans changer le ton."),
    ("/relis\nligne 1\nligne 2", "Corrige les fautes, sans changer le ton.\n\nligne 1\nligne 2"),
    ("/mail Paul, demain 9 h", "Écris un mail pour : Paul, demain 9 h. Court."),
    ("/inconnue texte", "/inconnue texte"),
    ("/relis.txt est où ?", "/relis.txt est où ?"),
    ("/relis/a est où ?", "/relis/a est où ?"),
    ("voir /relis", "voir /relis"),
    ("/design:relis x", "/design:relis x"),
])
def test_recette_devient_la_consigne(memoire, ecrit, recu):
    skills.save(memoire, "mail", "", "Écris un mail pour : $ARGUMENTS. Court.")
    assert skills.expand(memoire, ecrit) == recu


def test_noms_et_refus(memoire):
    assert skills.save(memoire, "/Résumé  du matin !", " a\n b ", "x") == "resume-du-matin"
    assert skills.recipes(memoire)["resume-du-matin"]["description"] == "a b"
    for nom, texte, raison in [("compact", "x", "déjà une commande"), ("!!", "x", "nom"), ("ok", "  ", "Écris"),
                               ("relis", "autre", "déjà une recette"), ("ok", "x" * (skills.MAX_TEXT + 1), "longue")]:
        with pytest.raises(skills.SkillError, match=raison):
            skills.save(memoire, nom, "", texte)
    # Renommée : l'ancien nom part, rien n'est en double. Modifiée sans changer de nom : acceptée.
    skills.save(memoire, "relecture", "", "Nouveau", was="relis")
    skills.save(memoire, "relecture", "", "Encore", was="relecture")
    assert set(skills.recipes(memoire)) == {"relecture", "resume-du-matin"}
    assert skills.delete(memoire, "relecture")["text"] == "Encore" and skills.delete(memoire, "relecture") is None


def test_les_commandes_de_nova_sont_reservees():
    """Une commande ajoutée au Studio l'est aussi ici : une recette du même nom ne se lancerait jamais."""
    import re
    from pathlib import Path

    source = (Path(__file__).parents[1] / "livekit_app/components/studio/commands.ts").read_text(encoding="utf-8")
    bloc = source[source.index("export const COMMANDS"):source.index("export interface MenuRow")]
    noms = set(re.findall(r"id: '([a-z]+)'", bloc))
    noms |= {n for liste in re.findall(r"aliases: \[([^\]]*)\]", bloc) for n in re.findall(r"'([a-z]+)'", liste)}
    assert noms and noms <= skills.RESERVED


@pytest.mark.parametrize("mode", [Mode.PC_FIXE, Mode.PRIVE, Mode.CLAUDE])
def test_chaque_ia_recoit_la_recette(memoire, monkeypatch, mode):
    s = settings.model_copy(deep=True)
    s.agent.rag_auto_inject = False
    s.desktop.tailscale_ip = "100.64.0.1"
    s.desktop.private_model = "x"
    agent = Agent(s, Router(s, _noop), memoire, SimpleNamespace(broadcast=_noop, ask=_noop))
    moteur = SimpleNamespace(label="PC", model="m", key="desktop", num_ctx=16384)
    vus = []

    async def route(_mode):
        return SimpleNamespace(engines=[moteur], local_offline=False, desktop_offline=False)

    async def stream(_route, messages, _outils, **_k):
        vus.append(messages[-1]["content"])
        yield StreamEvent("engine", engine=moteur)
        yield StreamEvent("chunk", engine=moteur, chunk=ChatChunk(content="Fait.", done=True))

    async def run_claude(_projet, tache, **_k):
        vus.append(tache)
        return {"ok": True, "result": "Fait."}

    monkeypatch.setattr(agent.router, "route", route)
    monkeypatch.setattr(agent.router, "stream", stream)
    monkeypatch.setattr(claude_delegate, "run_claude", run_claude)
    cid = memoire.create_conversation("Essai")
    asyncio.run(agent.handle("/relis Bonjour a tous", cid, mode, _noop))
    assert vus == ["Corrige les fautes, sans changer le ton.\n\nBonjour a tous"]
    # La conversation garde ce qui a été écrit, une seule fois.
    assert [m["content"] for m in memoire.messages(cid)] == ["/relis Bonjour a tous", "Fait."]


def test_recette_ajoutee_pendant_une_reponse(memoire, monkeypatch):
    s = settings.model_copy(deep=True)
    s.agent.rag_auto_inject = False
    agent = Agent(s, Router(s, _noop), memoire, SimpleNamespace(broadcast=_noop, ask=_noop))
    moteur = SimpleNamespace(label="PC", model="m", key="desktop", num_ctx=16384)
    vus = []
    cid = memoire.create_conversation("Essai")

    async def route(_mode):
        return SimpleNamespace(engines=[moteur], local_offline=False, desktop_offline=False)

    async def stream(_route, messages, _outils, **_k):
        vus.append(messages[-1]["content"])
        if len(vus) == 1:
            await agent.add_to_turn(cid, "add-00000001", "/relis ça aussi")
        yield StreamEvent("engine", engine=moteur)
        yield StreamEvent("chunk", engine=moteur, chunk=ChatChunk(content="Fait.", done=True))

    monkeypatch.setattr(agent.router, "route", route)
    monkeypatch.setattr(agent.router, "stream", stream)
    asyncio.run(agent.handle("Bonjour", cid, Mode.PC_FIXE, _noop))
    assert vus[1] == "Corrige les fautes, sans changer le ton.\n\nça aussi"
    assert "/relis ça aussi" in [m["content"] for m in memoire.messages(cid)]


def _agent(memoire, monkeypatch, recus):
    s = settings.model_copy(deep=True)
    s.agent.rag_auto_inject = False
    s.router.privacy_keep_local = True
    agent = Agent(s, Router(s, _noop), memoire, SimpleNamespace(broadcast=_noop, ask=_noop))
    moteur = SimpleNamespace(label="PC", model="m", key="desktop", num_ctx=16384)

    async def route(_mode):
        return SimpleNamespace(engines=[moteur], local_offline=False, desktop_offline=False)

    async def stream(_route, messages, _outils, **_k):
        recus.append(("local", messages[-1]["content"]))
        yield StreamEvent("engine", engine=moteur)
        yield StreamEvent("chunk", engine=moteur, chunk=ChatChunk(content="Fait.", done=True))

    monkeypatch.setattr(agent.router, "route", route)
    monkeypatch.setattr(agent.router, "stream", stream)
    return agent


@pytest.mark.parametrize("en_route", [False, True])
def test_recette_privee_reste_en_local(memoire, monkeypatch, en_route):
    """« /paie » ne dit rien, sa consigne si : elle ne part pas à Claude, même s'il attendait une réponse."""
    skills.save(memoire, "paie", "", "Voici mon mot de passe et mon IBAN : vérifie ma fiche de paie.")
    recus = []
    agent = _agent(memoire, monkeypatch, recus)
    cid = memoire.create_conversation("Essai")

    async def run_claude(_projet, tache, **_k):
        recus.append(("claude", tache))
        if en_route and len(recus) == 1:
            await agent.add_to_turn(cid, "add-00000001", "/paie")
        return {"ok": True, "result": "Fait."}

    monkeypatch.setattr(claude_delegate, "run_claude", run_claude)
    memoire.set_meta(cid, awaiting_ai="claude")
    asyncio.run(agent.handle("oui" if en_route else "/paie", cid, Mode.AUTO, _noop))
    assert [qui for qui, texte in recus if "IBAN" in texte] == ["local"]


def test_recettes_ajoutees_a_claude_chacune_entiere(memoire, monkeypatch):
    skills.save(memoire, "explique", "", "Explique simplement.")
    recus = []
    agent = _agent(memoire, monkeypatch, recus)
    cid = memoire.create_conversation("Essai")

    async def run_claude(_projet, tache, **_k):
        recus.append(tache)
        if len(recus) == 1:
            for i, texte in enumerate(("merci", "/relis A", "/explique B")):
                await agent.add_to_turn(cid, f"add-0000000{i}", texte)
        return {"ok": True, "result": "Fait."}

    monkeypatch.setattr(claude_delegate, "run_claude", run_claude)
    asyncio.run(agent.handle("Commence", cid, Mode.CLAUDE, _noop))
    assert recus[1] == ("merci\n\nCorrige les fautes, sans changer le ton.\n\nA\n\nExplique simplement.\n\nB")
    assert "merci\n\n/relis A\n\n/explique B" in [m["content"] for m in memoire.messages(cid)]


@pytest.mark.parametrize("ecrit, recu", [
    ("/claude-api migre mon code", "/claude-api migre mon code"),
    ("/claude-code-setup:x va", "/claude-code-setup:x va"),
    ("/design:ux-copy Bouton", "/design:ux-copy Bouton"),
    ("/claude corrige le bug", "corrige le bug"),
    ("/Claude corrige le bug", "corrige le bug"),
    ("/claude: corrige le bug", ": corrige le bug"),
    ("/claude:nom x", "/claude:nom x"),
    ("@claude corrige le bug", "corrige le bug"),
])
def test_skill_de_claude_part_intacte(memoire, monkeypatch, ecrit, recu):
    recus = []
    agent = _agent(memoire, monkeypatch, [])

    async def run_claude(_projet, tache, **_k):
        recus.append(tache)
        return {"ok": True, "result": "Fait."}

    monkeypatch.setattr(claude_delegate, "run_claude", run_claude)
    asyncio.run(agent.handle(ecrit, memoire.create_conversation("x"), Mode.CLAUDE, _noop))
    assert recus == [recu]


@pytest.mark.parametrize("mode", [Mode.AUTO, Mode.PC_FIXE])
@pytest.mark.parametrize("ajout", ["/paie", "vérifie aussi mon IBAN et mon mot de passe"])
def test_ajout_prive_pendant_une_skill_reste_en_local(memoire, monkeypatch, mode, ajout):
    """Seule la skill va à Claude : ce qui est ajouté pendant qu'il travaille suit le cerveau choisi."""
    skills.save(memoire, "paie", "", "Voici mon mot de passe et mon IBAN : vérifie ma fiche de paie.")
    recus = []
    agent = _agent(memoire, monkeypatch, recus)
    cid = memoire.create_conversation("Essai")

    async def run_claude(_projet, tache, **_k):
        recus.append(("claude", tache))
        if len(recus) == 1:
            await agent.add_to_turn(cid, "add-00000001", ajout)
        return {"ok": True, "result": "Fait."}

    monkeypatch.setattr(claude_delegate, "run_claude", run_claude)
    asyncio.run(agent.handle("/pdf rapport", cid, mode, _noop, skill=True))
    assert recus[0] == ("claude", "/pdf rapport")
    assert [qui for qui, texte in recus if "IBAN" in texte] == ["local"]


@pytest.mark.parametrize("mode, part", [(Mode.AUTO, False), (Mode.PC_FIXE, False), (Mode.CLAUDE, True)])
def test_texte_prive_derriere_une_skill(memoire, monkeypatch, mode, part):
    """Une skill et un message privé rendus ensemble au champ, puis renvoyés : rien ne part, sauf si Claude est choisi."""
    recus = []
    agent = _agent(memoire, monkeypatch, recus)
    cid = memoire.create_conversation("Essai")

    async def run_claude(_projet, tache, **_k):
        recus.append(("claude", tache))
        return {"ok": True, "result": "Fait."}

    monkeypatch.setattr(claude_delegate, "run_claude", run_claude)
    asyncio.run(agent.handle("/pdf rapport\n\nvérifie aussi mon IBAN et mon mot de passe", cid, mode, _noop, skill=True))
    assert bool(recus) is part
    if not part:
        assert "rien n'a été envoyé" in memoire.messages(cid)[-1]["content"]


def test_skill_jamais_a_claude_en_prive(memoire, monkeypatch):
    agent = _agent(memoire, monkeypatch, [])
    recus = []

    async def run_claude(_projet, tache, **_k):
        recus.append(tache)
        return {"ok": True, "result": "Fait."}

    async def prive(*_a, **_k):
        recus.append("privé")
        return ""

    monkeypatch.setattr(claude_delegate, "run_claude", run_claude)
    monkeypatch.setattr(agent, "_run_private", prive)
    asyncio.run(agent.handle("/pdf rapport", memoire.create_conversation("x"), Mode.PRIVE, _noop, skill=True))
    assert recus == ["privé"]


@pytest.mark.parametrize("ajouts, attendus", [
    (["merci", "/claude-api migre mon code"], ["merci", "/claude-api migre mon code"]),
    (["/pdf A", "en couleur", "/design:ux-copy B"], ["/pdf A\n\nen couleur", "/design:ux-copy B"]),
])
def test_skill_ajoutee_en_route_part_en_tete(memoire, monkeypatch, ajouts, attendus):
    recus = []
    agent = _agent(memoire, monkeypatch, [])
    cid = memoire.create_conversation("Essai")

    async def run_claude(_projet, tache, **_k):
        recus.append(tache)
        if len(recus) == 1:
            for i, texte in enumerate(ajouts):
                await agent.add_to_turn(cid, f"add-0000000{i}", texte)
        return {"ok": True, "result": "Fait."}

    monkeypatch.setattr(claude_delegate, "run_claude", run_claude)
    asyncio.run(agent.handle("Commence", cid, Mode.CLAUDE, _noop))
    assert recus[1:] == attendus


def test_relais_sans_le_texte_prive_garde_ici(memoire, monkeypatch):
    """« Continuer avec Codex » : la recette privée répondue ici ne part pas, les autres partent avec leur consigne."""
    skills.save(memoire, "paie", "", "Voici mon mot de passe et mon IBAN : vérifie ma fiche de paie.")
    agent = _agent(memoire, monkeypatch, [])
    cid = memoire.create_conversation("Essai")
    for role, texte, moteur in (("user", "/paie", None), ("assistant", "Vu.", "PC"),
                                ("user", "mon mot de passe est abc", None), ("assistant", "Noté.", "PC"),
                                ("user", "/relis le module", None), ("assistant", "Fait.", "Claude Code")):
        memoire.add_message(cid, role, texte, moteur)
    dits = [m["content"] for m in agent.handoff_history(cid) if m["role"] == "user"]
    assert dits == ["Corrige les fautes, sans changer le ton.\n\nle module"]


def test_descriptions_des_skills_de_claude(tmp_path):
    profil, projet, plugin = tmp_path / "profil", tmp_path / "projet", tmp_path / "plugin"

    def fichier(chemin, texte):
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_text(texte, encoding="utf-8")
    fichier(profil / "skills/synced/seau/pdf/SKILL.md", "---\nname: pdf\ndescription: Lire et\n  écrire des PDF\n---\nx")
    fichier(projet / ".claude/skills/deploie/SKILL.md", '---\ndescription: "Met en ligne"\n---\nx')
    fichier(projet / ".claude/commands/teste.md", "# Lance les tests\n")
    fichier(plugin / "skills/ux/SKILL.md", "---\ndescription: Textes d'interface\n---\n")
    fichier(profil / "skills/abime/SKILL.md", "---\ndescription: [\n---\n")
    items = skills.describe(["design:ux", "pdf", "deploie", "teste", "abime", "loop", "sans-fichier", "pdf", "a b"],
                            [{"name": "design", "path": str(plugin)}, {"name": "vide"}], profil, projet)
    assert items == [
        {"name": "abime", "description": ""}, {"name": "deploie", "description": "Met en ligne"},
        {"name": "pdf", "description": "Lire et écrire des PDF"}, {"name": "sans-fichier", "description": ""},
        {"name": "teste", "description": "Lance les tests"},
        {"name": "design:ux", "description": "Textes d'interface"},
    ]


@pytest.mark.skipif(os.name != "posix", reason="faux programme en shell")
@pytest.mark.parametrize("init, attendu", [
    ({"skills": ["pdf"], "plugins": [{"name": "p", "path": "/x"}]}, (["pdf"], [{"name": "p", "path": "/x"}])),
    ({"tools": []}, None),
])
def test_liste_demandee_a_claude_sans_rien_garder(tmp_path, monkeypatch, init, attendu):
    faux = tmp_path / "claude"
    ligne = json.dumps({"type": "system", "subtype": "init", **init})
    faux.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{tmp_path}/args"\necho bruit\necho \'{ligne}\'\n')
    faux.chmod(faux.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(claude_delegate, "_claude_binary", lambda: str(faux))
    assert asyncio.run(claude_delegate.list_skills(tmp_path)) == attendu
    args = (tmp_path / "args").read_text().splitlines()
    assert args[:2] == ["-p", "/context"] and "--no-session-persistence" in args and '{"mcpServers":{}}' in args


def test_adresses(monkeypatch):
    from fastapi.testclient import TestClient

    from backend import devices, main

    jeton = devices.register("Studio de test", "browser")[0]
    client = TestClient(main.app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420",
                        headers={"x-nova-token": jeton})
    avant = main.memory.kv_get(skills.KEY, {})
    lus = []

    async def relire():
        lus.append(1)

    monkeypatch.setattr(main, "_refresh_skills", relire)
    monkeypatch.setattr(main.shutil, "which", lambda *_a, **_k: "/bin/claude")
    try:
        main.memory.kv_set(skills.KEY, {})
        corps = {"name": "Relis", "description": "d", "text": "t"}
        assert client.put("/api/recipes", json=corps, headers={"x-nova-token": ""}).status_code == 403
        assert client.put("/api/recipes", json=corps).json() == {"name": "relis"}
        assert client.put("/api/recipes", json={**corps, "name": "clear"}).status_code == 409
        skills.remember(main.memory, [{"name": "pdf", "description": ""}])
        r = client.get("/api/skills").json()
        assert r["recipes"] == [{"name": "relis", "description": "d", "text": "t"}] and r["claude"][0]["name"] == "pdf"
        assert not lus   # liste du jour : Claude n'est pas relancé

        async def essai():
            assert (await main.skills_list(fresh=True))["loading"] is True
            await main._skills_task
            assert lus == [1] and (await main.skills_list())["loading"] is False
            # Liste impossible à lire : pas redemandée à chaque « / », et l'écran n'attend pas pour toujours.
            main.memory.kv_set(skills.CLAUDE_KEY, {})
            assert (await main.skills_list())["loading"] is False and lus == [1]
        asyncio.run(essai())
        assert client.delete("/api/recipes/relis").json()["text"] == "t"
        assert client.delete("/api/recipes/relis").status_code == 404
    finally:
        main.memory.kv_set(skills.KEY, avant)
