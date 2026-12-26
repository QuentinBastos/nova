"""PC à GPU muet : Nova ne dit « en veille » que si elle l'a endormi, prévient quand il disparaît ou revient, et propose
de confier la question à Claude."""

import asyncio
import json
import time
from datetime import datetime
from types import SimpleNamespace

import pytest

from backend import alerts, oskit, presence
from backend.agent import Agent
from backend.config import settings
from backend.memory import MemoryStore
from backend.presence import Presence, when
from backend.router import Mode, Router
from mcp_servers import claude_delegate

T = 1_800_000_000.0


async def _noop(*_a, **_k):
    return None


@pytest.fixture
def memoire(tmp_path):
    return MemoryStore(tmp_path / "m.sqlite3", tmp_path, "http://127.0.0.1:1", "x")


def test_heure_dite_simplement():
    midi = datetime(2026, 12, 26, 12, 0).timestamp()
    assert when(datetime(2026, 12, 26, 7, 9).timestamp(), midi) == "à 7 h 09"
    assert when(datetime(2026, 12, 25, 7, 29).timestamp(), midi) == "hier à 7 h 29"
    assert when(datetime(2026, 12, 3, 23, 5).timestamp(), midi) == "le 03/12 à 23 h 05"


def test_en_veille_seulement_si_nova_l_a_endormi(memoire):
    p = Presence(memoire)
    p.observe(True, T)
    p.observe(False, T + 10)
    assert p.payload() == {"seen_at": T, "sleep_asked": False, "unreachable": False, "here": ""}
    assert p.describe("Tour").startswith("Tour ne répond pas (éteint ou en veille, vu pour la dernière fois")
    p.observe(True, T + 100)
    p.sleep_asked(T + 110)
    p.observe(True, T + 115)        # il répond encore un instant
    p.observe(False, T + 125)
    assert p.payload() == {"seen_at": T + 115, "sleep_asked": True, "unreachable": False, "here": ""}
    assert p.describe("Tour") == "Tour est en veille."
    p.wake_unanswered()
    assert p.payload()["unreachable"] and not p.payload()["sleep_asked"] and "injoignable" in p.describe("Tour")
    # Un redémarrage de Nova n'oublie rien ; la première réponse efface tout.
    p = Presence(memoire)
    assert p.payload() == {"seen_at": T + 115, "sleep_asked": False, "unreachable": True, "here": ""}
    p.observe(True, T + 900)
    assert Presence(memoire).payload() == {"seen_at": T + 900, "sleep_asked": False, "unreachable": False, "here": ""}


def test_jamais_vu():
    p = Presence()
    p.observe(False, T)
    assert p.payload()["seen_at"] is None and p.describe("Tour") == "Tour ne répond pas (éteint ou en veille)."


@pytest.mark.parametrize("cas, perdu", [("parti", True), ("trop tôt", False), ("endormi par Nova", False),
                                        ("Nova dormait", False), ("déjà dit", False), ("revenu", False),
                                        ("réveil en cours", False), ("réveil raté", False)])
def test_quand_alerter(cas, perdu):
    p = Presence()
    p.observe(True, T)
    if cas == "endormi par Nova":
        p.sleep_asked(T + 1)
    p.observe(False, T + (4 * 3600 if cas == "Nova dormait" else 10))
    if cas == "déjà dit":
        p.tell()
    if cas == "réveil raté":
        p.wake_unanswered()
    p.waking = cas == "réveil en cours"
    if cas == "revenu":
        p.observe(True, T + 200)
    assert p.lost(T + 5 * 3600 if cas != "trop tôt" else T + 200) is perdu


def test_redemarrage_de_nova_pendant_le_silence(memoire):
    p = Presence(memoire)
    p.observe(True, T)
    p.observe(False, T + 10)
    p = Presence(memoire)
    p.observe(False, T + 200)
    assert not p.lost(T + 200) and p.lost(T + 400)


def test_allume_hors_tailscale():
    """Vu du réseau de la maison : ni « injoignable », ni « en veille », ni alerte."""
    p = Presence()
    p.observe(True, T)
    p.observe(False, T + 10)
    p.sleep_asked(T + 5)
    p.wake_unanswered()
    p.on_elsewhere()
    assert p.payload() == {"seen_at": T, "sleep_asked": False, "unreachable": False, "here": ""} and not p.lost(T + 5000)


@pytest.fixture
def alerte(memoire, monkeypatch):
    envois: list[tuple] = []

    async def notifier(titre, corps, *_a, **_k):
        envois.append((titre, corps))
        return True
    monkeypatch.setattr(alerts, "_notify", notifier)
    monkeypatch.setattr(alerts, "_memory", memoire)
    monkeypatch.setattr(settings.desktop, "tailscale_ip", "100.64.0.9")
    monkeypatch.setattr(settings.desktop, "label", "Tour")
    b = SimpleNamespace(envois=envois, vu=False, p=Presence(memoire))

    async def en_ligne(ip):
        assert ip == "100.64.0.9"
        return b.vu
    monkeypatch.setattr(oskit, "tailscale_peer_online", en_ligne)
    b.souci = ""

    async def souci(ip):
        assert ip == "100.64.0.9"
        return b.souci
    monkeypatch.setattr(oskit, "tailscale_problem", souci)
    b.regarder = lambda: asyncio.run(alerts.watch_desktop(b.p))
    maintenant = time.time()
    b.p.observe(True, maintenant - 400)
    b.p.observe(False, maintenant - 390)
    return b


def test_alerte_au_depart_puis_au_retour(alerte):
    alerte.regarder()
    alerte.regarder()
    assert len(alerte.envois) == 1 and alerte.envois[0][0] == "Tour ne répond plus"
    assert "Vu pour la dernière fois" in alerte.envois[0][1] and "ne l'a pas mis en veille" in alerte.envois[0][1]
    alerte.p.observe(True)
    alerte.regarder()
    alerte.regarder()
    assert [t for t, _ in alerte.envois] == ["Tour ne répond plus", "Tour répond de nouveau"]


@pytest.mark.parametrize("vu", [None, True])
def test_pas_d_alerte_si_c_est_nova_qui_n_a_plus_de_reseau(alerte, vu):
    alerte.vu = vu
    alerte.regarder()
    assert not alerte.envois
    alerte.vu = False   # le réseau revenu, le PC manque toujours
    alerte.regarder()
    assert len(alerte.envois) == 1


def test_tailscale_arrete_ici(alerte):
    """Le PC n'y est pour rien : dit à l'écran, pas d'alerte ; elle part si le PC manque encore une fois Tailscale revenu."""
    alerte.souci = "Tailscale est arrêté sur cette machine"
    alerte.regarder()
    assert not alerte.envois and alerte.p.payload()["here"] == alerte.souci
    assert alerte.p.describe("Tour") == "Nova ne voit plus Tour : Tailscale est arrêté sur cette machine."
    alerte.souci = ""
    alerte.regarder()
    assert len(alerte.envois) == 1 and alerte.p.payload()["here"] == ""


@pytest.mark.parametrize("etat, en_ligne, ip, attendu", [
    ("Running", True, "100.64.0.9", ""), ("Stopped", False, "100.64.0.9", "Tailscale est arrêté sur cette machine"),
    ("NeedsLogin", False, "100.64.0.9", "Tailscale est arrêté sur cette machine"),
    ("Running", False, "100.64.0.9", "cette machine n'arrive plus à joindre Tailscale"),
    ("Stopped", False, "192.168.1.20", ""), ("Stopped", False, "", "")])
def test_souci_de_cette_machine(monkeypatch, etat, en_ligne, ip, attendu):
    async def run(*_a, **_k):
        return 0, "avertissement\n" + json.dumps({"BackendState": etat, "Self": {"Online": en_ligne}})
    monkeypatch.setattr(oskit, "_tailscale_bin", lambda: "tailscale")
    monkeypatch.setattr(oskit, "run", run)
    assert asyncio.run(oskit.tailscale_problem(ip)) == attendu


def test_alerte_coupee_et_retour_apres_un_reveil_rate(alerte):
    assert alerts.save_settings(desktop=False)["desktop"] is False
    alerte.regarder()
    alerte.p.wake_unanswered()
    alerte.p.observe(True)
    alerte.regarder()
    assert not alerte.envois
    assert alerts.save_settings(desktop=True)["desktop"] is True
    alerte.p.observe(False)
    alerte.p.wake_unanswered()
    alerte.p.observe(True)
    alerte.regarder()
    assert [t for t, _ in alerte.envois] == ["Tour répond de nouveau"]


def test_reveil_reussi_par_nova_pas_annonce(alerte):
    alerte.regarder()
    alerte.p.woken()
    alerte.regarder()
    assert len(alerte.envois) == 1


def test_windows_demarre_avant_ollama_pendant_un_reveil(alerte):
    """Le sondage voit le PC avant la fin du réveil demandé : ce n'est pas une nouvelle."""
    alerte.regarder()
    alerte.p.waking = True
    alerte.p.observe(True)
    alerte.regarder()
    alerte.p.woken()
    alerte.regarder()
    assert len(alerte.envois) == 1


def test_reglage_absent_sans_pc(memoire, monkeypatch):
    monkeypatch.setattr(alerts, "_memory", memoire)
    monkeypatch.setattr(settings.desktop, "tailscale_ip", "")
    assert alerts.get_settings()["desktop"] is None


@pytest.mark.parametrize("moi, pair, attendu", [(True, True, True), (True, False, False), (False, False, None),
                                                (True, None, None)])
def test_ce_que_dit_tailscale(monkeypatch, moi, pair, attendu):
    pairs = {} if pair is None else {"k": {"TailscaleIPs": ["100.64.0.9", "fd7a::9"], "Online": pair}}

    async def run(*_a, **_k):
        return 0, json.dumps({"Self": {"Online": moi}, "Peer": pairs})
    monkeypatch.setattr(oskit, "_tailscale_bin", lambda: "tailscale")
    monkeypatch.setattr(oskit, "run", run)
    assert asyncio.run(oskit.tailscale_peer_online("100.64.0.9")) is attendu


def test_tailscale_absent_ou_en_panne(monkeypatch):
    monkeypatch.setattr(oskit, "_tailscale_bin", lambda: None)
    assert asyncio.run(oskit.tailscale_peer_online("100.64.0.9")) is None

    async def run(*_a, **_k):
        return 1, "pas de réponse"
    monkeypatch.setattr(oskit, "_tailscale_bin", lambda: "tailscale")
    monkeypatch.setattr(oskit, "run", run)
    assert asyncio.run(oskit.tailscale_peer_online("100.64.0.9")) is None


# ---------------------------------------------------------------- « Demander à Claude »
@pytest.fixture
def banc(memoire, monkeypatch):
    s = settings.model_copy(deep=True)
    s.agent.rag_auto_inject = False
    s.router.privacy_keep_local = True
    s.desktop.label = "Tour"
    agent = Agent(s, Router(s, _noop), memoire, SimpleNamespace(broadcast=_noop, ask=_noop))
    b = SimpleNamespace(agent=agent, memoire=memoire, claude=[], envois=[], installe=True, dort=True)

    async def route(_mode):
        return SimpleNamespace(engines=[], local_offline=False, desktop_offline=True)

    async def dort():
        return b.dort

    async def run_claude(_projet, tache, **_k):
        b.claude.append(tache)
        return {"ok": True, "result": "Voilà."}

    async def envoi(ev):
        b.envois.append(ev)
    monkeypatch.setattr(agent.router, "route", route)
    monkeypatch.setattr(agent.router, "_cli_available", lambda _n: b.installe)
    monkeypatch.setattr(agent, "_desktop_asleep", dort)
    monkeypatch.setattr(claude_delegate, "run_claude", run_claude)
    b.cid = memoire.create_conversation("Essai")

    def demander(texte, mode=Mode.PC_FIXE, **k):
        b.envois.clear()
        asyncio.run(agent.handle(texte, b.cid, mode, envoi, **k))
        fin = next(e for e in b.envois if e["type"] == "done")
        return memoire.messages(b.cid)[-1]["content"], fin
    b.demander = demander
    return b


def test_claude_propose_puis_repond_sans_repeter_la_question(banc):
    texte, fin = banc.demander("Explique les marées")
    assert "ne répond pas" in texte and "demande à Claude (bouton" in texte
    assert fin["offer_claude"] is True and fin["offer_wake"] is True and not banc.claude   # rien ne part d'office
    banc.demander("Explique les marées", Mode.CLAUDE, again=True)
    assert banc.claude == ["Explique les marées"]
    assert [m["role"] for m in banc.memoire.messages(banc.cid)] == ["user", "assistant", "assistant"]


def test_again_ne_perd_jamais_un_autre_message(banc):
    """Drapeau reçu à tort (autre écran, conversation qui a continué) : le message est gardé comme d'habitude."""
    banc.demander("Explique les marées")
    banc.demander("Autre chose", Mode.CLAUDE, again=True)
    assert [m["content"] for m in banc.memoire.messages(banc.cid) if m["role"] == "user"] == [
        "Explique les marées", "Autre chose"]


def test_reessayer_apres_une_erreur_ne_repete_pas_la_question(banc, monkeypatch):
    banc.demander("Explique les marées")
    vrai = claude_delegate.run_claude

    async def casse(*_a, **_k):
        raise OSError("argument trop long")
    for _ in range(2):
        monkeypatch.setattr(claude_delegate, "run_claude", casse)
        with pytest.raises(OSError):
            banc.demander("Explique les marées", Mode.CLAUDE, again=True)
    monkeypatch.setattr(claude_delegate, "run_claude", vrai)
    banc.demander("Explique les marées", Mode.CLAUDE, again=True)
    assert banc.claude == ["Explique les marées"]
    assert [m["role"] for m in banc.memoire.messages(banc.cid)].count("user") == 1


@pytest.mark.parametrize("texte, installe", [("Mon mot de passe et mon IBAN sont là", True), ("Bonjour", False)])
def test_claude_pas_propose(banc, texte, installe):
    banc.installe = installe
    reponse, fin = banc.demander(texte)
    assert fin["offer_claude"] is False and "demande à Claude (bouton" not in reponse
    assert ("données privées" in reponse) is installe


def test_textes_selon_ce_que_nova_sait(banc):
    banc.agent.router.presence.sleep_asked()
    assert "Tour est en veille. Réveille-le" in banc.demander("a")[0]
    banc.agent.router.presence.seen = datetime(2026, 12, 25, 7, 29).timestamp()
    banc.agent.router.presence.wake_unanswered()
    reponse = banc.demander("b")[0]
    assert "injoignable" in reponse and "7 h 29" in reponse and "allumer sur place" in reponse
    assert reponse.endswith("Tu peux retenter un réveil, ou demander à Claude (bouton ci-dessous, ou cerveau Claude).")
    banc.agent.router.presence.here = "Tailscale est arrêté sur cette machine"
    texte, fin = banc.demander("ici")
    assert texte.startswith("Nova ne voit plus Tour : Tailscale est arrêté sur cette machine. Rallume-le")
    assert fin["offer_wake"] is False and fin["offer_claude"] is True
    banc.agent.router.presence.here = ""
    banc.agent.router.presence.on_elsewhere()
    texte, fin = banc.demander("c")
    assert "allumé mais absent de Tailscale" in texte and fin["offer_wake"] is False
    banc.agent.router.presence.observe(True)
    banc.dort = False
    assert "allumé mais son IA ne répond pas" in banc.demander("c")[0]


def test_etat_diffuse(banc, monkeypatch):
    s = banc.agent.s
    s.desktop.tailscale_ip = "100.64.0.9"
    r = Router(s, _noop)

    async def muet(_force=False):
        return False
    monkeypatch.setattr(r, "power_agent_alive", muet)
    r.presence.seen = T
    etat = asyncio.run(r.desktop_state(SimpleNamespace(online=False)))
    assert etat["state"] == "asleep" and etat["seen_at"] == T and etat["sleep_asked"] is False
    r.mark_desktop_asleep()
    assert asyncio.run(r.desktop_state(SimpleNamespace(online=False)))["sleep_asked"] is True
    assert presence.LOST_AFTER_S >= 300
