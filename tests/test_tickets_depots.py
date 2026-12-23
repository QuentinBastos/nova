"""Tickets : références vers un autre dépôt, changement de dépôt sans mélange, corps réécrit seulement s'il n'a pas
changé depuis sa lecture, blocages en boucle refusés. Jamais de vrai GitHub : `gh` et GraphQL sont simulés."""

import asyncio
import json
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from backend import work
from backend.config import settings
from mcp_servers import work_tools

ROOT = Path(__file__).resolve().parent.parent
WORK_UI = ROOT / "livekit_app" / "components" / "studio" / "work"
NODE = shutil.which("node")


def _client() -> TestClient:
    from backend.main import app

    return TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420", headers={"X-Nova": "1"})


@pytest.fixture
def depot(monkeypatch):
    """Dépôt des tickets « moi/nova », tickets activés, migrations à refaire."""
    monkeypatch.setattr(work, "REPO", "moi/nova")
    monkeypatch.setattr(work, "_migrated", set())
    monkeypatch.setattr(type(settings.work), "enabled", property(lambda self: True), raising=False)
    with work._db() as con:
        con.execute("DELETE FROM todo")
    yield
    with work._db() as con:
        con.execute("DELETE FROM todo")


def _ref(n, state="OPEN", repo=None):
    node = {"number": n, "title": f"T{n}", "state": state, "labels": {"nodes": []},
            "url": f"https://github.com/{repo or 'moi/nova'}/issues/{n}"}
    if repo is not False:
        node["repository"] = {"nameWithOwner": repo or "moi/nova"}
    return node


def _node(n, state="OPEN", blocked_by=(), parent=None):
    return {"number": n, "title": f"T{n}", "state": state, "body": "", "labels": {"nodes": []},
            "url": f"https://github.com/moi/nova/issues/{n}", "parent": parent,
            "subIssuesSummary": {"total": 0, "completed": 0},
            "blockedBy": {"nodes": list(blocked_by)}}


# ---------------------------------------------------------------- 1. références vers un autre dépôt
def test_reference_d_un_autre_depot_marquee(depot):
    row = work._board_row(_node(12, blocked_by=[_ref(3, repo="autre/depot"), _ref(4)],
                                parent=_ref(9, repo="Autre/Depot")), {})
    ext, local = row["blocked_by"]
    assert ext["external"] and ext["label"] == "autre/depot#3"
    assert ext["url"] == "https://github.com/autre/depot/issues/3"
    assert not local["external"] and local["label"] == "#4"
    assert row["parent"]["external"] and row["parent"]["label"] == "Autre/Depot#9"
    assert row["blocked"]
    # Même dépôt écrit avec une autre casse : pas externe. Ancien cache sans dépôt : du dépôt actuel.
    assert not work._rel(_ref(5, repo="MOI/Nova"))["external"]
    assert not work._rel(_ref(6, repo=False))["external"]


def test_bloque_par_un_ticket_externe_ouvert_compte(depot, monkeypatch):
    raw = [_node(1, blocked_by=[_ref(3, repo="autre/depot")]),
           _node(2, blocked_by=[_ref(3, state="CLOSED", repo="autre/depot")])]
    monkeypatch.setattr(work, "_board_raw", (0.0, raw))
    monkeypatch.setattr(work, "_board_repo", "moi/nova")
    assert work.attention_count() == 1
    rows = [work._board_row(json.loads(json.dumps(n)), {}) for n in raw]
    assert [r["blocked"] for r in rows] == [True, False]


def test_parse_ref():
    work_repo = work.REPO
    assert work.parse_ref(12) == (None, 12)
    assert work.parse_ref("#12") == (None, 12)
    assert work.parse_ref("autre/depot#3") == ("autre/depot", 3)
    assert work.parse_ref("https://github.com/autre/depot/issues/3") == ("autre/depot", 3)
    if work_repo:
        assert work.parse_ref(f"{work_repo}#4") == (None, 4)
    for bad in ("autre#3", "x y", "#0", "-3"):
        with pytest.raises(ValueError):
            work.parse_ref(bad)


@pytest.fixture
def graphql(monkeypatch):
    """GraphQL simulé : identifiants des tickets, mutations notées, tableau fourni par le test."""
    calls: list[tuple[str, dict]] = []
    board: list[dict] = []

    async def fake(query, **variables):
        calls.append((query, variables))
        if query.startswith("mutation"):
            return {}
        if "issue(number:$k)" in query:
            if variables["k"] == 404:
                return {"repository": {"issue": None}}
            return {"repository": {"issue": {"id": f"EXT{variables['k']}"}}}
        return {"repository": {f"i{n}": {"id": f"ID{n}"} for n in range(1, 50)}}

    async def nodes(closed_days):
        return board

    async def fake_get(number):
        return {"number": number}
    monkeypatch.setattr(work, "_graphql", fake)
    monkeypatch.setattr(work, "_board_nodes", nodes)
    monkeypatch.setattr(work, "ticket_get", fake_get)
    return calls, board


def test_lier_et_delier_un_ticket_d_un_autre_depot(depot, graphql):
    calls, _ = graphql
    asyncio.run(work.ticket_link(12, "autre/depot#3", "bloqué par"))
    (_q, v), (m, _) = calls[-2], calls[-1]
    assert v == {"o": "autre", "n": "depot", "k": 3}
    assert 'addBlockedBy(input:{issueId:"ID12", blockingIssueId:"EXT3"})' in m
    asyncio.run(work.ticket_link(12, "autre/depot#3", "bloqué par", remove=True))
    assert 'removeBlockedBy(input:{issueId:"ID12", blockingIssueId:"EXT3"})' in calls[-1][0]
    # Jamais le #3 d'ici à la place de celui de l'autre dépôt.
    assert not any("ID3" in q for q, _ in calls)
    with pytest.raises(ValueError, match="autre/depot#404 introuvable"):
        asyncio.run(work.ticket_link(12, "autre/depot#404", "bloqué par"))
    with pytest.raises(ValueError, match="illisible"):
        asyncio.run(work.ticket_link(12, "pas un ticket", "bloqué par"))
    assert work.ticket_activity(12)[0]["action"] == "lien retiré (bloqué par autre/depot#3)"


def test_lien_externe_par_le_studio(depot, graphql, monkeypatch):
    calls, _ = graphql
    monkeypatch.setattr(work, "_run_gh", _no_gh)
    r = _client().patch("/api/tickets/12", json={"link": "autre/depot#3", "link_kind": "bloque", "unlink": True})
    assert r.status_code == 200
    assert 'removeBlockedBy(input:{issueId:"EXT3", blockingIssueId:"ID12"})' in calls[-1][0]


async def _no_gh(*a, **k):
    raise RuntimeError("gh simulé")


# ---------------------------------------------------------------- 2. changement de dépôt sans mélange
def test_cache_du_tableau_d_un_autre_depot_ignore(depot, monkeypatch):
    f = work._board_file()
    f.write_text(json.dumps({"repo": "ancien/depot", "nodes": [_node(1, blocked_by=[_ref(2)])]}))
    assert work._load_board_cache() is None
    f.write_text(json.dumps([_node(1)]))                      # ancien format, sans dépôt
    assert work._load_board_cache() is None
    f.write_text(json.dumps({"repo": "Moi/Nova", "nodes": [_node(1)]}))
    assert work._load_board_cache()[1][0]["number"] == 1
    f.unlink()
    # Tableau en mémoire de l'ancien dépôt : pas compté dans la pastille, pas servi.
    monkeypatch.setattr(work, "_board_raw", (9e18, [_node(1, blocked_by=[_ref(2)])]))
    monkeypatch.setattr(work, "_board_repo", "ancien/depot")
    assert work.attention_count() == 0
    asked = []

    async def graphql(q, **v):
        asked.append(v)
        return {"repository": {"open": {"nodes": [_node(7)]}, "closed": {"nodes": []}}}
    monkeypatch.setattr(work, "_graphql", graphql)
    nodes = asyncio.run(work._board_nodes(14))
    assert [n["number"] for n in nodes] == [7] and asked[0]["o"] == "moi" and asked[0]["n"] == "nova"
    saved = json.loads(work._board_file().read_text())
    assert saved["repo"] == "moi/nova"
    work._board_file().unlink()


def test_fichiers_joints_ranges_par_depot(depot, monkeypatch):
    root = settings.data_path / "work-files"
    legacy = root / "ticket-5"
    legacy.mkdir(parents=True, exist_ok=True)
    (legacy / "log.txt").write_text("avant")
    # Déjà un dossier du même ticket sous le dépôt : fusion, le nom pris est renuméroté.
    mine = root / "moi__nova" / "ticket-5"
    mine.mkdir(parents=True, exist_ok=True)
    (mine / "log.txt").write_text("deja")
    names = sorted(f["name"] for f in work.ticket_files(5))
    assert names == ["log (2).txt", "log.txt"]
    assert not legacy.exists()
    assert work.files_dir(5) == mine
    # Autre dépôt : ses tickets #5 n'ont pas ces fichiers, et rien n'est déplacé une seconde fois.
    monkeypatch.setattr(work, "REPO", "autre/depot")
    assert work.ticket_files(5) == []
    saved = work.ticket_save_file(5, "capture.png", b"x")
    assert "/autre__depot/ticket-5/" in saved["path"].replace("\\", "/")
    shutil.rmtree(root)


def test_journal_d_activite_par_depot(depot, monkeypatch):
    with work._activity_db() as con:
        con.execute("DELETE FROM ticket_activity")
        # Ligne d'avant la colonne repo (vide) : rattachée au dépôt actuel une fois.
        con.execute("INSERT INTO ticket_activity (ticket, actor, action, at, repo) VALUES (8, 'studio', 'vieux', "
                    "strftime('%s','now'), '')")
    monkeypatch.setattr(work, "_migrated", set())
    assert [a["action"] for a in work.ticket_activity(8)] == ["vieux"]
    work.record_activity(8, "nouveau", "studio")
    assert [a["action"] for a in work.ticket_activity(8)] == ["nouveau", "vieux"]
    monkeypatch.setattr(work, "REPO", "autre/depot")
    assert work.ticket_activity(8) == [] and 8 not in work.last_activity_map()
    work.record_activity(8, "ailleurs", "studio")
    assert [a["action"] for a in work.ticket_activity(8)] == ["ailleurs"]
    monkeypatch.setattr(work, "REPO", "moi/nova")
    assert work.last_activity_map()[8]["action"] == "nouveau"


def test_journal_d_avant_la_colonne_depot(depot, tmp_path, monkeypatch):
    """Base d'avant (table sans colonne repo) : la colonne est ajoutée et le journal rattaché au dépôt."""
    monkeypatch.setattr(settings, "data_dir", str(tmp_path), raising=False)
    if settings.data_path != tmp_path:
        pytest.skip("dossier de données non modifiable ici")
    con = sqlite3.connect(tmp_path / "tasks.db")
    con.execute("CREATE TABLE ticket_activity (id INTEGER PRIMARY KEY AUTOINCREMENT, ticket INTEGER NOT NULL, "
                "actor TEXT NOT NULL, action TEXT NOT NULL, at REAL NOT NULL)")
    con.execute("INSERT INTO ticket_activity (ticket, actor, action, at) VALUES (4, 'nova', 'ancien', 1e10)")
    con.commit()
    con.close()
    assert [a["action"] for a in work.ticket_activity(4)] == ["ancien"]


def test_taches_liees_a_un_ticket_du_bon_depot(depot, monkeypatch):
    t = work.todo_add("Relire", ticket=12)
    with work._db() as con:
        assert con.execute("SELECT ticket_repo FROM todo WHERE id=?", (t["id"],)).fetchone()[0] == "moi/nova"
        # Tâche d'avant (sans dépôt) : rattachée au dépôt actuel à la première lecture.
        con.execute("INSERT INTO todo (title, ticket, created_at, updated_at) VALUES ('Vieille', 13, 0, 0)")
    monkeypatch.setattr(work, "_migrated", set())
    rows = {r["title"]: r for r in work.todo_list()}
    assert rows["Relire"]["ticket"] == 12 and rows["Vieille"]["ticket"] == 13
    assert work._open_todos_map() == {12: 1, 13: 1}
    # Dépôt changé : plus de pastille #12 (elle ouvrirait le #12 du nouveau dépôt), mais la trace reste.
    monkeypatch.setattr(work, "REPO", "autre/depot")
    rows = {r["title"]: r for r in work.todo_list()}
    assert rows["Relire"]["ticket"] is None and rows["Relire"]["ticket_elsewhere"] == "moi/nova#12"
    assert work._open_todos_map() == {}
    # Lien refait dans le nouveau dépôt : le sien.
    again = work.todo_update(t["id"], ticket=12)
    assert again["ticket"] == 12 and again["ticket_elsewhere"] is None
    assert work._open_todos_map() == {12: 1}


# ---------------------------------------------------------------- 3. corps réécrit seulement s'il n'a pas changé
@pytest.fixture
def gh(monkeypatch):
    calls = []
    state = {"body": "- [ ] a\n- [ ] b"}

    async def fake_gh(*args, stdin=None):
        calls.append(args)
        if args[:2] == ("issue", "view"):
            return json.dumps({"number": 7, "body": state["body"], "state": "OPEN", "labels": []})
        if args[:2] == ("issue", "edit") and stdin is not None:
            state["body"] = stdin
        return ""

    async def fake_get(number):
        return {"number": number, "body": state["body"], "version": work.body_version(state["body"])}
    monkeypatch.setattr(work, "_run_gh", fake_gh)
    monkeypatch.setattr(work, "ticket_get", fake_get)
    return calls, state


def test_corps_reecrit_refuse_si_le_ticket_a_change(gh):
    calls, state = gh
    lu = asyncio.run(work.ticket_get(7))["version"]
    asyncio.run(work.ticket_step(7, 0, True, "a"))            # cochée dans le Studio entre-temps
    n = len(calls)
    with pytest.raises(work.TicketConflict) as err:
        asyncio.run(work.ticket_edit(7, title="Nouveau titre", body="- [ ] a\n- [ ] b\n- [ ] c",
                                     expected_version=lu))
    assert str(err.value) == "Le ticket a changé depuis ta lecture : relis-le (ticket_get) puis recommence"
    assert isinstance(err.value, ValueError)
    assert state["body"] == "- [x] a\n- [ ] b"                # l'étape cochée n'est pas défaite
    assert not any(a[:2] == ("issue", "edit") for a in calls[n:])   # ni titre ni corps écrits
    relu = asyncio.run(work.ticket_get(7))["version"]
    asyncio.run(work.ticket_edit(7, body="- [x] a\n- [ ] b\n- [ ] c", expected_version=relu))
    assert state["body"] == "- [x] a\n- [ ] b\n- [ ] c"
    # Sans version (anciens clients) : écrit comme avant.
    asyncio.run(work.ticket_edit(7, body="libre"))
    assert state["body"] == "libre"


def test_version_rendue_par_ticket_get(monkeypatch):
    issue = {**_node(7), "id": "X", "body": "- [ ] a", "createdAt": "", "updatedAt": "",
             "subIssues": {"nodes": []}, "blocking": {"nodes": [_ref(3, repo="autre/depot")]},
             "comments": {"nodes": []}, "closedByPullRequestsReferences": {"nodes": []},
             "timelineItems": {"nodes": []}}

    async def graphql(q, **v):
        return {"repository": {"issue": json.loads(json.dumps(issue))}}
    monkeypatch.setattr(work, "_graphql", graphql)
    out = asyncio.run(work.ticket_get(7))
    assert out["version"] == work.body_version("- [ ] a") != work.body_version("- [x] a")
    assert work.body_version("a\r\nb") == work.body_version("a\nb")
    assert out["blocking"][0]["external"] and out["blocking"][0]["label"] == "autre/depot#3"


def test_corps_par_le_studio_409_et_outil_mcp(gh, monkeypatch):
    _, state = gh
    c = _client()
    r = c.patch("/api/tickets/7", json={"body": "neuf", "expected_version": "0000"})
    assert r.status_code == 409 and r.json()["detail"].startswith("Le ticket a changé depuis ta lecture")
    v = work.body_version(state["body"])
    assert c.patch("/api/tickets/7", json={"body": "neuf", "expected_version": v}).status_code == 200
    assert state["body"] == "neuf"
    # L'outil MCP de Claude passe la version (paramètre documenté).
    monkeypatch.setattr(work_tools, "_changed", lambda *a, **k: None)
    fn = getattr(work_tools.ticket_edit, "fn", work_tools.ticket_edit)
    with pytest.raises(ValueError, match="relis-le"):
        asyncio.run(fn(number=7, body="autre", expected_version=v))
    asyncio.run(fn(number=7, body="autre", expected_version=work.body_version("neuf")))
    assert state["body"] == "autre"
    import inspect
    doc = str(inspect.signature(fn).parameters["expected_version"].annotation)
    assert "ticket_get" in doc


# ---------------------------------------------------------------- 4. blocages en boucle
def test_blocage_en_boucle_refuse(depot, graphql):
    calls, board = graphql
    board[:] = [_node(5), _node(7, blocked_by=[_ref(8)]), _node(8, blocked_by=[_ref(5)]),
                _node(9, state="CLOSED", blocked_by=[_ref(5)])]
    # 5 bloqué par 7, alors que 7 attend 8 qui attend 5 : boucle.
    with pytest.raises(ValueError, match="boucle de blocages") as err:
        asyncio.run(work.ticket_link(5, 7, "bloqué par"))
    assert "#5 attendrait #7, qui attend #8, qui attend #5" in str(err.value)
    # Même lien dit dans l'autre sens (« 7 bloque 5 ») : refusé aussi.
    with pytest.raises(ValueError, match="boucle"):
        asyncio.run(work.ticket_link(7, 5, "bloque"))
    # Lien direct inverse : 8 attend 5, « 5 bloqué par 8 » ferait une boucle.
    with pytest.raises(ValueError, match="boucle"):
        asyncio.run(work.ticket_link(5, 8, "bloqué par"))
    assert not any(q.startswith("mutation") for q, _ in calls)
    # Sans boucle : accepté. Un ticket fermé ne compte pas ; retirer un lien est toujours permis.
    asyncio.run(work.ticket_link(8, 7, "bloque"))     # 7 attend 8 : déjà le cas, pas de boucle
    asyncio.run(work.ticket_link(5, 9, "bloqué par"))
    asyncio.run(work.ticket_link(5, 7, "bloqué par", remove=True))
    assert sum(q.startswith("mutation") for q, _ in calls) == 3
    # Parent / enfant : pas concernés.
    asyncio.run(work.ticket_link(5, 7, "enfant"))


# ---------------------------------------------------------------- côté Studio (Node)
@pytest.mark.skipif(not NODE, reason="Node requis")
def test_regles_des_liens_du_studio(tmp_path):
    shutil.copy(WORK_UI / "rules.ts", tmp_path / "rules.ts")
    (tmp_path / "essai.mts").write_text("""
import { refLabel, parseLinkTarget, linkWouldCycle, boardCacheKey } from './rules.ts';
const ext = { number: 3, title: 'x', status: 'à faire', external: true, label: 'autre/depot#3' };
const loc = { number: 4, title: 'y', status: 'à faire' };
const sheet = { number: 5, blocked_by_all: [{ number: 6 }], blocking: [{ number: 7 }, ext] };
console.log(JSON.stringify({
  ext: refLabel(ext), loc: refLabel(loc),
  p1: parseLinkTarget('#12'), p2: parseLinkTarget('autre/depot#3'), p3: parseLinkTarget('n importe'),
  p4: parseLinkTarget('https://github.com/autre/depot/issues/3'),
  c1: linkWouldCycle(sheet, 7, 'bloqué par'), c2: linkWouldCycle(sheet, 6, 'bloque'),
  c3: linkWouldCycle(sheet, 6, 'bloqué par'), c4: linkWouldCycle(sheet, 7, 'enfant'),
  c5: linkWouldCycle(sheet, 'autre/depot#3', 'bloqué par'),
  k1: boardCacheKey('Moi/Nova'), k2: boardCacheKey(''),
}));
""", encoding="utf-8")
    p = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    if p.returncode and "strip-types" in p.stderr:
        pytest.skip("Node trop ancien pour --experimental-strip-types")
    assert p.returncode == 0, p.stderr
    out = json.loads(p.stdout.strip().splitlines()[-1])
    assert out == {
        "ext": "autre/depot#3", "loc": "#4",
        "p1": 12, "p2": "autre/depot#3", "p3": None, "p4": "autre/depot#3",
        "c1": True, "c2": True, "c3": False, "c4": False, "c5": False,
        "k1": "nova.cache.board:moi/nova", "k2": None,
    }


# ---------------------------------------------------------------- relecture
def test_depot_mal_ecrit_ne_migre_rien(monkeypatch):
    """« nova » (sans propriétaire) : rien n'est rattaché, les données attendent le vrai dépôt."""
    monkeypatch.setattr(work, "REPO", "nova")
    monkeypatch.setattr(work, "_migrated", set())
    with work._db() as con:
        con.execute("DELETE FROM todo")
        con.execute("INSERT INTO todo (title, ticket, created_at, updated_at) VALUES ('t', 5, 0, 0)")
        con.commit()
    with work._db() as con:
        assert con.execute("SELECT ticket_repo FROM todo").fetchone()[0] is None
    monkeypatch.setattr(work, "REPO", "moi/nova")
    with work._db() as con:
        assert con.execute("SELECT ticket_repo FROM todo").fetchone()[0] == "moi/nova"
        con.execute("DELETE FROM todo")


@pytest.mark.skipif(not NODE, reason="Node requis")
def test_description_modifiee_garde_le_plan(tmp_path):
    """Le Studio réécrit la description seule : le plan (« ## Étapes » et ses cases) est gardé tel quel, et une
    case dans un bloc de code reste du texte, comme pour le backend (parse_steps)."""
    body = ("Contexte\n\n```md\n- [ ] exemple cité\n```\n\n## Étapes\n- [x] Lire\n- [ ] Écrire\n"
            "* [X] Relire")
    shutil.copy(WORK_UI / "rules.ts", tmp_path / "rules.ts")
    (tmp_path / "essai.mts").write_text(f"""
import {{ splitTicketBody, withDescription }} from './rules.ts';
const body = {json.dumps(body)};
console.log(JSON.stringify({{ split: splitTicketBody(body), edited: withDescription(body, '  Nouveau texte  '),
  vide: withDescription(body, ''), sansPlan: withDescription('Ancien', 'Neuf') }}));
""", encoding="utf-8")
    p = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(tmp_path / "essai.mts")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    if p.returncode and "strip-types" in p.stderr:
        pytest.skip("Node trop ancien pour --experimental-strip-types")
    assert p.returncode == 0, p.stderr
    out = json.loads(p.stdout.strip().splitlines()[-1])
    assert out["split"]["description"] == "Contexte\n\n```md\n- [ ] exemple cité\n```"
    assert out["split"]["plan"] == "## Étapes\n- [x] Lire\n- [ ] Écrire\n* [X] Relire"
    assert out["edited"] == "Nouveau texte\n\n## Étapes\n- [x] Lire\n- [ ] Écrire\n* [X] Relire"
    assert out["vide"] == "## Étapes\n- [x] Lire\n- [ ] Écrire\n* [X] Relire"
    assert out["sansPlan"] == "Neuf"
    # Mêmes étapes, dans le même état, lues par le backend avant et après.
    assert work.parse_steps(out["edited"]) == work.parse_steps(body)


# ---------------------------------------------------------------- PR vue à l'ouverture de la fiche, sur la carte
def _pr(n, state="OPEN", checks="FAILURE", draft=False):
    return {"number": n, "title": f"PR{n}", "state": state, "isDraft": draft,
            "url": f"https://github.com/moi/nova/pull/{n}",
            "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": checks} if checks else None}}]}}


def test_pr_de_la_fiche_posee_sur_la_carte(depot, monkeypatch):
    monkeypatch.setattr(work, "_prs_seen", {})
    issue = {**_node(7), "subIssues": {"nodes": []}, "blocking": {"nodes": []}, "comments": {"nodes": []},
             "closedByPullRequestsReferences": {"nodes": [_pr(40, "MERGED", "SUCCESS")]},
             "timelineItems": {"nodes": [{"source": _pr(41)}]}}
    board_queries = []

    async def graphql(q, **v):
        if "issue(number" in q:
            return {"repository": {"issue": issue}}
        board_queries.append(q)
        return {"repository": {"open": {"nodes": [_node(7), _node(8)]}, "closed": {"nodes": []}}}

    monkeypatch.setattr(work, "_graphql", graphql)
    # La lecture du tableau change ces valeurs du module : remises en place à la fin du test.
    for name in ("_board_raw", "_board_repo", "_board_ok_at", "board_stale", "_board_gen"):
        monkeypatch.setattr(work, name, getattr(work, name))
    monkeypatch.setattr(work, "_board_raw", None)
    rows = {r["number"]: r for r in asyncio.run(work.ticket_board())}
    assert rows[7]["pr"] is None and rows[8]["pr"] is None   # fiche jamais ouverte : rien de deviné
    asyncio.run(work.ticket_get(7))
    rows = {r["number"]: r for r in asyncio.run(work.ticket_board())}
    # La PR ouverte d'abord (CI en échec), avec le nombre de PR liées ; le ticket 8 reste sans.
    assert {k: rows[7]["pr"][k] for k in ("number", "state", "checks", "count")} == \
        {"number": 41, "state": "OPEN", "checks": "FAILURE", "count": 2}
    assert rows[8]["pr"] is None
    # Le tableau ne demande jamais les PR à GitHub (coût GraphQL de chaque lecture).
    assert board_queries and not any("PullRequest" in q or "statusCheckRollup" in q for q in board_queries)
    # Vue il y a plus de 6 h : l'état de la CI ou de la fusion ne veut plus rien dire.
    at, repo, prs = work._prs_seen[7]
    work._prs_seen[7] = (at - work.PR_SEEN_TTL - 1, repo, prs)
    assert work._pr_badge(7) is None
    # Autre dépôt : ses tickets #7 n'ont pas cette PR.
    work._prs_seen[7] = (at, repo, prs)
    monkeypatch.setattr(work, "REPO", "autre/depot")
    assert work._pr_badge(7) is None
    work._board_file().unlink(missing_ok=True)


def test_boucle_par_des_tickets_hors_du_tableau_refusee(depot, monkeypatch):
    """Le tableau ne porte que les 60 tickets ouverts les plus récents : une boucle qui passe par des tickets plus
    anciens (#2 attend #3, #3 attend #1) est vue quand même, leurs liens sont lus à part."""
    asked: list[str] = []

    def chain(n, waits):
        return {"number": n, "state": "OPEN",
                "blockedBy": {"nodes": [{"number": w, "state": "OPEN", "repository": {"nameWithOwner": "moi/nova"}}
                                        for w in waits]}}

    hors = {2: chain(2, [3]), 3: chain(3, [1])}

    async def fake(query, **variables):
        asked.append(query)
        if query.startswith("mutation"):
            return {}
        if "blockedBy(first:10){nodes{number state repository" in query:
            return {"repository": {f"i{n}": hors.get(n) for n in hors if f"i{n}:" in query}}
        return {"repository": {f"i{n}": {"id": f"ID{n}"} for n in range(1, 50)}}

    async def nodes(closed_days):
        return [_node(1)]
    monkeypatch.setattr(work, "_graphql", fake)
    monkeypatch.setattr(work, "_board_nodes", nodes)
    with pytest.raises(ValueError, match="boucle de blocages") as err:
        asyncio.run(work.ticket_link(1, 2, "bloqué par"))
    assert "#1 attendrait #2, qui attend #3, qui attend #1" in str(err.value)
    assert not any(q.startswith("mutation") for q in asked)


def test_boucle_par_un_ancien_ticket_quand_le_bloqueur_est_au_tableau(depot, monkeypatch):
    """Relecture : #1 et #2 au tableau, #2 attend #3 (ancien, hors tableau), #3 attend #1 : « #1 bloqué par #2 »
    fermerait la boucle, et #3 doit être lu pour la voir."""
    def ref(n):
        return {"number": n, "state": "OPEN", "repository": {"nameWithOwner": "moi/nova"}}

    asked: list[str] = []

    async def fake(query, **variables):
        asked.append(query)
        if query.startswith("mutation"):
            return {}
        if "i3:issue" in query:
            return {"repository": {"i3": {"number": 3, "state": "OPEN", "blockedBy": {"nodes": [ref(1)]}}}}
        return {"repository": {f"i{n}": {"id": f"ID{n}"} for n in range(1, 50)}}

    async def nodes(closed_days):
        return [_node(1), {**_node(2), "blockedBy": {"nodes": [ref(3)]}}]
    monkeypatch.setattr(work, "_graphql", fake)
    monkeypatch.setattr(work, "_board_nodes", nodes)
    with pytest.raises(ValueError, match="boucle de blocages") as err:
        asyncio.run(work.ticket_link(1, 2, "bloqué par"))
    assert "#1 attendrait #2, qui attend #3, qui attend #1" in str(err.value)
    assert not any(q.startswith("mutation") for q in asked)
