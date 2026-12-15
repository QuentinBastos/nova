"""Deuxième tour de tests par agents (copie isolée de Nova, données jetables) : mémoire, sauvegardes, tâches et
rappels, outils MCP, API (appareils, notifications, validations), textes du Studio."""

import asyncio
import json
import os
import shutil
import sqlite3
import subprocess
import threading
from pathlib import Path

import httpx
import pytest
from starlette.testclient import TestClient

from backend import devices, maintenance, notes, push, work
from backend.config import settings
from backend.memory import MemoryStore
from mcp_servers import macos_tools

ROOT = Path(__file__).resolve().parents[1]
WORK_UI = ROOT / "livekit_app" / "components" / "studio" / "work"
NODE = shutil.which("node")


@pytest.fixture
def mem(tmp_path, monkeypatch):
    folder = tmp_path / "mem"
    folder.mkdir()
    monkeypatch.setattr(settings, "memory_dir", str(folder))
    monkeypatch.setattr(settings, "memory_mounts", {})
    return folder


# ---------------------------------------------------------------- mémoire
def test_ecrasement_rate_garde_l_ancien_contenu(mem):
    macos_tools.memory_write("p.md", "ancien", mode="overwrite")
    out = macos_tools.memory_write("p.md", json.loads('"a \\ud800 b"'), mode="overwrite")
    assert "error" in out
    assert (mem / "p.md").read_text(encoding="utf-8") == "ancien"
    assert not [p for p in mem.iterdir() if p.name.endswith(".tmp")]


@pytest.mark.parametrize("name", ["Notes/", "", ".", "a\nb.md", ".cache.md", "Notes/.x.md"])
def test_noms_de_fichier_refuses(mem, name):
    assert "error" in macos_tools.memory_write(name, "x")
    assert macos_tools._confirm_write({"path": name, "mode": "overwrite"}, {}) is None
    assert list(mem.iterdir()) == []


def test_lecture_par_morceaux_et_liste_tronquee(mem):
    (mem / "long.md").write_text("x" * 70000 + "FIN-IMPORTANTE", encoding="utf-8")
    first = macos_tools.memory_read("long.md")
    assert first["truncated"] and first["next_offset"] == 30000
    last = macos_tools.memory_read("long.md", offset=60000)
    assert last["content"].endswith("FIN-IMPORTANTE") and not last["truncated"] and "next_offset" not in last
    for i in range(205):
        (mem / f"f{i:03}.md").write_text("x", encoding="utf-8")
    listed = macos_tools.memory_list("")
    assert len(listed["entries"]) == 200 and listed["truncated"] and listed["total"] == 206


def test_nom_avec_espace_au_debut_lisible(mem):
    (mem / " A lire.md").write_text("contenu", encoding="utf-8")
    assert macos_tools.memory_read(" A lire.md")["content"] == "contenu"
    # Sans fichier à ce nom exact, les espaces ajoutés autour par le modèle sont retirés.
    (mem / "b.md").write_text("b", encoding="utf-8")
    assert macos_tools.memory_read("  b.md ")["content"] == "b"


def test_recherche_par_mots_un_long_fichier_n_ecarte_pas_les_autres(tmp_path, mem, monkeypatch):
    from backend import llm

    async def down(*_a, **_k):
        raise httpx.ConnectError("refusé")

    monkeypatch.setattr(llm, "embed", down)
    (mem / "aaa_journal.md").write_text("\n\n".join(["projet zephyr budget " + "y" * 900] * 40), encoding="utf-8")
    (mem / "zzz_unique.md").write_text("projet zephyr budget final", encoding="utf-8")
    (mem / "mmm_autre.md").write_text("projet zephyr", encoding="utf-8")
    store = MemoryStore(tmp_path / "t.sqlite3", mem, "http://127.0.0.1:1", "x")
    asyncio.run(store.reindex())
    paths = {h["path"] for h in store.keyword_search("projet zephyr budget", 5)}
    assert paths == {"aaa_journal.md", "zzz_unique.md", "mmm_autre.md"}


# ---------------------------------------------------------------- notes et sauvegardes
@pytest.fixture
def donnees(tmp_path, monkeypatch):
    data = tmp_path / "donnees"
    data.mkdir()
    monkeypatch.setattr(type(settings), "data_path", property(lambda self: data))
    monkeypatch.setattr(maintenance, "_DATABASES", ())
    monkeypatch.setattr(maintenance, "LOCAL_CONFIG_PATH", tmp_path / "absent.yaml")
    return data


def test_note_json_sans_identifiant_ignore(mem):
    n = notes.create(source="texte")
    broken = notes.root() / "abimee"
    broken.mkdir(parents=True)
    (broken / "note.json").write_text('{"title": "sans id"}', encoding="utf-8")
    try:
        notes.delete(n["id"])   # KeyError avant
    finally:
        shutil.rmtree(broken, ignore_errors=True)


def test_apercu_sans_echappements_markdown():
    assert notes._excerpt("Texte \\- \\[ \\] réviser \\#1") == "Texte - [ ] réviser #1"


def test_corbeille_des_notes_sauvegardee(donnees):
    trash = notes.trash_root() / "page"
    trash.mkdir(parents=True)
    (trash / "note.md").write_text("ZORGLUB", encoding="utf-8")
    out = maintenance.backup_now()
    saved = Path(out["path"]) / "Corbeille des notes" / "page" / "note.md"
    assert saved.read_text(encoding="utf-8") == "ZORGLUB"
    day = maintenance.backups()[0]
    assert day["files"] >= 1


def test_copie_du_jour_remise_apres_un_arret(donnees):
    root = maintenance.backups_dir()
    old = root / ".2020-01-01.old"
    old.mkdir(parents=True)
    (old / "devices.json").write_text("{}", encoding="utf-8")
    future = root / "2099-01-01"
    future.mkdir()
    maintenance.backup_now()
    names = sorted(p.name for p in root.iterdir())
    assert "2020-01-01" in names and "2099-01-01" in names


def test_retention_ignore_un_dossier_date_dans_le_futur(donnees):
    root = maintenance.backups_dir()
    for d in (f"2020-01-0{i}" for i in range(1, 10)):
        (root / d).mkdir(parents=True)
    (root / "2099-01-01").mkdir()
    maintenance.backup_now()
    kept = sorted(p.name for p in root.iterdir() if not p.name.startswith("."))
    assert "2099-01-01" in kept
    assert len([k for k in kept if k != "2099-01-01"]) == maintenance.KEEP


def test_base_verrouillee_ne_bloque_pas_la_sauvegarde(tmp_path, monkeypatch):
    src = tmp_path / "base.db"
    with sqlite3.connect(src) as c:
        c.execute("PRAGMA journal_mode=DELETE")
        c.execute("CREATE TABLE t (x)")
        c.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(5000)])
    holder = sqlite3.connect(src, isolation_level=None, check_same_thread=False)
    holder.execute("BEGIN EXCLUSIVE")
    monkeypatch.setattr(maintenance, "DB_WAIT_S", 0.5)
    done = threading.Event()
    errors: list[BaseException] = []

    def run():
        try:
            maintenance._copy_db(src, tmp_path / "copie.db")
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        done.set()

    threading.Thread(target=run, daemon=True).start()
    try:
        assert done.wait(15), "la sauvegarde attendait sans fin"
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    assert errors and isinstance(errors[0], (TimeoutError, sqlite3.OperationalError))


# ---------------------------------------------------------------- tâches, rappels, outils MCP
def test_rappel_renvoye_tel_quel_ne_repart_pas():
    t = work.todo_add(title="Rappel test", remind_at="2099-01-01T09:00")
    with work._db() as db:
        db.execute("UPDATE todo SET reminded = 1 WHERE id = ?", (t["id"],))
    work.todo_update(t["id"], remind_at="2099-01-01T09:00")
    with work._db() as db:
        assert db.execute("SELECT reminded FROM todo WHERE id = ?", (t["id"],)).fetchone()[0] == 1
    work.todo_update(t["id"], remind_at="2099-01-02T09:00")
    with work._db() as db:
        assert db.execute("SELECT reminded FROM todo WHERE id = ?", (t["id"],)).fetchone()[0] == 0
    work.todo_delete(t["id"])


def test_semaine_iso_refusee_comme_rappel():
    with pytest.raises(ValueError):
        work._remind_pair("2026-W51")


def test_erreurs_des_outils_mcp_lisibles():
    from mcp_servers.registry import _tool_errors

    try:
        from mcp.server.mcpserver.exceptions import ToolError
    except ImportError:
        from mcp.server.fastmcp.exceptions import ToolError

    def boom(todo_id: int) -> dict:
        raise work.TodoNotFound(f"Tâche {todo_id} introuvable")

    async def boom_async(x: int) -> dict:
        raise ValueError("Rappel illisible")

    with pytest.raises(ToolError, match="Tâche 999 introuvable"):
        _tool_errors(boom)(999)
    with pytest.raises(ToolError, match="Rappel illisible"):
        asyncio.run(_tool_errors(boom_async)(1))


def test_piece_jointe_sans_depot_ne_copie_rien(tmp_path, monkeypatch):
    from mcp_servers import work_tools

    monkeypatch.setattr(settings.work, "github_repo", "")
    src = tmp_path / "sample.txt"
    src.write_text("x", encoding="utf-8")
    with pytest.raises(work.TicketsDisabled):
        asyncio.run(work_tools.ticket_attach(3, str(src)))
    assert not work.files_dir(3).exists() or not any(work.files_dir(3).iterdir())


# ---------------------------------------------------------------- API
def _client() -> TestClient:
    from backend.main import app

    return TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420", headers={"X-Nova": "1"})


def _paired() -> dict[str, str]:
    token, _ = devices.register("Studio de test", "browser")
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize("sub", [{"endpoint": 12345, "keys": "x"}, {"endpoint": ["a"], "keys": {}},
                                 {"endpoint": "https://e.test/1", "keys": {"p256dh": "a"}}])
def test_abonnement_mal_forme_refuse(sub):
    with pytest.raises(ValueError):
        push.subscribe(sub)


def test_appareils_integres_non_retirables_et_libelles():
    c = _client()
    h = _paired()
    _, app_device = devices.register("Nova.app", "app")
    assert c.delete(f"/api/devices/{app_device['id']}", headers=h).status_code == 400
    key = c.post("/api/devices/api-key", json={"label": "   "}, headers=h).json()
    assert key["device"]["label"] == "Clé API"
    renamed = c.patch(f"/api/devices/{key['device']['id']}", json={"label": "\x00Mon\nPC"}, headers=h).json()
    assert renamed["label"] == "MonPC"


def test_erreurs_de_validation_en_francais():
    c = _client()
    h = _paired()
    _, dev = devices.register("x", "browser")
    r = c.patch(f"/api/devices/{dev['id']}", json={"label": "x" * 61}, headers=h)
    assert r.status_code == 422
    assert r.json()["detail"][0]["msg"] == "Texte trop long (au plus 60 caractères)"


def test_modele_du_pc_refuse_sans_pc(monkeypatch):
    monkeypatch.setattr(type(settings.desktop), "enabled", property(lambda self: False))
    r = _client().post("/api/desktop/model", json={"model": "gemma4:26b"}, headers=_paired())
    assert r.status_code == 400 and "Pas de PC" in r.json()["detail"]


def test_nom_de_serveur_mcp_lu_comme_booleen(tmp_path, monkeypatch):
    from backend import mcp_hub

    cfg = tmp_path / "mcp.yaml"
    cfg.write_text("servers:\n  off:\n    command: x\n", encoding="utf-8")
    monkeypatch.setattr(mcp_hub, "CONFIG_FILE", cfg)
    with pytest.raises(ValueError, match="guillemets"):
        mcp_hub.load_servers()


def test_demande_abandonnee_quand_claude_s_en_va(monkeypatch):
    from backend import main

    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def wait_forever(*_a, **_k):
        started.set()
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    class Gone:
        async def is_disconnected(self) -> bool:
            return started.is_set()

    monkeypatch.setattr(main.agent, "decide_external", wait_forever)
    monkeypatch.setattr(main, "_paired", lambda _req: True)   # le pont de Nova envoie son jeton

    async def go():
        out = await asyncio.wait_for(
            main.agent_permission(main.AgentPermissionBody(tool_name="Write", input={}), Gone()), 10)
        return out

    out = asyncio.run(go())
    assert out["allow"] is False and cancelled.is_set()


# ---------------------------------------------------------------- Studio (Node)
@pytest.mark.skipif(not NODE, reason="Node requis")
def test_phrases_de_rappel(tmp_path):
    shutil.copy(WORK_UI / "when.ts", tmp_path / "when.ts")
    (tmp_path / "essai.mts").write_text("""
import { parseWhen } from './when.ts';
const now = new Date(2026, 11, 15, 10, 30);
const w = (t: string) => parseWhen(t, now)?.remindAt ?? null;
console.log(JSON.stringify([
  w('demain soir à 8h'), w('ce soir à 9h'), w('cet après-midi à 3h'), w('ce soir à 0h30'),
  w('Appeler le 29 février'), w('le 30 février'), w('le 29 février 2027'), w('ce soir minuit'),
  w('demain à 0h'), w('demain à 0h30'), parseWhen('Appeler le mardi 15 décembre à 18h', now)?.match,
  w('Déjeuner midi'), w('demain midi'),
]));
""", encoding="utf-8")
    out = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts")],
                         capture_output=True, text=True, encoding="utf-8", timeout=60,
                         env={**os.environ, "TZ": "Europe/Paris"})
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == [
        "2026-12-16T20:00", "2026-12-15T21:00", "2026-12-15T15:00", "2026-12-16T00:30",
        "2028-02-29T09:00", None, None, "2026-12-16T00:00",
        "2026-12-17T00:00", "2026-12-17T00:30", "le mardi 15 décembre à 18h",
        None, "2026-12-16T12:00",
    ]


# ---------------------------------------------------------------- troisième tour : fonctions ajoutées
def test_modifier_un_passage_de_la_memoire(mem):
    (mem / "p.md").write_text("# A\nun\n# B\ndeux\n# B\n", encoding="utf-8")
    assert macos_tools.memory_edit("p.md", "un", "UN")["ok"]
    assert (mem / "p.md").read_text(encoding="utf-8") == "# A\nUN\n# B\ndeux\n# B\n"
    assert "2 fois" in macos_tools.memory_edit("p.md", "# B", "x")["error"]
    assert "0 fois" in macos_tools.memory_edit("p.md", "absent", "x")["error"]
    assert "error" in macos_tools.memory_edit("absent.md", "a", "b")
    assert "error" in macos_tools.memory_edit("p.md", "", "b")


def test_tache_repetee_repart_au_suivant():
    from datetime import datetime

    assert work.next_occurrence("2026-12-14T09:00", "jour", datetime(2026, 12, 15, 10, 30)) == "2026-12-16T09:00"
    assert work.next_occurrence("2026-12-18T09:00", "ouvres", datetime(2026, 12, 18, 10)) == "2026-12-21T09:00"
    assert work.next_occurrence("2026-01-31T09:00", "mois", datetime(2026, 2, 1)) == "2026-02-28T09:00"
    assert work.next_occurrence("2026-01-31T09:00", "mois", datetime(2026, 3, 1)) == "2026-03-31T09:00"
    assert work.next_occurrence("2024-02-29T08:00", "an", datetime(2026, 12, 15)) == "2027-02-28T08:00"
    t = work.todo_add(title="Sport", remind_at="2099-01-05T09:00", recur="semaine")
    try:
        done = work.todo_update(t["id"], done=True)
        assert not done["done"] and done["remind_at"] == "2099-01-12T09:00" and done["reminded"] == 0
        stopped = work.todo_update(t["id"], recur="")
        assert work.todo_update(stopped["id"], done=True)["done"]
    finally:
        work.todo_delete(t["id"])
    with pytest.raises(ValueError):
        work.todo_add(title="Sans date", recur="jour")
    with pytest.raises(ValueError):
        work.todo_add(title="x", remind_at="2099-01-01T09:00", recur="toutes")
    plain = work.todo_add(title="Simple")
    try:
        with pytest.raises(ValueError):
            work.todo_update(plain["id"], recur="jour")
    finally:
        work.todo_delete(plain["id"])


def test_titre_sans_caracteres_de_controle():
    t = work.todo_add(title="A\x00b\nc")
    try:
        assert t["title"] == "A b c"
    finally:
        work.todo_delete(t["id"])


def test_report_d_une_tache_faite_et_ajout_dans_n_minutes():
    c = _client()
    t = c.post("/api/todos", json={"title": "Dans dix", "snooze_minutes": 10}).json()
    try:
        assert t["remind_at"] and t["remind_ts"]
        c.patch(f"/api/todos/{t['id']}", json={"done": True})
        after = c.patch(f"/api/todos/{t['id']}", json={"snooze_minutes": 60}).json()
        assert after["done"] and after["remind_ts"] == t["remind_ts"]
    finally:
        c.delete(f"/api/todos/{t['id']}")


def test_repetitions_et_cas_restants_du_studio(tmp_path):
    if not NODE:
        pytest.skip("Node requis")
    shutil.copy(WORK_UI / "when.ts", tmp_path / "when.ts")
    (tmp_path / "essai.mts").write_text("""
import { parseWhen } from './when.ts';
const now = new Date(2026, 11, 15, 10, 30);
const w = (t: string) => { const r = parseWhen(t, now); return r ? [r.remindAt, r.recur ?? ''] : null; };
console.log(JSON.stringify([
  w('Sport tous les lundis 9h'), w('Vitamines tous les jours à 8h'), w('Loyer le 5 de chaque mois'),
  w('Standup en semaine à 9h30'), w('Arroser chaque semaine'), w('épisode 1:30 ce soir'),
  w('Ranger le 1er tiroir'), w('le 1er à 9h'), w('le 3 mars 2025'), w('le 12/12/2025'),
]));
""", encoding="utf-8")
    out = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts")],
                         capture_output=True, text=True, encoding="utf-8", timeout=60,
                         env={**os.environ, "TZ": "Europe/Paris"})
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == [
        ["2026-12-21T09:00", "semaine"], ["2026-12-16T08:00", "jour"], ["2027-01-05T09:00", "mois"],
        ["2026-12-16T09:30", "ouvres"], ["2026-12-22T09:00", "semaine"], ["2026-12-15T20:00", ""],
        None, ["2027-01-01T09:00", ""], None, None,
    ]


# ---------------------------------------------------------------- quatrième tour : relecture des nouveautés
def test_serie_sans_derive_apres_fin_de_mois_et_report():
    from datetime import datetime

    # 31 janvier mensuel : 28 février, puis de nouveau le 31 (le début de la série compte, pas la fois d'avant).
    assert work.next_occurrence("2026-02-28T09:00", "mois", datetime(2026, 2, 28, 10), anchor="2026-01-31T09:00") \
        == "2026-03-31T09:00"
    # Rappel quotidien de 9 h reporté à 10 h 07 : la fois suivante reste à 9 h.
    assert work.next_occurrence("2026-12-15T10:07", "jour", datetime(2026, 12, 15, 10, 30),
                                anchor="2026-12-10T09:00") == "2026-12-16T09:00"
    assert work.next_occurrence("2027-02-28T08:00", "an", datetime(2027, 3, 1), anchor="2024-02-29T08:00") \
        == "2028-02-29T08:00"


def test_tache_repetee_fait_deux_fois_annuler_et_echeance():
    t = work.todo_add(title="Série", remind_at="2099-01-05T09:00", due="2099-01-05", recur="semaine")
    try:
        with work._db() as db:
            db.execute("UPDATE todo SET reminded = 1 WHERE id = ?", (t["id"],))
        once = work.todo_update(t["id"], done=True)
        assert once["remind_at"] == "2099-01-12T09:00" and once["due"] == "2099-01-12"
        twice = work.todo_update(t["id"], done=True)   # notification restée affichée : pas de saut
        assert twice["remind_at"] == "2099-01-12T09:00"
        back = work.todo_update(t["id"], done=False)   # « Annuler » : la fois d'avant, rappel déjà donné compris
        assert back["remind_at"] == "2099-01-05T09:00" and back["due"] == "2099-01-05" and back["reminded"] == 1
        # Coché avec une date envoyée en même temps : la série l'emporte.
        with work._db() as db:
            db.execute("UPDATE todo SET recur_done_at = NULL WHERE id = ?", (t["id"],))
        mixed = work.todo_update(t["id"], done=True, remind_at="2099-03-01T09:00")
        assert mixed["remind_at"] == "2099-01-12T09:00"
        assert "recur_anchor" not in mixed and "recur_prev" not in mixed
    finally:
        work.todo_delete(t["id"])


def test_report_garde_la_serie():
    c = _client()
    t = c.post("/api/todos", json={"title": "Quotidien", "remind_at": "2099-01-05T09:00", "recur": "jour"}).json()
    try:
        c.patch(f"/api/todos/{t['id']}", json={"snooze_minutes": 67})
        with work._db() as db:
            assert db.execute("SELECT recur_anchor FROM todo WHERE id = ?", (t["id"],)).fetchone()[0] \
                == "2099-01-05T09:00"
    finally:
        c.delete(f"/api/todos/{t['id']}")


def test_ajout_hors_connexion_d_une_serie_passee():
    t = work.todo_add(title="Hors ligne", remind_at="2020-01-06T09:00", recur="semaine")
    try:
        assert t["remind_at"] > "2026-01-01" and t["remind_at"].endswith("09:00")
    finally:
        work.todo_delete(t["id"])


def test_titres_avec_emoji_lies():
    t = work.todo_add(title="👩‍💻 code 1️⃣")
    try:
        assert t["title"] == "👩‍💻 code 1️⃣"
    finally:
        work.todo_delete(t["id"])
    assert notes._clean_title("Projet 👩‍💻") == "Projet 👩‍💻"


def test_ecriture_memoire_garde_fins_de_ligne_et_droits(mem):
    f = mem / "w.md"
    f.write_bytes(b"un\r\ndeux\r\n")
    os.chmod(f, 0o600)
    assert macos_tools.memory_edit("w.md", "deux", "DEUX")["ok"]
    assert f.read_bytes() == b"un\r\nDEUX\r\n"
    if os.name != "nt":   # Windows n'a pas de droits Unix (600) à garder
        assert f.stat().st_mode & 0o777 == 0o600
        macos_tools.memory_write("w.md", "neuf", mode="overwrite")
        assert f.stat().st_mode & 0o777 == 0o600


def test_restauration_garde_la_sauvegarde_du_jour_et_les_reglages(donnees, tmp_path):
    from backend.memory import MemoryStore

    store = MemoryStore(donnees / "nova.sqlite3", tmp_path / "mem", "http://127.0.0.1:1", "x")
    store.kv_set("permission_mode", "ask")
    maintenance._DATABASES = ("nova.sqlite3",)   # remis par le fixture donnees à la fin
    try:
        first = maintenance.backup_now(store)
        store.kv_set("permission_mode", "unrestricted")
        before = sorted(p.name for p in (Path(first["path"])).rglob("*"))
        res = maintenance.restore(first["day"], ["conversations"], store)
        # La sauvegarde restaurée n'a pas été remplacée ; la copie de sécurité est à part.
        assert sorted(p.name for p in Path(first["path"]).rglob("*")) == before
        assert res["safety_day"] != first["day"] and "avant-restauration" in res["safety_day"]
        # Réglage actuel gardé (pas remis à l'ancien).
        assert store.kv_get("permission_mode") == "unrestricted"
        listed = maintenance.backups()
        assert not listed[0]["safety"] and listed[-1]["safety"]
        assert "avant restauration" in listed[-1]["label"]
    finally:
        store.close()


def test_restauration_des_taches_ne_relance_pas_les_vieux_rappels():
    t = work.todo_add(title="Vieux rappel", remind_at="2099-01-05T09:00")
    try:
        with work._db() as db:
            db.execute("UPDATE todo SET remind_ts = 1, reminded = 0 WHERE id = ?", (t["id"],))
        work.after_restore()
        with work._db() as db:
            assert db.execute("SELECT reminded FROM todo WHERE id = ?", (t["id"],)).fetchone()[0] == 1
    finally:
        work.todo_delete(t["id"])
