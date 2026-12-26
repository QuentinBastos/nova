"""Travail (todo, tickets) et entretien (sauvegardes, santé, mise à jour), relais du PC, bac à sable du shell."""

import asyncio
import os
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest

from backend import desktop, maintenance, oskit, updater, work
from backend.presence import Presence

ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------- bac à sable du shell (Linux)
def test_bwrap_refuse_par_le_noyau_retombe_sans_bac(monkeypatch):
    """bwrap installé mais refusé (conteneur, espaces de noms interdits) : pas de bac à sable annoncé."""
    monkeypatch.setattr(oskit, "IS_MAC", False)
    monkeypatch.setattr(oskit, "IS_LINUX", True)
    monkeypatch.setattr(oskit, "IS_WIN", False)
    monkeypatch.setattr(oskit.shutil, "which", lambda name, **kw: "/usr/bin/bwrap")
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(
        a, 1, "", "bwrap: No permissions to create new namespace\n"))
    oskit._bwrap_status.cache_clear()
    try:
        tool, why = oskit.shell_sandbox()
        assert tool is None and "refusé par le noyau" in why and "namespace" in why
        assert oskit.shell_argv("ls /", True)[0] != "bwrap"
        monkeypatch.setattr(subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a, 0, "", ""))
        oskit._bwrap_status.cache_clear()
        assert oskit.shell_sandbox() == ("bubblewrap", "")
    finally:
        oskit._bwrap_status.cache_clear()


# ---------------------------------------------------------------- fuseau
@pytest.mark.skipif(os.name == "nt", reason="base des fuseaux IANA absente sous Windows sans le paquet tzdata")
def test_fuseau_suit_tz(monkeypatch):
    """Docker : TZ règle datetime.now() (les rappels) ; /api/clock doit donner le même fuseau."""
    monkeypatch.setattr(oskit, "IS_WIN", False)
    monkeypatch.setenv("TZ", "America/New_York")
    assert oskit.timezone_name() == "America/New_York"
    monkeypatch.setenv("TZ", ":Europe/Paris")
    assert oskit.timezone_name() == "Europe/Paris"
    monkeypatch.setenv("TZ", "Pas/UnFuseau")
    assert oskit.timezone_name() != "Pas/UnFuseau"


# ---------------------------------------------------------------- notifications
@pytest.mark.parametrize("texte", ["-10 % chez le fournisseur", "- acheter du pain", "--help"])
def test_notify_send_texte_avec_tiret(monkeypatch, texte):
    seen = []

    async def fake_run(*argv, **kw):
        seen.append(argv)
        return 0, ""
    monkeypatch.setattr(oskit, "run", fake_run)
    assert asyncio.run(oskit._notify_linux("Rappel Nova", texte, "Glass", None))
    argv = list(seen[0])
    assert argv[argv.index("--") + 1:] == ["Rappel Nova", texte]


# ---------------------------------------------------------------- todo : rappels
def test_rappel_avec_decalage_converti_en_heure_locale():
    attendu = datetime.fromisoformat("2026-12-11T09:00:00+00:00").astimezone().strftime("%Y-%m-%dT%H:%M")
    assert work._norm_remind("2026-12-11T09:00:00Z") == attendu
    attendu = datetime.fromisoformat("2026-12-11T09:00:00+05:00").astimezone().strftime("%Y-%m-%dT%H:%M")
    assert work._norm_remind("2026-12-11T09:00:00+05:00") == attendu
    assert work._norm_remind("2026-12-11 09:30") == "2026-12-11T09:30"
    assert work._norm_remind("2026-12-11") == "2026-12-11T09:00"


# ---------------------------------------------------------------- tickets
def test_gh_absent_donne_une_erreur_lisible(monkeypatch):
    monkeypatch.setattr(work, "_gh", lambda: "/chemin/absent/gh-introuvable")
    with pytest.raises(RuntimeError, match="introuvable"):
        asyncio.run(work._run_gh("api", "rate_limit"))


def test_deux_etapes_cochees_coup_sur_coup(monkeypatch):
    """Chaque écriture relit puis réécrit tout le corps : sans verrou, la seconde efface la première."""
    body = {"v": "## Étapes\n- [ ] a\n- [ ] b\n- [ ] c"}

    async def fake_gh(*args, stdin=None):
        await asyncio.sleep(0.05)
        if args[:2] == ("issue", "view"):
            return work.json.dumps({"number": 7, "body": body["v"], "labels": [], "state": "OPEN"})
        if args[:2] == ("issue", "edit"):
            body["v"] = stdin
            return ""
        raise AssertionError(args)

    async def fake_get(number):
        return {"number": number}
    monkeypatch.setattr(work, "_run_gh", fake_gh)
    monkeypatch.setattr(work, "ticket_get", fake_get)

    async def both():
        await asyncio.gather(work.ticket_step(7, 0), work.ticket_step(7, 1), work.ticket_add_steps(7, ["d"]))
    asyncio.run(both())
    assert [(s["text"], s["done"]) for s in work.parse_steps(body["v"])] == [
        ("a", True), ("b", True), ("c", False), ("d", False)]


def test_tableau_perime_signale(monkeypatch):
    """GitHub refuse : l'ancien tableau est servi, mais marqué périmé avec l'erreur."""
    calls = {"n": 0}

    async def fake_graphql(query, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("API rate limit exceeded")
        return {"repository": {"open": {"nodes": [{"number": 3, "title": "Frais"}]}, "closed": {"nodes": []}}}
    monkeypatch.setattr(work, "_graphql", fake_graphql)
    monkeypatch.setattr(work, "_board_raw", None)
    monkeypatch.setattr(work, "board_stale", None)
    assert asyncio.run(work._board_nodes(14))[0]["title"] == "Frais"
    assert work.board_stale is None
    ok_at = work._board_ok_at
    work.invalidate_board()
    assert asyncio.run(work._board_nodes(14))[0]["title"] == "Frais"
    assert work.board_stale == (ok_at, "API rate limit exceeded")
    work.invalidate_board()
    asyncio.run(work._board_nodes(14))
    assert work.board_stale is None


def test_nom_de_fichier_trop_long(tmp_path):
    for name in ("n" * 300 + ".txt", "a.b" + "x" * 300, "é" * 200 + ".txt"):
        target = work._free_name(tmp_path, name)
        assert len(target.name.encode()) <= 255
        target.write_bytes(b"x")
        again = work._free_name(tmp_path, name)
        assert again != target and len(again.name.encode()) <= 255
    assert work._free_name(tmp_path, "rapport.pdf").name == "rapport.pdf"
    assert work._free_name(tmp_path, "n" * 300 + ".txt").suffix == ".txt"


def test_signal_au_studio_ne_bloque_pas_la_boucle(monkeypatch):
    """Dans le backend, l'outil tourne sur la boucle qui doit répondre au signal : il part d'un autre fil."""
    import urllib.request

    from mcp_servers import work_tools

    sent = threading.Event()

    def slow_urlopen(req, timeout=None):
        time.sleep(0.5)
        sent.set()
        raise OSError("coupé")
    monkeypatch.setattr(urllib.request, "urlopen", slow_urlopen)

    async def in_loop():
        t0 = time.monotonic()
        work_tools._changed("todo")
        return time.monotonic() - t0
    assert asyncio.run(in_loop()) < 0.3
    assert sent.wait(3)


# ---------------------------------------------------------------- entretien
def test_erreurs_recentes(monkeypatch, tmp_path):
    now = datetime.now()
    old = datetime.fromtimestamp(time.time() - 30 * 3600).strftime("%Y-%m-%d %H:%M:%S")
    recent = now.strftime("%Y-%m-%d %H:%M:%S")
    (tmp_path / "backend.log").write_text(
        f"{old} ERROR vieux\nTraceback (most recent call last):\nValueError: vieille trace\n"
        f"{recent} INFO GET /x 200\n{recent} ERROR récent\n", encoding="utf-8")
    (tmp_path / "ui.log").write_text(" ⨯ Error: ENOENT\nTypeError: fetch failed\nErrorBoundary rendered\n",
                                     encoding="utf-8")
    monkeypatch.setattr(maintenance, "_log_files", lambda: {"backend": tmp_path / "backend.log",
                                                            "ui": tmp_path / "ui.log"})
    lines = [e["line"] for e in maintenance.recent_errors(limit=10)]
    assert "Traceback (most recent call last):" not in lines and "ValueError: vieille trace" not in lines
    assert f"{recent} ERROR récent" in lines
    assert "⨯ Error: ENOENT" in lines and "TypeError: fetch failed" in lines
    assert "ErrorBoundary rendered" not in lines


def test_version_avec_references_empaquetees(monkeypatch, tmp_path):
    git = tmp_path / ".git"
    git.mkdir()
    (git / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (git / "packed-refs").write_text("# pack-refs with: peeled fully-peeled sorted\n"
                                     "693dd76aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa refs/heads/main\n", encoding="utf-8")
    monkeypatch.setattr(maintenance, "ROOT", tmp_path)
    assert maintenance._git_version() == "693dd76"
    (git / "refs" / "heads").mkdir(parents=True)
    (git / "refs" / "heads" / "main").write_text("0be69f1bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\n", encoding="utf-8")
    assert maintenance._git_version() == "0be69f1"


def test_deux_sauvegardes_en_meme_temps(data_dir):
    import sqlite3

    data_dir.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(data_dir / "tasks.db") as con:
        con.execute("CREATE TABLE IF NOT EXISTS t (x)")
        con.executemany("INSERT INTO t VALUES (?)", [("x" * 1000,)] * 2000)
    errors: list[BaseException] = []

    def go():
        try:
            maintenance.backup_now()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
    threads = [threading.Thread(target=go) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    day = datetime.now().strftime("%Y-%m-%d")
    assert (maintenance.backups_dir() / day / "tasks.db").is_file()
    assert [p.name for p in maintenance.backups_dir().iterdir() if p.name.startswith(".")] == []


# ---------------------------------------------------------------- mise à jour
def test_mise_a_jour_refusee_pendant_une_session(monkeypatch):
    monkeypatch.setattr(updater, "supported", lambda: (True, ""))
    monkeypatch.setattr(updater, "dirty", lambda: False)
    launched = []
    monkeypatch.setattr(updater.subprocess, "Popen", lambda *a, **kw: launched.append(a))
    with pytest.raises(RuntimeError, match="travaille encore"):
        updater.launch("update", lambda: "1 tâche (dont 1 session Claude Code)")
    assert launched == []


def test_consigne_docker_dit_git_pull(monkeypatch, tmp_path):
    monkeypatch.setattr(updater.oskit, "IS_WIN", False)
    monkeypatch.setattr(updater, "ROOT", tmp_path)
    ok, why = updater.supported()
    assert not ok and "git pull" in why and "--build" in why


@pytest.mark.skipif(not shutil.which("git") or not shutil.which("bash"), reason="git et bash requis")
@pytest.mark.skipif(os.name == "nt", reason="scripts/update.sh : macOS et Linux seulement")
def test_retour_arriere_garde_les_modifications(tmp_path):
    """Un fichier suivi modifié pendant le build (session Claude) n'est pas effacé par le retour arrière."""
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "NOVA_UPDATE_NO_RESTART": "1", "NOVA_DATA_DIR": str(tmp_path / "data")}

    def git(*args, cwd):
        subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True)
    origin, clone = tmp_path / "origin", tmp_path / "clone"
    origin.mkdir()
    git("init", "-q", "-b", "main", cwd=origin)
    (origin / "app.py").write_text("v1\n", encoding="utf-8")
    git("add", ".", cwd=origin)
    git("commit", "-qm", "v1", cwd=origin)
    git("clone", "-q", str(origin), str(clone), cwd=tmp_path)
    (origin / "app.py").write_text("v1\nv2\n", encoding="utf-8")
    git("commit", "-qam", "v2", cwd=origin)
    (clone / "scripts").mkdir()
    shutil.copy(ROOT / "scripts" / "update.sh", clone / "scripts" / "update.sh")
    (clone / ".venv" / "bin").mkdir(parents=True)
    fake = clone / ".venv" / "bin" / "python"
    # Le build échoue ; au premier passage, « Claude » modifie un fichier suivi.
    fake.write_text('#!/bin/bash\nd="$(dirname "$0")/../.."\n'
                    'if [[ ! -f "$d/.fait" ]]; then echo "travail de Claude" >> "$d/app.py"; touch "$d/.fait"; fi\n'
                    "exit 1\n", encoding="utf-8")
    fake.chmod(0o755)
    (clone / ".git" / "info" / "exclude").write_text(".venv/\n.fait\nscripts/\n", encoding="utf-8")
    r = subprocess.run(["bash", "scripts/update.sh"], cwd=clone, env=env, capture_output=True, timeout=120)
    assert r.returncode == 1
    assert (clone / "app.py").read_text(encoding="utf-8") == "v1\n"
    stash = subprocess.run(["git", "stash", "show", "-p"], cwd=clone, env=env, capture_output=True, text=True)
    assert "+travail de Claude" in stash.stdout
    assert "git stash" in (tmp_path / "data" / "update-status.json").read_text(encoding="utf-8")


# ---------------------------------------------------------------- présence du PC vue du relais
def _run_presence(monkeypatch, capsys, outputs: dict[str, str], connect_error: type[BaseException] | None,
                  ping_ok: bool = False) -> str:
    import socket

    def fake_run(cmd, **kw):
        if cmd[0] == "ping":
            return subprocess.CompletedProcess(cmd, 0 if ping_ok else 1, b"", b"")
        if cmd[0] not in outputs:
            raise FileNotFoundError(cmd[0])
        return subprocess.CompletedProcess(cmd, 0, outputs[cmd[0]], "")

    class FakeSocket:
        def settimeout(self, t):
            pass

        def connect(self, addr):
            if connect_error:
                raise connect_error()

        def close(self):
            pass
    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(socket, "socket", FakeSocket)
    exec(desktop._PRESENCE % "aa:0b:cc:dd:0e:ff", {})  # noqa: S102 - le script envoyé au relais
    return capsys.readouterr().out.strip()


def test_presence_relais_linux_et_mac(monkeypatch, capsys):
    linux = {"ip": "192.168.1.20 dev eth0 lladdr aa:0b:cc:dd:0e:ff STALE\n"}
    mac = {"arp": "? (192.168.1.20) at aa:b:cc:dd:e:ff on en0 ifscope [ethernet]\n"}
    assert _run_presence(monkeypatch, capsys, linux, ConnectionRefusedError) == "on"
    assert _run_presence(monkeypatch, capsys, mac, ConnectionRefusedError) == "on"   # relais macOS, sans ip
    assert _run_presence(monkeypatch, capsys, mac, TimeoutError) == "off"
    assert _run_presence(monkeypatch, capsys, mac, TimeoutError, ping_ok=True) == "on"  # pare-feu Windows
    assert _run_presence(monkeypatch, capsys, {"arp": ""}, TimeoutError) == "unknown"


# ---------------------------------------------------------------- passe 2
@pytest.mark.skipif(not Path("/bin/zsh").exists(), reason="zsh absent")
def test_shell_de_lecture_sans_qualificatif_de_glob(monkeypatch, tmp_path):
    """Lecture : « ls *(e:'commande':) » n'exécute rien, même sans bac à sable."""
    monkeypatch.setattr(oskit, "IS_WIN", False)
    monkeypatch.setattr(oskit, "shell_sandbox", lambda: (None, ""))
    (tmp_path / "a").touch()
    argv = oskit.shell_argv(f"ls *(e:'touch {tmp_path}/pris':)", True)
    assert argv[:4] == ["/bin/zsh", "-f", "-o", "nobareglobqual"]
    subprocess.run(argv, cwd=tmp_path, capture_output=True, timeout=10)
    assert not (tmp_path / "pris").exists()
    assert oskit.shell_argv("ls", False) == ["/bin/zsh", "-c", "ls"]   # commandes validées : shell normal


def test_bac_a_sable_mac_refuse_l_api_locale(monkeypatch):
    from backend.config import settings

    monkeypatch.setattr(oskit, "IS_WIN", False)
    monkeypatch.setattr(oskit, "shell_sandbox", lambda: ("sandbox-exec", ""))
    monkeypatch.setattr(settings.server, "port", 8499)
    monkeypatch.setattr(settings.server, "ui_url", "http://127.0.0.1:8431/")
    argv = oskit.shell_argv("ls", True)
    assert argv[:2] == ["/usr/bin/sandbox-exec", "-p"] and argv[2].startswith(oskit._MAC_SANDBOX)
    assert '(deny network-outbound (remote tcp "localhost:8499"))' in argv[2]
    assert '(deny network-outbound (remote tcp "localhost:8431"))' in argv[2]


def test_journal_le_plus_recent_des_deux_dossiers(monkeypatch, tmp_path):
    from backend.config import settings

    home, data = tmp_path / "home", tmp_path / "data"
    mac_logs, logs = home / "Library" / "Logs" / "Nova", data / "logs"
    mac_logs.mkdir(parents=True)
    logs.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(settings, "data_dir", str(data))
    (mac_logs / "backend.log").write_text("ancien\n", encoding="utf-8")
    (logs / "backend.log").write_text("récent\n", encoding="utf-8")
    (mac_logs / "ui.log").write_text("seul\n", encoding="utf-8")
    os.utime(mac_logs / "backend.log", (time.time() - 3 * 86400,) * 2)
    files = maintenance._log_files()
    assert files == {"backend": logs / "backend.log", "ui": mac_logs / "ui.log"}
    os.utime(logs / "backend.log", (time.time() - 5 * 86400,) * 2)
    assert maintenance._log_files()["backend"] == mac_logs / "backend.log"


def test_sante_dit_si_des_journaux_existent(monkeypatch, data_dir):
    async def no_quota():
        return None
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(maintenance, "github_quota", no_quota)
    monkeypatch.setattr(maintenance, "_log_files", lambda: {})
    assert asyncio.run(maintenance.health())["logs_found"] is False


def _desktop(monkeypatch, tmp_path, enabled=True):
    from backend.config import DesktopNodeCfg

    cfg = DesktopNodeCfg(label="Tour de jeu", tailscale_ip="100.64.0.9" if enabled else "",
                         power_token_file=str(tmp_path / "absent"))
    cfg.wol.mac_address, cfg.wol.ssh_relay, cfg.wol.boot_timeout_s = "aa:bb:cc:dd:ee:ff", "relais", 0
    monkeypatch.delenv("NOVA_POWER_TOKEN", raising=False)
    stages = []

    class Router:
        s = type("S", (), {"desktop": cfg})()

        desktop_woken_by_nova = False
        presence = Presence()

        async def check(self, *_a, **_kw):
            return type("H", (), {"online": False})()

        async def power_agent_alive(self, force=False):
            return False

        async def broadcast(self, event):
            if event.get("type") == "wake_progress":
                stages.append((event["pct"], event["stage"]))
            elif event.get("type") == "status":
                stages.append(("status", event["awake_offline"]))

        async def status_payload(self, force=False):
            return {"type": "status", "awake_offline": power.status_extra()["awake_offline"]}

    async def no_progress(_event):
        return None

    async def relay(*_a):
        return True, ""

    async def present(*_a):
        return True
    monkeypatch.setattr(desktop, "report_progress", no_progress)
    monkeypatch.setattr(desktop, "send_local", lambda *a: [])
    monkeypatch.setattr(desktop, "send_via_ssh_relay", relay)
    monkeypatch.setattr(desktop, "lan_presence_via_relay", present)
    monkeypatch.setattr(desktop.shutil, "which", lambda name, **kw: "/usr/bin/ssh")
    power = desktop.DesktopPower(Router())
    return power, stages


def test_reveil_allume_hors_tailscale_reste_affiche(monkeypatch, tmp_path):
    power, stages = _desktop(monkeypatch, tmp_path)

    async def go():
        result = await power.wake()
        return result, power.status_extra()
    result, extra = asyncio.run(go())
    assert result.get("awake_offline") and extra["awake_offline"] is True
    assert (88, "Vérification sur le réseau de la maison…") in stages
    assert stages[-2] == (0, "")                  # la barre de réveil se libère
    assert stages[-1] == ("status", True)         # « Allumé, hors Tailscale » diffusé tout de suite
    power.s.tailscale_ip = ""
    assert "Tour de jeu non configuré" in asyncio.run(power.wake())["error"]
    assert power.status_extra()["awake_offline"] is False   # un nouveau réveil efface l'état


def test_reveil_sans_reponse_libere_la_barre(monkeypatch, tmp_path):
    power, stages = _desktop(monkeypatch, tmp_path)

    async def absent(*_a):
        return False
    monkeypatch.setattr(desktop, "lan_presence_via_relay", absent)
    result = asyncio.run(power.wake())
    assert "n'a pas répondu" in result["error"] and not result.get("awake_offline")
    assert stages[-1] == (0, "") and power.status_extra()["awake_offline"] is False


def test_messages_du_pc_portent_son_nom(monkeypatch, tmp_path):
    power, _ = _desktop(monkeypatch, tmp_path, enabled=False)
    assert asyncio.run(power.sleep())["error"] == "Tour de jeu non configuré"
    assert asyncio.run(power.warmup())["error"] == "Tour de jeu hors ligne"


def test_separateur_unicode_dans_une_etape_et_corps_windows(monkeypatch):
    """U+2028 (séparateur de ligne, collé depuis un traitement de texte) dans une étape, corps en CRLF : l'étape reste
    une, et cocher une étape ne réécrit rien d'autre du corps."""
    original = "Contexte\u2028suite\r\n\r\n## Étapes\r\n- [ ] Lire le cahier\u2028des charges\r\n- [ ] Écrire\x0cle code\r\n"
    body = {"v": original}

    async def fake_gh(*args, stdin=None):
        if args[:2] == ("issue", "view"):
            return work.json.dumps({"number": 7, "body": body["v"], "labels": [], "state": "OPEN"})
        if args[:2] == ("issue", "edit"):
            body["v"] = stdin
            return ""
        raise AssertionError(args)

    async def fake_get(number):
        return {"number": number}
    monkeypatch.setattr(work, "_run_gh", fake_gh)
    monkeypatch.setattr(work, "ticket_get", fake_get)
    assert [s["text"] for s in work.parse_steps(original)] == ["Lire le cahier\u2028des charges", "Écrire\x0cle code"]
    asyncio.run(work.ticket_step(7, 1, text="Écrire\x0cle code"))
    assert body["v"] == original.replace("- [ ] Écrire", "- [x] Écrire")


def _gh_lent(monkeypatch, listed, label_first=False):
    calls: list[str] = []
    state = {"label": label_first}
    monkeypatch.setattr(work, "_LATE_WAIT_S", 0)

    async def fake_gh(*args, stdin=None):
        calls.append(" ".join(args[:2]))
        if args[:2] == ("issue", "create"):
            if state["label"]:
                state["label"] = False
                raise RuntimeError("could not add label: 'plan' not found")
            raise work.GhTimeout("gh : délai dépassé (GitHub ne répond pas)")
        if args[:2] == ("label", "create"):
            return ""
        if args[:2] == ("issue", "list"):
            return work.json.dumps(listed)
        raise AssertionError(args)

    async def fake_reread(number):
        return {"number": number}
    monkeypatch.setattr(work, "_run_gh", fake_gh)
    monkeypatch.setattr(work, "ticket_reread", fake_reread)
    return calls


def _maintenant():
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def test_ticket_cree_malgre_le_delai_rendu_sans_doublon(monkeypatch):
    """gh tué au bout de 30 s alors que GitHub avait créé le ticket : il est rendu (avec un mot), pas une erreur qui
    ferait recréer un doublon. Même titre mais autre texte, ou trop ancien : pas lui ; deux pareils : le plus ancien."""
    now = _maintenant()
    calls = _gh_lent(monkeypatch, [
        {"number": 44, "title": "Corriger le menu", "body": "Le menu déborde", "createdAt": now},
        {"number": 43, "title": "Corriger le menu", "body": "autre chose", "createdAt": now},
        {"number": 42, "title": "Corriger le menu", "body": "Le menu déborde", "createdAt": now},
        {"number": 41, "title": "Corriger le menu", "body": "Le menu déborde", "createdAt": "2020-01-01T00:00:00Z"}])
    out = asyncio.run(work.ticket_create("Corriger le menu", "Le menu déborde"))
    assert out["number"] == 42 and "en retard" in out["warning"]
    assert calls.count("issue create") == 1


def test_ticket_introuvable_apres_le_delai_dit_de_verifier(monkeypatch):
    calls = _gh_lent(monkeypatch, [{"number": 7, "title": "Corriger le menu", "body": "",
                                    "createdAt": "2020-01-01T00:00:00Z"}])
    with pytest.raises(work.GhTimeout, match="regarde le tableau"):
        asyncio.run(work.ticket_create("Corriger le menu"))
    assert calls.count("issue list") == work._LATE_TRIES


def test_ticket_en_retard_rattache_a_son_parent(monkeypatch):
    _gh_lent(monkeypatch, [{"number": 42, "title": "Sous-tâche", "body": "", "createdAt": _maintenant()}])
    linked: list[tuple] = []

    async def node_ids(*n):
        return None

    async def link(number, other, kind):
        linked.append((number, other, kind))
        return {"number": number}
    monkeypatch.setattr(work, "_node_ids", node_ids)
    monkeypatch.setattr(work, "ticket_link", link)
    out = asyncio.run(work.ticket_create("Sous-tâche", parent=7))
    assert linked == [(42, 7, "parent")] and "en retard" in out["warning"]


def test_delai_apres_creation_d_une_etiquette_rattrape(monkeypatch):
    calls = _gh_lent(monkeypatch, [{"number": 9, "title": "Plan", "body": "", "createdAt": _maintenant()}],
                     label_first=True)
    out = asyncio.run(work.ticket_create("Plan", labels=["plan"]))
    assert out["number"] == 9 and calls.count("issue create") == 2


def test_reveil_windows_sans_ollama(monkeypatch, tmp_path):
    """Windows a démarré, pas Ollama : ni « resté sans réponse », ni « à allumer sur place »."""
    power, _stages = _desktop(monkeypatch, tmp_path)
    power.router.presence = Presence()
    reponses = iter([False])

    async def alive(force=False):
        return next(reponses, True)
    monkeypatch.setattr(power.router, "power_agent_alive", alive)
    result = asyncio.run(power.wake())
    assert "Ollama n'y répond pas" in result["error"] and not power.router.presence.wake_failed
    assert power.router.presence.waking is False


def test_reveil_quand_tailscale_est_arrete_ici(monkeypatch, tmp_path):
    """Dit tout de suite, sans attendre deux minutes ni accuser le PC."""
    power, stages = _desktop(monkeypatch, tmp_path)
    power.router.presence = Presence()

    async def souci(_ip):
        return "Tailscale est arrêté sur cette machine"
    monkeypatch.setattr(desktop.oskit, "tailscale_problem", souci)
    result = asyncio.run(power.wake())
    assert result == {"ok": False, "error": "Tailscale est arrêté sur cette machine. Rallume-le, puis réessaie"}
    assert not stages and not power.router.presence.wake_failed
