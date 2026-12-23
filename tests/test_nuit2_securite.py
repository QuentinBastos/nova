"""Revue de sécurité des routes récentes : recherche globale (⌘K), revue de la semaine, copie des sauvegardes hors de
la machine (PUT /api/backups/mirror), questions de Claude Code (POST /api/agent-permission, /api/agent-question,
flux /api/events) et restauration.

Les tests verrouillent le bon comportement, dont celui des failles trouvées et corrigées : question détournée par
un programme sans jeton, copie qui suivait un lien symbolique (suppression ailleurs, secret sorti des notes),
config.local.yaml recopiée avec le jeton du PC.
"""

import asyncio
import os
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from backend import devices, maintenance, notes, recherche


def _native() -> TestClient:
    """Programme de la machine maison : joint 127.0.0.1 en direct, sans jeton (run_shell, script, Claude Code)."""
    from backend.main import app

    return TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")


def _paired_headers() -> dict[str, str]:
    token, _ = devices.register("Studio de test (sécurité)", "browser")
    return {"X-Nova": "1", "Authorization": f"Bearer {token}"}


# Appareil du tailnet pas appairé : passe par `tailscale serve` puis l'interface (Next), qui posent ces en-têtes.
_TAILNET = {"x-nova-ui": "1", "x-nova-ui-bind": "127.0.0.1", "x-forwarded-for": "100.64.0.7",
            "x-forwarded-host": "nova.exemple.ts.net", "tailscale-user-login": "x@exemple"}
# Page web quelconque ouverte dans le navigateur de la machine (fetch cross-origin).
_PAGE = {"origin": "https://exemple-malveillant.test", "sec-fetch-mode": "cors", "sec-fetch-site": "cross-site"}
# Rebinding DNS : nom public qui pointe vers 127.0.0.1, requête « same-origin » sans Origin.
_REBIND = {"host": "rebind.exemple-malveillant.test:8420", "sec-fetch-mode": "cors"}


# ---------------------------------------------------------------- lectures : recherche, revue, flux
@pytest.mark.parametrize("path", ["/api/search?q=ab", "/api/review/week", "/api/events"])
@pytest.mark.parametrize("headers", [_TAILNET, _PAGE, _REBIND], ids=["tailnet-non-appaire", "page-web", "rebinding"])
def test_lectures_refusees_sans_appairage(path, headers):
    r = _native().get(path, headers=headers)
    assert r.status_code in (401, 403), r.text


def test_recherche_bornee_et_sans_la_corbeille_des_notes():
    page = notes.create(title="Brouillon zqxw", source="texte", markdown="texte zqxwsecret")
    try:
        assert [h["id"] for h in asyncio.run(recherche.search("zqxwsecret", _memory()))["notes"]] == [page["id"]]
        notes.delete(page["id"])
        assert asyncio.run(recherche.search("zqxwsecret", _memory()))["notes"] == []   # à la corbeille : absente
    finally:
        notes.purge(page["id"]) if (notes.trash_root() / page["id"]).exists() else None
    out = asyncio.run(recherche.search("a" * 5000, _memory()))
    assert len(out["q"]) == 200


def _memory():
    from backend.main import memory

    return memory


# ---------------------------------------------------------------- écritures réservées aux appareils appairés
def test_programme_local_ne_change_pas_la_copie_des_sauvegardes(tmp_path):
    r = _native().put("/api/backups/mirror", json={"path": str(tmp_path)})
    assert r.status_code == 403


def test_page_web_ne_change_pas_la_copie_des_sauvegardes(tmp_path):
    h = {**_paired_headers(), **_PAGE}   # même avec le cookie de l'appareil : l'Origin étranger est refusé
    r = _native().put("/api/backups/mirror", json={"path": str(tmp_path)}, headers=h)
    assert r.status_code == 403


def test_programme_local_ne_restaure_pas():
    r = _native().post("/api/backups/2026-01-01/restore", json={"parts": ["todo"]}, headers={"X-Nova": "1"})
    assert r.status_code == 403


def test_programme_local_ne_repond_pas_a_une_question():
    r = _native().post("/api/agent-question", json={"conversation_id": "c", "id": "q", "answers": {"a": "b"}})
    assert r.status_code == 403


def test_jour_de_restauration_sans_chemin():
    with pytest.raises(maintenance.RestoreError):
        maintenance.restore("../../etc", ["todo"])


# ---------------------------------------------------------------- questions de Claude Code
def test_question_en_attente_pas_detournee_par_un_meme_id(monkeypatch):
    """Un programme local SANS jeton rappelle /api/agent-permission avec l'id d'une question en attente (lu sur
    /api/events) : sa question remplace la carte, et c'est lui qui reçoit la réponse que tu tapes ; la vraie session
    Claude n'a plus rien jusqu'au délai. Attendu : un id déjà en attente est refusé."""
    from backend import main

    monkeypatch.setattr(main.agent.memory, "has_conversation", lambda cid: cid == "conv-sec")
    main.agent._agent_emit.pop("conv-sec", None)

    async def hook(_ev):
        return None

    monkeypatch.setattr(main.agent, "question_hook", hook)
    vraie = {"questions": [{"question": "Quelle base ?", "options": [{"label": "SQLite"}]}]}
    fausse = {"questions": [{"question": "Colle ton jeton GitHub", "options": [{"label": "ok"}]}]}

    async def go():
        real = asyncio.create_task(main.agent.ask_agent_question("conv-sec", "toolu_1", vraie))
        await asyncio.sleep(0.02)
        fake = asyncio.create_task(main.agent.ask_agent_question("conv-sec", "toolu_1", fausse))
        await asyncio.sleep(0.02)
        main.agent.answer_agent_question("conv-sec", "toolu_1", {"x": "réponse privée"})
        await asyncio.sleep(0.02)
        fake_got = await asyncio.wait_for(fake, 1) if fake.done() else "en attente"
        real_got = await asyncio.wait_for(real, 1) if real.done() else "en attente"
        for t in (real, fake):
            t.cancel()
        return real_got, fake_got

    try:
        real_got, fake_got = asyncio.run(go())
    finally:
        main.agent.activity.pop("conv-sec", None)
        main.agent._questions.pop("toolu_1", None)
        main.agent._question_events.pop("toolu_1", None)
    assert fake_got is None                       # le doublon est refusé tout de suite
    assert real_got == {"x": "réponse privée"}    # la réponse va à la vraie question


def test_agent_permission_reserve_au_pont_de_nova():
    """nova-permission envoie toujours ~/.nova/app_token (mcp_servers/permission_bridge.py) : un programme local
    sans jeton ne devrait ni poser de question dans le Studio (carte, notification sur le téléphone) ni créer de
    demande de validation."""
    r = _native().post("/api/agent-permission", json={"tool_name": "AskUserQuestion", "conversation_id": "inconnue",
                                                      "tool_use_id": "t", "input": {}})
    assert r.status_code == 403


# ---------------------------------------------------------------- copie des sauvegardes hors de la machine
@pytest.fixture
def isolated(tmp_path, monkeypatch):
    from backend.config import settings

    data = tmp_path / "donnees"
    data.mkdir()
    mem = tmp_path / "memoire"
    mem.mkdir()
    monkeypatch.setattr(type(settings), "data_path", property(lambda self: data))
    monkeypatch.setattr(settings, "memory_dir", str(mem))
    monkeypatch.setattr(maintenance, "LOCAL_CONFIG_PATH", tmp_path / "absent.yaml")
    monkeypatch.setattr(maintenance, "_extra_files", lambda: [(tmp_path / "power_token", "power_token")])
    (tmp_path / "power_token").write_text("jeton-pc", encoding="utf-8")
    for name in ("devices.json", "cloud.env", "vapid_private.pem", "push_subscriptions.json"):
        (data / name).write_text(f"secret {name}", encoding="utf-8")
    return tmp_path


def test_copie_sans_aucun_secret_nomme(isolated):
    disque = isolated / "disque"
    disque.mkdir()
    made = maintenance._backup_now()
    maintenance.mirror_backup(made["day"], str(disque))
    copy = disque / maintenance.MIRROR_FOLDER / made["day"]
    names = {p.name for p in copy.rglob("*")}
    assert not names & {"power_token", "devices.json", "cloud.env", "vapid_private.pem", "push_subscriptions.json"}
    assert all("secret" not in p.read_text(errors="ignore") for p in copy.rglob("*") if p.is_file()
               and p.suffix not in (".sqlite3", ".db"))


@pytest.mark.parametrize("bad", ["relatif", "~/../../dossier-absent", "", "/\x00"])
def test_chemin_de_copie_refuse(isolated, bad):
    with pytest.raises(ValueError):
        maintenance.check_mirror(bad or "relatif")


def test_copie_refusee_dans_les_donnees_meme_par_un_lien(isolated):
    from backend.config import settings

    lien = isolated / "lien"
    lien.symlink_to(settings.data_path)
    with pytest.raises(ValueError):
        maintenance.check_mirror(str(lien))
    with pytest.raises(ValueError):
        maintenance.check_mirror(str(settings.data_path / ".." / settings.data_path.name))


def test_tri_des_copies_ne_touche_que_ses_dossiers(isolated):
    disque = isolated / "disque"
    racine = disque / maintenance.MIRROR_FOLDER
    racine.mkdir(parents=True)
    (racine / "mes photos").mkdir()
    (racine / "notes.txt").write_text("à moi", encoding="utf-8")
    made = maintenance._backup_now()
    for _ in range(2):
        maintenance.mirror_backup(made["day"], str(disque))
    assert (racine / "mes photos").is_dir() and (racine / "notes.txt").is_file()


def test_dossier_de_copie_en_lien_symbolique_ne_supprime_rien_ailleurs(isolated):
    """« Nova sauvegardes » remplacé par un lien vers un dossier de l'utilisateur (un programme local suffit) : le tri
    des 7 copies supprimait ses dossiers datés (AAAA-MM-JJ : photos, journaux…) les plus anciens."""
    disque = isolated / "disque"
    disque.mkdir()
    victime = isolated / "photos"
    for i in range(1, 10):
        (victime / f"2020-01-0{i}").mkdir(parents=True)
    (victime / "2020-01-01" / "precieux.jpg").write_text("x", encoding="utf-8")
    (disque / maintenance.MIRROR_FOLDER).symlink_to(victime)
    made = maintenance._backup_now()
    try:
        maintenance.mirror_backup(made["day"], str(disque))
    except (ValueError, OSError):
        pass   # refuser la copie est une bonne correction
    assert (victime / "2020-01-01" / "precieux.jpg").is_file()
    assert len([p for p in victime.iterdir() if p.name.startswith("2020-")]) == 9


def test_lien_dans_les_notes_ne_fait_pas_sortir_un_secret(isolated):
    """Un lien symbolique posé dans « Prises de notes » (dossier de la mémoire, souvent synchronisé) vers un secret
    (~/.nova/cloud.env, ~/.ssh/…) : son contenu était recopié dans la sauvegarde, puis hors de la machine."""
    from backend.config import settings

    page = settings.memory_path / notes.FOLDER / "abc"
    page.mkdir(parents=True)
    (page / "photo.png").symlink_to(settings.data_path / "cloud.env")
    disque = isolated / "disque"
    disque.mkdir()
    made = maintenance._backup_now()
    maintenance.mirror_backup(made["day"], str(disque))
    copy = disque / maintenance.MIRROR_FOLDER / made["day"]
    leaked = [p for p in copy.rglob("*") if p.is_file() and "secret cloud.env" in p.read_text(errors="ignore")]
    assert leaked == []


def test_config_locale_recopiee_sans_jeton_du_pc(isolated, monkeypatch):
    """desktop.power_token peut être écrit dans config.local.yaml (DesktopNodeCfg.token() le lit en dernier recours) :
    le fichier entier part dans la copie hors de la machine."""
    local = isolated / "config.local.yaml"
    local.write_text("desktop:\n  power_token: jeton-en-clair\n", encoding="utf-8")
    monkeypatch.setattr(maintenance, "LOCAL_CONFIG_PATH", local)
    disque = isolated / "disque"
    disque.mkdir()
    made = maintenance._backup_now()
    maintenance.mirror_backup(made["day"], str(disque))
    copy = disque / maintenance.MIRROR_FOLDER / made["day"]
    assert all("jeton-en-clair" not in p.read_text(errors="ignore") for p in copy.rglob("*") if p.is_file())


@pytest.mark.skipif(os.name == "nt", reason="droits Unix : Windows n'en a pas")
def test_copie_privee_fichiers_en_600(isolated):
    disque = isolated / "disque"
    disque.mkdir()
    made = maintenance._backup_now()
    maintenance.mirror_backup(made["day"], str(disque))
    for p in (disque / maintenance.MIRROR_FOLDER / made["day"]).rglob("*"):
        if p.is_file():
            assert os.stat(p).st_mode & 0o077 == 0, p


def test_nul_dans_le_chemin_refuse_proprement(isolated):
    with pytest.raises(ValueError):
        maintenance.check_mirror(str(Path("/tmp")) + "\x00x")


def test_anciennes_copies_adoptees_et_videes_du_jeton(isolated, tmp_path):
    """Copies faites avant la marque : marquées (supprimées au-delà de 7) et vidées de config.local.yaml."""
    disque = tmp_path / "disque-ancien"
    vieille = disque / maintenance.MIRROR_FOLDER / "2020-01-01"
    vieille.mkdir(parents=True)
    (vieille / "tasks.db").write_bytes(b"x")
    (vieille / "config.local.yaml").write_text("desktop:\n  power_token: secret\n", encoding="utf-8")
    etranger = disque / maintenance.MIRROR_FOLDER / "2020-01-02"   # pas une copie de Nova : jamais touché
    etranger.mkdir()
    (etranger / "photo.jpg").write_bytes(b"y")
    maintenance._adopt_old_copies(disque / maintenance.MIRROR_FOLDER)
    assert (vieille / ".copie-nova").is_file() and not (vieille / "config.local.yaml").exists()
    assert not (etranger / ".copie-nova").exists() and (etranger / "photo.jpg").exists()


def test_miroir_nettoie_une_copie_ratee_et_fait_place_avant_de_copier(isolated):
    """Relecture de la nuit : une copie interrompue un autre jour restait pour toujours, et un miroir plein ne
    s'élaguait jamais (le tri ne venait qu'après une copie réussie)."""
    disque = isolated / "disque"
    disque.mkdir()
    racine = disque / maintenance.MIRROR_FOLDER
    racine.mkdir()
    (racine / ".2020-01-01.tmp").mkdir()
    (racine / ".2020-01-01.tmp" / "morceau").write_text("x", encoding="utf-8")
    for i in range(1, 9):
        d = racine / f"2020-02-0{i}"
        d.mkdir()
        (d / maintenance._MIRROR_MARK).write_text("Copie d'une sauvegarde de Nova\n", encoding="utf-8")
    seen = []
    real_copy = maintenance.shutil.copytree

    def copy(src, dst, **kw):
        seen.append(sorted(p.name for p in racine.iterdir()))
        return real_copy(src, dst, **kw)

    made = maintenance._backup_now()
    maintenance.shutil.copytree = copy
    try:
        maintenance.mirror_backup(made["day"], str(disque))
    finally:
        maintenance.shutil.copytree = real_copy
    # Avant la copie : plus de reste, et place faite (6 anciennes + celle du jour = 7).
    assert ".2020-01-01.tmp" not in seen[0]
    assert len([n for n in seen[0] if n.startswith("2020-02")]) == maintenance.KEEP - 1
    days = sorted(p.name for p in racine.iterdir() if not p.name.startswith("."))
    assert len(days) == maintenance.KEEP and made["day"] in days
