"""Travail : todo perso (SQLite sur la machine maison) et tickets (GitHub Issues du dépôt `work.github_repo`).

- Todo : ~/.nova/tasks.db, privée, marche hors ligne. Une tâche porte un projet (perso, travail…).
- Tickets : issues GitHub, lues et écrites par `gh` (déjà connecté sur le Mac). Un PLAN est un ticket dont
  le corps porte des étapes à cocher (`- [ ] …`). Statut = ouvert / « en cours » / « bloqué » / fermé (fait).
  Les sessions Claude, cloud comprises, y accèdent avec `gh` ; une PR « Fixes #12 » ferme le ticket.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import copy
import functools
import hashlib
import inspect
import json
import logging
import os
import re
import shutil
import sqlite3
import time
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from datetime import time as dtime
from pathlib import Path
from typing import Any

from . import feries
from .config import settings
from .texte import printable

log = logging.getLogger("nova.work")
REPO = settings.work.github_repo
STATUS_LABELS = {"en cours": "1D76DB", "bloqué": "B60205"}
STATUSES = ("à faire", "en cours", "bloqué", "fait")
_STEP = re.compile(r"^(\s*[-*] \[)([ xX])(\] )(.*)$")


# ---------------------------------------------------------------- dépôt des tickets
# Changer de dépôt (work.github_repo) ne doit rien mélanger : le cache du tableau, les fichiers joints, le journal
# d'activité et les tâches liées à un ticket portent le dépôt, et seul celui du dépôt actuel compte. REPO est lu à
# chaque appel (et non recopié à l'import) : les tests le changent en cours de route.


def same_repo(name: str | None) -> bool:
    """`name` (« propriétaire/dépôt ») est le dépôt des tickets ? GitHub ignore la casse des noms."""
    return (name or "").strip().lower() == REPO.strip().lower()


def _repo_slug() -> str:
    """Nom de dossier du dépôt actuel : « propriétaire__dépôt », en minuscules."""
    slug = re.sub(r"[^a-z0-9_.-]+", "_", REPO.strip().lower().replace("/", "__")).strip("._")
    return slug or "sans-depot"


# Migrations faites une fois par processus, base (ou dossier) et dépôt : (chemin, dépôt).
_migrated: set[tuple[str, str]] = set()


def _migrate_once(kind: str, path: Path, fn: Any) -> None:
    """Rattache une fois au dépôt actuel les données d'avant (sans dépôt). Rien tant qu'aucun dépôt n'est réglé :
    elles seront rattachées au premier configuré."""
    key = (f"{kind}:{path}", REPO.strip().lower())
    # Un dépôt valide seulement (« propriétaire/dépôt ») : rattacher les données à un nom mal écrit les rendrait
    # invisibles une fois le réglage corrigé. Marqué fait après coup : un échec (base occupée) est réessayé.
    if "/" not in REPO.strip() or key in _migrated:
        return
    fn()
    _migrated.add(key)

def _valid_repo() -> str:
    """Dépôt des tickets s'il est valide (« propriétaire/dépôt »), sinon vide."""
    return REPO.strip() if "/" in REPO.strip() else ""


def ticket_sessions_repo(memory: Any) -> str:
    """Dépôt des sessions « Confier à Claude » à montrer (le dépôt actuel ; vide sans dépôt valide : aucun filtre),
    après avoir rattaché une fois à lui les sessions d'avant, qui ne notaient que le numéro du ticket : changer
    ensuite de dépôt ne les mêle pas au ticket du même numéro de l'autre dépôt. Appelé par la fiche du ticket et
    le tableau seulement (pas à chaque message : un nom de dépôt mal écrit le temps d'un message ne les rattache
    pas à lui). Un échec (base occupée) est réessayé à l'appel suivant, sans rien bloquer."""
    try:
        _migrate_once("sessions", Path("conversations"), lambda: memory.assign_ticket_repo(REPO.strip()))
    except Exception:  # noqa: BLE001
        log.exception("sessions de tickets : rattachement au dépôt")
    return _valid_repo()


def sessions_restored(memory: Any) -> None:
    """Conversations restaurées (Réglages > Entretien) : les sessions de la copie sans dépôt noté sont rattachées au
    dépôt actuel tout de suite (sinon le dépôt du prochain démarrage, peut-être un autre)."""
    _migrated.difference_update({k for k in _migrated if k[0].startswith("sessions:")})
    ticket_sessions_repo(memory)


def session_ticket(meta: dict[str, Any]) -> int | None:
    """Ticket d'une conversation « Confier à Claude », s'il est du dépôt actuel (ou sans dépôt noté) : le n° 12
    d'un autre dépôt (réglage changé depuis) est un autre ticket, la conversation n'est plus suivie par lui."""
    ticket, repo = meta.get("ticket"), meta.get("ticket_repo")
    if not isinstance(ticket, int) or isinstance(ticket, bool):
        return None
    return ticket if not _valid_repo() or not repo or same_repo(repo) else None


# ---------------------------------------------------------------- todo


def _add_column(con: sqlite3.Connection, table: str, name: str, ddl: str) -> None:
    """Colonne ajoutée à une base d'avant. Deux ouvertures en même temps sur une base neuve (premier démarrage :
    backend et serveur MCP nova-work, ou deux requêtes) voient toutes deux la colonne manquer : celle qui arrive
    en second la trouve déjà là, ce n'est pas une erreur."""
    try:
        con.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
    except sqlite3.OperationalError as exc:
        if "duplicate column" not in str(exc).lower():
            raise


def _db() -> sqlite3.Connection:
    path = settings.data_path / "tasks.db"
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute(
        """CREATE TABLE IF NOT EXISTS todo (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            project TEXT NOT NULL DEFAULT 'perso',
            priority TEXT NOT NULL DEFAULT 'normale',
            due TEXT NOT NULL DEFAULT '',
            done_at REAL,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        )"""
    )
    cols = {r[1] for r in con.execute("PRAGMA table_info(todo)")}
    for name, ddl in (
        ("remind_at", "TEXT NOT NULL DEFAULT ''"),  # AAAA-MM-JJTHH:MM, heure locale du Mac
        ("reminded", "INTEGER NOT NULL DEFAULT 0"),
        ("ticket", "INTEGER"),  # ticket lié, facultatif
        ("ticket_repo", "TEXT"),  # dépôt de ce ticket (« propriétaire/dépôt ») ; NULL = d'avant, rattaché au dépôt
        ("client_id", "TEXT"),  # identifiant donné par le client à l'ajout (todo_add), facultatif
        ("note", "TEXT"),  # page de notes liée (identifiant de notes.py), facultative
        ("conversation", "TEXT"),  # conversation du chat d'où vient la tâche, facultative
        # Instant du rappel (secondes depuis 1970, UTC) : c'est lui qui déclenche et range la tâche. remind_at
        # ne sert plus qu'à l'affichage et aux clients : au changement d'heure d'automne, « 02:15 » vaut deux
        # instants, et comparer des heures murales ferait partir un rappel une heure trop tôt.
        ("remind_ts", "REAL"),
        # Rappel répété (jour, ouvres, semaine, mois, an ; vide = une fois) : cochée, la tâche repart au suivant.
        ("recur", "TEXT NOT NULL DEFAULT ''"),
        # Début de la série répétée (heure murale) : chaque fois suivante se compte depuis lui, sans dériver
        # (31 janvier, puis 28 février, puis 31 mars ; un report d'une heure ne décale pas les suivantes).
        ("recur_anchor", "TEXT NOT NULL DEFAULT ''"),
        # Dernière fois cochée (epoch) et rappel d'avant (JSON) : un second « Fait » dans la foulée (notification
        # restée affichée, renvoi réseau) ne saute pas une fois, et « Annuler » remet la fois d'avant.
        ("recur_done_at", "REAL"),
        ("recur_prev", "TEXT"),
    ):
        if name not in cols:
            _add_column(con, "todo", name, ddl)
    # Heure du rappel changée sans son instant (ancien processus nova-work encore lancé, modification à la main) :
    # l'instant est effacé, puis recalculé ci-dessous, au lieu de garder l'ancien (le rappel partirait à l'ancienne
    # heure, ou aussitôt).
    con.execute("CREATE TRIGGER IF NOT EXISTS todo_remind_stale AFTER UPDATE OF remind_at ON todo"
                " WHEN NEW.remind_at IS NOT OLD.remind_at AND NEW.remind_ts IS OLD.remind_ts"
                " BEGIN UPDATE todo SET remind_ts = NULL WHERE id = NEW.id; END")
    # Index partiel : la recherche des rappels sans instant, faite à chaque connexion, ne relit pas toute la table.
    con.execute("CREATE INDEX IF NOT EXISTS todo_remind_missing ON todo (id)"
                " WHERE remind_at != '' AND remind_ts IS NULL")
    # Chaque fois cochée d'une tâche répétée (elle repart au lieu d'être faite) : la revue de la semaine les compte.
    # recur_done_at n'y suffisait pas, remis à vide au rappel suivant. Table neuve : les fois déjà connues y entrent.
    new_log = con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'todo_recur_log'").fetchone() is None
    con.execute("CREATE TABLE IF NOT EXISTS todo_recur_log (todo_id INTEGER NOT NULL, at REAL NOT NULL)")
    con.execute("CREATE INDEX IF NOT EXISTS todo_recur_log_at ON todo_recur_log (at)")
    if new_log:
        # Une seule fois, même si deux premières connexions se croisent, et validé aussitôt (la table, elle, l'est
        # déjà) : une erreur plus loin ne doit pas laisser une table vide qui ne serait plus jamais remplie.
        con.execute("INSERT INTO todo_recur_log (todo_id, at) SELECT id, recur_done_at FROM todo"
                    " WHERE recur_done_at IS NOT NULL AND NOT EXISTS (SELECT 1 FROM todo_recur_log)")
        con.commit()
    # Rappels sans instant (base d'avant remind_ts, ligne écrite à la main) : calculé depuis l'heure locale.
    # Illisible : marqué (instant -1, déjà donné) pour n'être ni relu à chaque connexion ni envoyé.
    missing = con.execute("SELECT id, remind_at FROM todo WHERE remind_at != '' AND remind_ts IS NULL").fetchall()
    for r in missing:
        try:
            _, ts = _remind_pair(r["remind_at"])
        except ValueError:
            con.execute("UPDATE todo SET remind_ts = -1, reminded = 1 WHERE id = ? AND remind_ts IS NULL", (r["id"],))
            continue
        con.execute("UPDATE todo SET remind_ts = ? WHERE id = ? AND remind_ts IS NULL", (ts, r["id"]))
    if missing:
        con.commit()
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS todo_client_id ON todo (client_id) WHERE client_id IS NOT NULL")

    def assign() -> None:
        with con:
            con.execute("UPDATE todo SET ticket_repo = ? WHERE ticket IS NOT NULL AND ticket_repo IS NULL",
                        (REPO.strip(),))
    _migrate_once("todo", path, assign)
    return con


def _row(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    d["done"] = d.pop("done_at") is not None
    # Début de la série, s'il diffère du rappel actuel (rappel reporté, « le 31 » tapé en avril) : l'agenda du
    # Studio en compte les fois suivantes, comme le backend.
    anchor = d.get("recur_anchor") or ""
    d["series_start"] = anchor if d.get("recur") and anchor and anchor != d.get("remind_at") else ""
    for internal in ("client_id", "recur_anchor", "recur_done_at", "recur_prev"):
        d.pop(internal, None)
    # Ticket d'un autre dépôt (réglage changé depuis) : ni pastille ni lien, son numéro mènerait au ticket du même
    # numéro du dépôt actuel. Gardé pour l'affichage (« autre/depot#12 »).
    repo = d.pop("ticket_repo", None)
    d["ticket_elsewhere"] = None
    if d.get("ticket") and repo and not same_repo(repo):
        d["ticket_elsewhere"] = f"{repo}#{d['ticket']}"
        d["ticket"] = None
    return d


_PRIO = {"haute": 0, "normale": 1, "basse": 2}


def todo_list(include_done: bool = False, project: str = "", note: str = "",
              conversation: str = "") -> list[dict[str, Any]]:
    with _db() as con:
        q = "SELECT * FROM todo WHERE 1=1"
        args: list[Any] = []
        if note:
            q += " AND note = ?"
            args.append(note)
        if conversation:
            q += " AND conversation = ?"
            args.append(conversation)
        if not include_done:
            q += " AND (done_at IS NULL OR done_at > ?)"
            args.append(time.time() - 86400)  # une tâche cochée reste visible une journée
        if project:
            q += " AND project = ?"
            args.append(project.lower())
        rows = [_row(r) for r in con.execute(q, args)]
    rows.sort(key=lambda t: (t["done"], _PRIO.get(t["priority"], 1), t["due"] or "9999", t["id"]))
    return rows


TITLE_MAX = 500
NOTES_MAX = 20000
PROJECT_MAX = 60
# Années admises pour une échéance ou un rappel : un champ date en cours de saisie (« 0002-12-14 ») ou une
# date mal tapée ne doit jamais être enregistré.
_YEARS = (2000, 2100)


# Plus grand entier que SQLite garde : au-delà, une requête lève OverflowError (500 au lieu de 404 ou 400).
_SQL_MAX = 2**63 - 1


class TodoNotFound(LookupError):
    """Tâche absente de la base (les routes répondent 404 ; une donnée mal écrite, ValueError, répond 400)."""


def _year_ok(y: int, value: str) -> None:
    if not _YEARS[0] <= y <= _YEARS[1]:
        raise ValueError(f"Date hors des années {_YEARS[0]} à {_YEARS[1]} : {value}")


def _norm_title(title: str) -> str:
    # Caractères de contrôle (NUL, retour à la ligne) retirés : ils cassaient l'affichage et les notifications.
    title = "".join(c if printable(c) else " " for c in (title or "")).strip()
    if not title:
        raise ValueError("Titre vide")
    if len(title) > TITLE_MAX:
        raise ValueError(f"Titre trop long ({len(title)} caractères, {TITLE_MAX} au plus)")
    return title


def _norm_notes(notes: str) -> str:
    notes = notes or ""
    if len(notes) > NOTES_MAX:
        raise ValueError(f"Notes trop longues ({len(notes)} caractères, {NOTES_MAX} au plus)")
    return notes


def _norm_project(project: str) -> str:
    project = (project or "").strip().lower() or "perso"
    if len(project) > PROJECT_MAX:
        raise ValueError(f"Nom de projet trop long ({PROJECT_MAX} caractères au plus)")
    return project


_NOTE_ID = re.compile(r"^[0-9]{8}-[0-9]{4}-[a-z0-9-]{1,40}-[0-9a-f]{6}$")
_CONV_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


def _norm_note(note: str | None) -> str | None:
    """Page de notes liée : identifiant de page (vide = aucune). Un identifiant mal formé est refusé."""
    note = (note or "").strip()
    if not note:
        return None
    if not _NOTE_ID.fullmatch(note):
        raise ValueError("Page de notes inconnue")
    return note


def _norm_conversation(conv: str | None) -> str | None:
    conv = (conv or "").strip()
    if not conv:
        return None
    if not _CONV_ID.fullmatch(conv):
        raise ValueError("Conversation inconnue")
    return conv


def _norm_priority(priority: str) -> str:
    priority = (priority or "normale").strip().lower()
    if priority not in _PRIO:
        raise ValueError(f"Priorité inconnue : {priority[:40]} (attendu : {', '.join(_PRIO)})")
    return priority


def _norm_due(value: str) -> str:
    """Échéance : un jour, AAAA-MM-JJ. « 2026-12-15 18:00 » garde son jour (l'échéance n'a pas d'heure ; pour une
    heure, c'est un rappel). Vide = pas d'échéance."""
    value = (value or "").strip()
    if not value:
        return ""
    try:
        if len(value) > 10 and value[10] in " T":
            d = datetime.fromisoformat(value.replace(" ", "T")).date()
        else:
            d = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"Échéance illisible : {value[:40]} (attendu AAAA-MM-JJ)") from exc
    _year_ok(d.year, value)
    return d.isoformat()


def _local_instant(naive: datetime, now: float | None = None) -> float:
    """Instant (epoch) d'une heure murale de la machine, sans fuseau.

    Heure qui existe deux fois (changement d'heure d'automne, « 02:15 » le 25 octobre 2026 à Paris) : le premier
    des deux instants encore à venir ; s'ils sont passés tous les deux, le plus tardif. « 02:15 » posé au premier
    02:45 tombe ainsi au second passage, et non une demi-heure plus tôt (le premier 02:15 est déjà passé).
    Heure qui n'existe pas (printemps, « 02:30 » le 29 mars 2026 à Paris) : décalée en avant de l'écart (03:30)."""
    now = time.time() if now is None else now
    naive = naive.replace(tzinfo=None, fold=0)
    stamps = sorted({naive.replace(fold=f).timestamp() for f in (0, 1)})
    real = [ts for ts in stamps if datetime.fromtimestamp(ts).replace(fold=0) == naive]
    if not real:  # heure sautée au printemps : en avant (la plus tardive des deux lectures)
        return stamps[-1]
    future = [ts for ts in real if ts >= now - 60]
    return future[0] if future else real[-1]


def _remind_pair(value: str, ts: Any = None, now: float | None = None) -> tuple[str, float | None]:
    """Rappel lu : (heure murale locale AAAA-MM-JJTHH:MM, pour l'affichage et les clients ; instant epoch, pour le
    déclenchement et le retard).

    `ts` (epoch, secondes) donne l'instant exact (rappel relatif « dans 30 min » du Studio, report d'une
    notification) : il l'emporte, l'heure affichée en est tirée. Sinon `value` : « 2026-12-10 09:00 »,
    « 2026-12-10T09:00 », une date seule (« 2026-12-10 », « 20261210 » : 9 h) ou un instant avec décalage
    (« …Z », « …+01:00 »). Une heure sans décalage est lue à l'heure locale de la machine (_local_instant).
    Vide = pas de rappel."""
    if ts not in (None, ""):
        try:
            ts = float(ts)
            dt = datetime.fromtimestamp(ts)
        except (TypeError, ValueError, OverflowError, OSError) as exc:
            raise ValueError("Instant du rappel illisible") from exc
        _year_ok(dt.year, str(ts))
        # À la minute, comme l'heure affichée.
        return dt.strftime("%Y-%m-%dT%H:%M"), float(int(ts) // 60 * 60)
    value = (value or "").strip().replace(" ", "T")
    if not value:
        return "", None
    if not re.match(r"\d{4}-?\d{2}-?\d{2}(?:T|$)", value):
        # fromisoformat accepte aussi les semaines (« 2026-W51 ») et les jours de l'année : pas un rappel.
        raise ValueError(f"Rappel illisible : {value[:40]} (attendu AAAA-MM-JJ HH:MM)")
    try:
        if "T" not in value:
            dt = datetime.combine(date.fromisoformat(value), dtime(9, 0))
        else:
            dt = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"Rappel illisible : {value[:40]} (attendu AAAA-MM-JJ HH:MM)") from exc
    _year_ok(dt.year, value)
    dt = dt.replace(second=0, microsecond=0)
    if dt.tzinfo is not None:
        # « …Z » ou « …+02:00 » : l'instant réel, affiché à l'heure locale de la machine (celle des rappels).
        instant = dt.timestamp()
    else:
        instant = _local_instant(dt, now)
    local = datetime.fromtimestamp(instant)
    _year_ok(local.year, value)
    return local.strftime("%Y-%m-%dT%H:%M"), instant


def _norm_remind(value: str) -> str:
    """Heure murale locale d'un rappel (voir _remind_pair), sans l'instant."""
    return _remind_pair(value)[0]


def _remind_instant(t: dict[str, Any]) -> float | None:
    """Instant du rappel d'une tâche : sa colonne remind_ts, ou, à défaut, son heure murale lue en local."""
    if t.get("remind_ts") is not None:
        return float(t["remind_ts"])
    if not t.get("remind_at"):
        return None
    try:
        return _remind_pair(t["remind_at"])[1]
    except ValueError:
        return None


RECUR = {"jour": "chaque jour", "ouvres": "en semaine", "semaine": "chaque semaine", "mois": "chaque mois",
         "an": "chaque année"}


def _norm_recur(v: Any) -> str:
    v = (v or "").strip().lower()
    if v and v not in RECUR:
        raise ValueError(f"Répétition inconnue : {v[:20]} (attendu : {', '.join(RECUR)}, ou vide)")
    return v


def next_occurrence(remind_at: str, recur: str, now: datetime | None = None, anchor: str | None = None) -> str:
    """Prochaine heure murale d'un rappel répété, après `now` et après le rappel actuel : la série part de
    `anchor` (son début ; à défaut, le rappel actuel), même heure, jour suivant (ouvrés : sans samedi, dimanche
    ni jour férié), semaine, mois (le 31 devient le dernier jour d'un mois plus court, et redevient le 31 ensuite) ou
    année (29 février : 28 les autres années). Un rappel reporté (10 h 07 au lieu de 9 h) ne décale pas la suite."""
    import calendar

    start = datetime.fromisoformat(anchor or remind_at)
    floor = max(now or datetime.fromtimestamp(time.time()), datetime.fromisoformat(remind_at))
    if recur in ("jour", "ouvres"):
        cur = start
        if (floor - start).days > 2:   # série ancienne : on saute près du but au lieu d'avancer jour par jour
            cur = start + timedelta(days=(floor - start).days - 1)
        while cur <= floor or (recur == "ouvres" and not feries.is_working_day(cur.date())):
            cur = cur + timedelta(days=1)
        return cur.strftime("%Y-%m-%dT%H:%M")
    if recur == "semaine":
        k = max(1, (floor - start).days // 7)
        cur = start + timedelta(weeks=k)
        while cur <= floor:
            k += 1
            cur = start + timedelta(weeks=k)
        return cur.strftime("%Y-%m-%dT%H:%M")
    step = 1 if recur == "mois" else 12
    k = max(1, ((floor.year - start.year) * 12 + floor.month - start.month) // step)
    while True:
        y, m = divmod(start.month - 1 + k * step, 12)
        y, m = start.year + y, m + 1
        cur = start.replace(year=y, month=m, day=min(start.day, calendar.monthrange(y, m)[1]))
        if cur > floor:
            return cur.strftime("%Y-%m-%dT%H:%M")
        k += 1


def _series_occurrence(remind_at: str, recur: str, anchor: str | None) -> str:
    """Fois de la série à laquelle appartient le rappel actuel : la dernière à `remind_at` ou avant. Un rappel
    reporté (23 h 30 reporté à 0 h 35 le lendemain) reste la fois de la veille : l'échéance se décale d'après elle."""
    if not anchor or anchor >= remind_at:
        return remind_at
    at = datetime.fromisoformat(remind_at)
    occ = anchor
    probe = at - timedelta(days=400)
    if datetime.fromisoformat(anchor) < probe:   # série ancienne : on part près du but
        occ = next_occurrence(anchor, recur, now=probe, anchor=anchor)
    while True:
        nxt = next_occurrence(occ, recur, now=datetime.fromisoformat(occ), anchor=anchor)
        if nxt > remind_at:
            return occ
        occ = nxt


def _shift_due(due: str, old: str, new: str) -> str:
    """Échéance décalée d'autant de jours que le rappel passe de `old` à `new`."""
    if not due:
        return due
    days = (date.fromisoformat(new[:10]) - date.fromisoformat(old[:10])).days
    return (date.fromisoformat(due[:10]) + timedelta(days=days)).isoformat()


def _series_anchor(recur_anchor: str, remind: str) -> str | None:
    """Début de la série quand le premier rappel a été raboté ou avancé (« le 31 de chaque mois » tapé en avril :
    premier rappel le 30 avril, série du 31 mars) : les fois suivantes repartent du 31. Accepté s'il est lisible,
    pas après le premier rappel (`remind`, heure murale), et au plus un an avant ; sans heure (« 2099-03-31 ») :
    l'heure du premier rappel, pas minuit. None sinon."""
    recur_anchor = (recur_anchor or "").strip().replace(" ", "T")
    try:
        first_wall = datetime.fromisoformat(remind)
        start = datetime.fromisoformat(recur_anchor[:16]) if "T" in recur_anchor else \
            datetime.combine(date.fromisoformat(recur_anchor[:10]), first_wall.time())
    except ValueError:
        return None
    if first_wall - timedelta(days=366) <= start <= first_wall:
        return start.strftime("%Y-%m-%dT%H:%M")
    return None


def _strict_anchor(recur_anchor: str, remind: str, recur: str) -> str:
    """Début de série donné par un outil de l'agent : refusé (ValueError, message pour l'IA) s'il ne vaut rien."""
    if not recur or not remind:
        raise ValueError("Un début de série ne vaut que pour une tâche répétée avec un rappel (recur et remind_at)")
    anchor = _series_anchor(recur_anchor, remind)
    # Le premier rappel doit être une fois de la série (31 mars → 30 avril : oui ; mercredi → lundi : non).
    if anchor is not None and _series_occurrence(remind, recur, anchor) != remind:
        anchor = None
    if anchor is None:
        raise ValueError(f"Début de série refusé : {recur_anchor[:25]} (attendu AAAA-MM-JJ, au plus un an avant le "
                         f"premier rappel {remind.replace('T', ' ')}, pas après, et une fois de la même série)")
    return anchor


def todo_add(title: str, notes: str = "", project: str = "perso", priority: str = "normale", due: str = "",
             remind_at: str = "", ticket: int | None = None, client_id: str = "", note: str | None = None,
             conversation: str | None = None, remind_ts: float | None = None, recur: str = "",
             recur_anchor: str = "", strict_anchor: bool = False) -> dict[str, Any]:
    """Ajoute une tâche. Avec `client_id` (changement fait hors connexion dans Nova Studio), l'ajout ne se fait
    qu'une fois : renvoyé après une réponse perdue, il rend la tâche déjà créée au lieu d'un doublon.
    Une donnée mal écrite (titre vide ou trop long, priorité inconnue, date illisible) lève ValueError.
    `strict_anchor` (outils de l'agent) : un début de série hors bornes est refusé au lieu d'être ignoré."""
    title = _norm_title(title)
    notes, project, priority = _norm_notes(notes), _norm_project(project), _norm_priority(priority)
    due, (remind, rts) = _norm_due(due), _remind_pair(remind_at, remind_ts)
    note, conversation = _norm_note(note), _norm_conversation(conversation)
    ticket, recur = _norm_ticket(ticket), _norm_recur(recur)
    if recur and not remind:
        raise ValueError("Une tâche répétée a besoin d'un rappel (sa première date)")
    anchor = remind if recur else ""
    if recur_anchor and strict_anchor:
        anchor = _strict_anchor(recur_anchor, remind, recur)
    elif recur and recur_anchor:
        anchor = _series_anchor(recur_anchor, remind) or anchor
    if recur and rts is not None and rts < time.time() - 60:
        # Ajout fait hors connexion et envoyé plus tard : la première fois est passée, on part de la suivante
        # (l'échéance avec elle : sinon la tâche serait en retard dès son ajout, et pour toute la série).
        first = remind
        remind, rts = _remind_pair(next_occurrence(remind, recur, anchor=anchor))
        due = _shift_due(due, first, remind)
    now = time.time()
    with _db() as con:
        cur = con.execute(
            "INSERT INTO todo (title, notes, project, priority, due, remind_at, remind_ts, ticket, ticket_repo,"
            " client_id, note, conversation, recur, recur_anchor, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT (client_id) WHERE client_id IS NOT NULL DO NOTHING",
            (title, notes, project, priority, due, remind, rts, ticket, _ticket_repo(ticket), client_id or None,
             note, conversation, recur, anchor, now, now),
        )
        if cur.rowcount:
            row = con.execute("SELECT * FROM todo WHERE id = ?", (cur.lastrowid,)).fetchone()
        else:
            row = con.execute("SELECT * FROM todo WHERE client_id = ?", (client_id,)).fetchone()
    return _row(row)


def _ticket_repo(ticket: int | None) -> str | None:
    """Dépôt noté avec un ticket lié : celui des tickets au moment du lien."""
    return (REPO.strip() or None) if ticket else None


def _norm_ticket(v: Any) -> int | None:
    """Numéro de ticket (issue GitHub) : entier positif, 0 ou vide = aucun."""
    if v in (None, ""):
        return None
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ValueError("Numéro de ticket invalide") from None
    if n < 0 or n > _SQL_MAX:
        raise ValueError("Numéro de ticket invalide")
    return n or None


_NORM = {"title": _norm_title, "notes": _norm_notes, "project": _norm_project, "priority": _norm_priority,
         "due": _norm_due}


def todo_update(todo_id: int, **fields: Any) -> dict[str, Any]:
    """Modifie une tâche. Donnée mal écrite : ValueError (rien n'est modifié) ; tâche absente : TodoNotFound.
    Rappel : `remind_at` (heure murale, ou instant avec décalage) et/ou `remind_ts` (instant exact, epoch)."""
    if not 0 < todo_id <= _SQL_MAX:
        raise TodoNotFound(f"Tâche {todo_id} introuvable")
    # Report d'une notification : l'heure change pour cette fois, pas le début de la série répétée.
    keep_anchor = bool(fields.pop("keep_anchor", False))
    # Début de série donné par un outil de l'agent (« le 31 de chaque mois ») : contrôlé comme à l'ajout.
    recur_anchor = fields.pop("recur_anchor", None)
    # « Fait, et ne plus répéter » (done et recur vide ensemble) : la tâche est faite, pas avancée à la suivante.
    stop_recur = fields.get("recur") is not None and not _norm_recur(fields["recur"])
    if fields.get("done") is not None and not stop_recur and \
            (handled := _recur_done(todo_id, bool(fields["done"]))) is not None:
        # Tâche répétée cochée ou décochée : son rappel est géré là (un rappel envoyé avec est ignoré).
        fields = {k: v for k, v in fields.items() if k not in ("done", "remind_at", "remind_ts")}
        if all(v is None for v in fields.values()):
            return handled
    sets, args = [], []
    remind_ts = fields.pop("remind_ts", None)
    if remind_ts is not None and fields.get("remind_at") is None:
        fields["remind_at"] = ""
    # Heure murale du nouveau rappel (donné par remind_at ou par l'instant remind_ts) : vide si aucun ou effacé.
    new_wall = _remind_pair(fields["remind_at"], remind_ts)[0] if fields.get("remind_at") is not None else None
    if new_wall == "" and fields.get("recur") is None:
        fields["recur"] = ""   # rappel effacé : une tâche répétée sans rappel n'a plus de suite, elle redevient simple
    anchor_set: str | None = None
    if recur_anchor:
        with _db() as con:
            cur = con.execute("SELECT recur, remind_at FROM todo WHERE id = ?", (todo_id,)).fetchone()
        if cur is None:
            raise TodoNotFound(f"Tâche {todo_id} introuvable")
        eff_recur = _norm_recur(fields["recur"]) if fields.get("recur") is not None else cur["recur"]
        anchor_set = _strict_anchor(recur_anchor, new_wall if new_wall is not None else cur["remind_at"], eff_recur)
    for k, v in fields.items():
        if v is None:
            continue
        if k == "remind_at":
            # Même rappel renvoyé tel quel (todo_update d'un outil) : un rappel déjà donné ne repart pas.
            pair = _remind_pair(v, remind_ts)
            sets.append("remind_at = ?, remind_ts = ?, "
                        "reminded = CASE WHEN remind_at IS ? AND remind_ts IS ? THEN reminded ELSE 0 END")
            args.extend([*pair, *pair])
            if not keep_anchor and fields.get("recur") is None:
                # Nouvelle date choisie : la série répétée repart d'elle, et « Annuler » ne vaut plus. (Répétition
                # changée dans le même appel : c'est elle qui pose le début, une colonne n'a qu'une valeur par UPDATE.)
                # Même rappel renvoyé tel quel (un outil qui renvoie toute la tâche) : la série garde son début (« le 31 »
                # tapé en avril, rappel le 30 : la suite reste au 31) et « Annuler ».
                sets.append("recur_anchor = CASE WHEN recur != '' AND remind_at IS NOT ? THEN ? ELSE recur_anchor END, "
                            "recur_prev = CASE WHEN remind_at IS NOT ? THEN NULL ELSE recur_prev END")
                args.extend([pair[0], pair[0], pair[0]])
        elif k == "ticket":
            sets.append("ticket = ?, ticket_repo = ?")
            n = _norm_ticket(v)
            args += [n, _ticket_repo(n)]
        elif k == "note":
            sets.append("note = ?")
            args.append(_norm_note(v))
        elif k == "conversation":
            sets.append("conversation = ?")
            args.append(_norm_conversation(v))
        elif k == "done":
            sets.append("done_at = ?")
            args.append(time.time() if v else None)
        elif k == "recur":
            recur = _norm_recur(v)
            if recur and new_wall == "":
                raise ValueError("Une tâche répétée a besoin d'un rappel (sa première date)")
            if recur and new_wall is None:
                with _db() as con:
                    row = con.execute("SELECT remind_at FROM todo WHERE id = ?", (todo_id,)).fetchone()
                if row is not None and not row["remind_at"]:
                    raise ValueError("Une tâche répétée a besoin d'un rappel (sa première date)")
            # Début de la série : le nouveau rappel s'il change dans le même appel (SET lit les anciennes valeurs).
            sets.append("recur = ?, recur_anchor = CASE WHEN ? = '' THEN '' ELSE COALESCE(NULLIF(?, ''), remind_at) END,"
                        " recur_prev = NULL")
            args.extend([recur, recur, new_wall or ""])
        elif k in _NORM:
            sets.append(f"{k} = ?")
            args.append(_NORM[k](v))
    if anchor_set is not None:
        # En dernier : dans un UPDATE, la dernière affectation d'une colonne l'emporte (rappel ou répétition changés).
        sets.append("recur_anchor = ?, recur_prev = NULL")
        args.append(anchor_set)
    with _db() as con:
        if sets:
            con.execute(f"UPDATE todo SET {', '.join(sets)}, updated_at = ? WHERE id = ?", (*args, time.time(), todo_id))
        row = con.execute("SELECT * FROM todo WHERE id = ?", (todo_id,)).fetchone()
    if row is None:
        raise TodoNotFound(f"Tâche {todo_id} introuvable")
    return _row(row)


RECUR_DEDUP_S = 600


def _recur_done(todo_id: int, done: bool) -> dict[str, Any] | None:
    """Tâche répétée cochée : elle repart à la fois suivante (échéance décalée d'autant) au lieu d'être faite ;
    décochée juste après (« Annuler ») : la fois d'avant revient, rappel déjà donné compris. Un second « Fait »
    dans les RECUR_DEDUP_S secondes (notification restée affichée, renvoi réseau) ne saute pas une fois. None :
    pas une tâche répétée (ou rien à défaire), la modification suit son cours habituel."""
    with _db() as con:
        row = con.execute("SELECT * FROM todo WHERE id = ?", (todo_id,)).fetchone()
        if row is None or not row["recur"] or not row["remind_at"] or row["done_at"] is not None:
            return None
        now = time.time()
        if done:
            if row["recur_done_at"] and now - row["recur_done_at"] < RECUR_DEDUP_S:
                return _row(row)
            nxt = next_occurrence(row["remind_at"], row["recur"], anchor=row["recur_anchor"] or None)
            wall, ts = _remind_pair(nxt)
            # Décalage compté depuis la fois de la série, pas depuis l'heure reportée (qui a pu passer minuit).
            base = _series_occurrence(row["remind_at"], row["recur"], row["recur_anchor"] or None)
            due = _shift_due(row["due"], base, wall)
            prev = json.dumps({"remind_at": row["remind_at"], "remind_ts": row["remind_ts"],
                               "reminded": row["reminded"], "due": row["due"]})
            con.execute("UPDATE todo SET remind_at = ?, remind_ts = ?, reminded = 0, due = ?, recur_done_at = ?,"
                        " recur_prev = ?, updated_at = ? WHERE id = ?", (wall, ts, due, now, prev, now, todo_id))
            con.execute("INSERT INTO todo_recur_log (todo_id, at) VALUES (?, ?)", (todo_id, now))
        else:
            if not row["recur_prev"]:
                return None
            prev = json.loads(row["recur_prev"])
            con.execute("UPDATE todo SET remind_at = ?, remind_ts = ?, reminded = ?, due = ?, recur_done_at = NULL,"
                        " recur_prev = NULL, updated_at = ? WHERE id = ?",
                        (prev["remind_at"], prev["remind_ts"], prev["reminded"], prev["due"], now, todo_id))
            con.execute("DELETE FROM todo_recur_log WHERE rowid ="
                        " (SELECT MAX(rowid) FROM todo_recur_log WHERE todo_id = ?)", (todo_id,))
        return _row(con.execute("SELECT * FROM todo WHERE id = ?", (todo_id,)).fetchone())


def week_review(now: float | None = None) -> dict[str, Any]:
    """Revue de la semaine (Aujourd'hui) : tâches faites ces sept derniers jours (une fois d'une tâche répétée
    compte : elle repart au lieu d'être faite), ajoutées, en retard, et ce qui vient dans les sept prochains."""
    now = now or time.time()
    since = now - 7 * 86400
    with _db() as con:
        # Chaque fois cochée d'une tâche répétée compte (« Médicament » coché six jours : 6), lue dans
        # todo_recur_log ; une tâche supprimée sort du compte avec elle. Arrêtée ensuite (« Fait, et ne plus
        # répéter »), ses fois d'avant comptent toujours, en plus de sa fin.
        done = con.execute(
            "SELECT id, title, done_at AS at FROM todo WHERE done_at >= ?"
            " UNION ALL SELECT t.id, t.title, l.at FROM todo_recur_log l JOIN todo t ON t.id = l.todo_id"
            " WHERE l.at >= ? ORDER BY at DESC",
            (since, since)).fetchall()
        added = con.execute("SELECT count(*) FROM todo WHERE created_at >= ?", (since,)).fetchone()[0]
    rows = todo_list()
    buckets = [todo_bucket(t) for t in rows]
    return {
        "done": len(done),
        "done_titles": list(dict.fromkeys(r["title"] for r in done))[:6],
        "added": added,
        "late": buckets.count("retard"),
        "coming": buckets.count("aujourdhui") + buckets.count("bientot"),
    }


def todo_get(todo_id: int) -> dict[str, Any] | None:
    """Une tâche, ou None si elle n'existe pas."""
    with _db() as con:
        row = con.execute("SELECT * FROM todo WHERE id = ?", (todo_id,)).fetchone()
    return _row(row) if row is not None else None


def todo_checked_since(todo_id: int, since: float) -> bool:
    """Tâche répétée cochée (passée à la fois suivante) après `since` : un rappel mis en file avant parle d'une
    fois déjà faite."""
    with _db() as con:
        row = con.execute("SELECT recur_done_at FROM todo WHERE id = ?", (todo_id,)).fetchone()
    return bool(row and row["recur_done_at"] and row["recur_done_at"] > since)


def todo_stale_notice(todo_id: int) -> bool:
    """« Fait » ou « Reporter » d'une notification d'une tâche répétée déjà cochée depuis (dans le Studio, sur un
    autre appareil) : la notification parle d'une fois passée, la suivante n'a pas encore sonné. Agir sauterait
    cette suivante (« Fait ») ou la ferait sonner aujourd'hui (« Reporter »)."""
    with _db() as con:
        row = con.execute("SELECT recur, recur_done_at, done_at FROM todo WHERE id = ?", (todo_id,)).fetchone()
    return bool(row and row["recur"] and row["recur_done_at"] and row["done_at"] is None)


def _roll_recurring(con: sqlite3.Connection, now: float) -> None:
    """Tâche répétée pas cochée dont la fois suivante est arrivée : elle y passe et sonne de nouveau, au lieu de
    rester muette jusqu'à ce qu'on la coche. La tâche reste une ligne, l'échéance se décale d'autant, et la fois
    sautée ne compte pas comme faite (revue de la semaine). Après une coupure (Nova éteinte deux jours), elle
    passe directement à la dernière fois arrivée : une seule notification, pas une par fois manquée ; un rappel
    pas encore donné d'une fois dépassée y passe aussi, au lieu de sonner deux fois. Un rappel reporté (lendemain
    10 h) sonne à son heure : la fois de 9 h d'avant le report ne s'y ajoute pas."""
    wall_now = datetime.fromtimestamp(now).strftime("%Y-%m-%dT%H:%M")
    rows = con.execute("SELECT * FROM todo WHERE recur != '' AND remind_at != '' AND done_at IS NULL"
                       " AND remind_ts IS NOT NULL AND remind_ts >= 0 AND remind_ts <= ?", (now,)).fetchall()
    for row in rows:
        anchor = row["recur_anchor"] or row["remind_at"]
        try:
            first = next_occurrence(row["remind_at"], row["recur"], now=datetime.fromisoformat(row["remind_at"]),
                                    anchor=anchor)
            if (_remind_pair(first)[1] or now + 1) > now:
                continue
            wall, ts = _remind_pair(_series_occurrence(wall_now, row["recur"], anchor))
            base = _series_occurrence(row["remind_at"], row["recur"], anchor)
            due = _shift_due(row["due"], base, wall)
        except ValueError:
            continue
        if ts is None or ts > now or wall <= row["remind_at"]:
            continue
        # Vieille ligne sans début de série : il est gardé (sinon le 31 dériverait au 28, 02:30 à 03:30).
        con.execute("UPDATE todo SET remind_at = ?, remind_ts = ?, reminded = 0, due = ?, recur_done_at = NULL,"
                    " recur_prev = NULL, recur_anchor = CASE WHEN recur_anchor = '' THEN ? ELSE recur_anchor END,"
                    " updated_at = ? WHERE id = ? AND remind_at = ? AND remind_ts IS ?",
                    (wall, ts, due, anchor, now, row["id"], row["remind_at"], row["remind_ts"]))


def todo_pending_reminders() -> list[dict[str, Any]]:
    """Rappels arrivés à échéance et pas encore donnés, sans les marquer : ils ne le sont qu'une fois envoyés
    (todo_mark_reminded), pour qu'un redémarrage pendant l'envoi ne les perde pas. Une tâche répétée pas cochée
    passe d'abord à sa fois arrivée (_roll_recurring)."""
    # Instants comparés, pas heures murales : au changement d'heure d'automne, le « 02:15 » du second passage
    # ne part pas au premier.
    now = time.time()
    with _db() as con:
        _roll_recurring(con, now)
        return [_row(r) for r in con.execute(
            "SELECT * FROM todo WHERE remind_at != '' AND remind_ts <= ? AND reminded = 0 AND done_at IS NULL",
            (now,))]


def todo_mark_reminded(todo_id: int, remind_at: str, remind_ts: float | None = None) -> bool:
    """Rappel donné. Déplacé entre-temps (autre appareil) : pas marqué, il partira à sa nouvelle heure. Avec
    `remind_ts`, l'instant doit être le même aussi : reporté d'une heure au changement d'heure d'automne, un
    rappel garde son heure murale (« 02:15 » puis « 02:15 »)."""
    # Rappel répété : la fois cochée plus tôt est dépassée, les notifications d'avant ne valent plus rien de plus
    # (todo_stale_notice) ; celle-ci est la bonne.
    # « Annuler » ne vaut plus une fois la fois suivante donnée (recur_prev oublié) : il la referait sonner.
    q = ("UPDATE todo SET reminded = 1, recur_done_at = NULL, recur_prev = NULL"
         " WHERE id = ? AND remind_at = ? AND reminded = 0")
    args: list[Any] = [todo_id, remind_at]
    if remind_ts is not None:
        q += " AND remind_ts = ?"
        args.append(remind_ts)
    with _db() as con:
        return bool(con.execute(q, args).rowcount)


def todo_bucket(t: dict[str, Any], now: datetime | None = None) -> str:
    """Où tombe une tâche : retard, aujourdhui, bientot (7 jours), plustard ou fait. Même règle que le Studio
    (livekit_app/components/studio/work/rules.ts) : en retard = échéance passée, ou, sans échéance, rappel passé
    (d'une tâche répétée : passé depuis un autre jour).
    Un rappel du jour (passé ou non) range la tâche dans « aujourd'hui », même si son échéance est plus loin.
    « Rappel passé » compare des instants (remind_ts) ; les jours restent ceux de l'heure murale locale.
    `now` : heure locale de la machine sans fuseau, ou instant avec fuseau."""
    if t.get("done"):
        return "fait"
    now = now or datetime.now()
    now_ts = now.timestamp()
    if now.tzinfo is not None:
        now = datetime.fromtimestamp(now_ts)
    today = now.strftime("%Y-%m-%d")
    due, rem = (t.get("due") or "")[:10], t.get("remind_at") or ""
    rem_ts = _remind_instant(t) if rem else None
    rem_day = rem[:10]
    # Tâche répétée qui a sonné aujourd'hui : encore du jour, elle ne tarde qu'à partir du lendemain (et jusqu'à sa
    # fois suivante, où elle sonne de nouveau : _roll_recurring).
    rang_today = bool(t.get("recur")) and rem_day == today
    if (due < today) if due else (rem_ts is not None and rem_ts <= now_ts and not rang_today):
        return "retard"
    if today in (due, rem_day):
        return "aujourdhui"
    days = [d for d in (due, rem_day) if d and d > today]
    if not days:
        return "plustard"
    in7 = date.fromordinal(now.date().toordinal() + 7).isoformat()
    return "bientot" if min(days) <= in7 else "plustard"


def todos_urgent(now: datetime | None = None) -> list[dict[str, Any]]:
    """Tâches en retard ou du jour (pastille, résumé du matin), les retards d'abord."""
    rows = [(todo_bucket(t, now), t) for t in todo_list()]
    urgent = [(b, t) for b, t in rows if b in ("retard", "aujourdhui")]
    urgent.sort(key=lambda bt: (bt[0] != "retard", bt[1]["remind_at"] or bt[1]["due"]))
    return [t for _, t in urgent]


def todo_delete(todo_id: int) -> dict[str, Any]:
    if not 0 < todo_id <= _SQL_MAX:
        raise TodoNotFound(f"Tâche {todo_id} introuvable")
    with _db() as con:
        n = con.execute("DELETE FROM todo WHERE id = ?", (todo_id,)).rowcount
    if not n:
        raise TodoNotFound(f"Tâche {todo_id} introuvable")
    return {"ok": True, "id": todo_id}


# ---------------------------------------------------------------- tickets (GitHub)


def _gh() -> str:
    from .oskit import tool_path

    return shutil.which("gh", path=tool_path()) or "gh"


class TicketNotFound(RuntimeError):
    """Le ticket n'existe pas dans le dépôt (numéro mal tapé), par opposition à GitHub injoignable."""


# Réponse de GitHub pour un numéro qui n'est pas un ticket du dépôt (GraphQL : type NOT_FOUND).
_NOT_FOUND = re.compile(r"could not resolve to an? (?:issue|issueorpullrequest)|\bnot_found\b", re.I)


class GhTimeout(RuntimeError):
    """gh tué au bout du délai : GitHub a pu faire la demande quand même (ticket créé, réponse jamais arrivée)."""


class TicketsDisabled(RuntimeError):
    """Aucun dépôt de tickets configuré (work.github_repo vide) : les vues Tickets se masquent."""


async def _run_gh(*args: str, stdin: str | None = None, json_ok: bool = False) -> str:
    """Lance gh. `json_ok` (GraphQL) : gh sort en erreur dès que la réponse contient des « errors », même
    partielles ; la réponse JSON avec ses données est alors rendue, et _graphql trie ce qui est tolérable."""
    if not settings.work.enabled and "-R" in args:
        raise TicketsDisabled("Aucun dépôt de tickets configuré (work.github_repo)")
    try:
        proc = await asyncio.create_subprocess_exec(
            _gh(), *args,
            stdin=asyncio.subprocess.PIPE if stdin is not None else None,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
    except OSError as exc:
        # Les routes traduisent RuntimeError en message lisible (502) ; FileNotFoundError ferait une 500.
        raise RuntimeError("gh (GitHub CLI) introuvable : installe-le (https://cli.github.com) "
                           "puis lance « gh auth login »") from exc
    try:
        out, err = await asyncio.wait_for(proc.communicate(stdin.encode() if stdin is not None else None), 30)
    except TimeoutError:
        # GitHub qui ne répond pas : on tue gh (sinon les sondages du Studio l'empilent) et on
        # renvoie une erreur que les routes savent traduire.
        proc.kill()
        await proc.wait()
        raise GhTimeout("gh : délai dépassé (GitHub ne répond pas)") from None
    if proc.returncode != 0:
        if json_ok:
            try:
                if isinstance(json.loads(out.decode() or "null"), dict):
                    return out.decode()
            except ValueError:
                pass
        raise RuntimeError(err.decode().strip() or f"gh a échoué ({proc.returncode})")
    return out.decode()


_FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
_FENCE_CLOSE = re.compile(r"^\s*(`{3,}|~{3,})\s*$")


def _body_lines(body: str | None) -> list[str]:
    """Lignes du corps d'un ticket, coupées au seul retour à la ligne, comme GitHub et le Studio. str.splitlines()
    coupe aussi à U+2028, U+0085, \\x0b, \\x0c… : une étape qui en contient se coupait en deux, et cocher une étape
    réécrivait tout le corps avec de vrais retours à la place. Le \\r d'un corps écrit sous Windows reste en fin de
    ligne (réécrit tel quel)."""
    return (body or "").split("\n")


def _step_lines(lines: list[str]) -> list[tuple[int, re.Match[str]]]:
    """(numéro de ligne, case) des étapes du corps, hors blocs de code : une case citée dans un exemple n'est pas
    une étape, et ne doit décaler ni la lecture ni la case cochée. Bloc fermé comme en CommonMark : ligne du même
    caractère, au moins aussi longue, sans rien après (``` puis ```python dans le bloc ne le ferme pas)."""
    out, fence = [], ""
    for i, line in enumerate(lines):
        if fence:
            close = _FENCE_CLOSE.match(line)
            if close and close.group(1)[0] == fence[0] and len(close.group(1)) >= len(fence):
                fence = ""
            continue
        f = _FENCE.match(line)
        if f and not (f.group(1)[0] == "`" and "`" in line[f.end():]):
            fence = f.group(1)
            continue
        m = _STEP.match(line)
        if m:
            out.append((i, m))
    return out


def parse_steps(body: str) -> list[dict[str, Any]]:
    return [{"index": k, "text": m.group(4).strip(), "done": m.group(2) != " "}
            for k, (_, m) in enumerate(_step_lines(_body_lines(body)))]


def _status(issue: dict[str, Any]) -> str:
    if str(issue.get("state", "")).upper() == "CLOSED":
        return "fait"
    names = {lbl["name"] for lbl in issue.get("labels", [])}
    for s in ("bloqué", "en cours"):
        if s in names:
            return s
    return "à faire"


def _summary(issue: dict[str, Any]) -> dict[str, Any]:
    steps = parse_steps(issue.get("body", ""))
    return {
        "number": issue["number"],
        "title": issue["title"],
        "status": _status(issue),
        "labels": [lbl["name"] for lbl in issue.get("labels", []) if lbl["name"] not in STATUS_LABELS],
        "steps_done": sum(s["done"] for s in steps),
        "steps_total": len(steps),
        "next_step": next((s["text"] for s in steps if not s["done"]), None),
        "updated_at": issue.get("updatedAt"),
        "url": issue.get("url"),
    }


async def ticket_list(state: str = "open", label: str = "", search: str = "", limit: int = 50) -> list[dict[str, Any]]:
    args = ["issue", "list", "-R", REPO, "--state", state, "-L", str(limit),
            "--json", "number,title,state,labels,body,updatedAt,url"]
    if label:
        args += ["--label", label]
    if search:
        args += ["--search", search]
    issues = json.loads(await _run_gh(*args))
    order = {"en cours": 0, "bloqué": 1, "à faire": 2, "fait": 3}
    rows = [_summary(i) for i in issues]
    rows.sort(key=lambda t: (order[t["status"]], -t["number"]))
    return rows


async def _issue(number: int, comments: bool = False) -> dict[str, Any]:
    fields = "number,title,state,labels,body,updatedAt,url,createdAt"
    if comments:
        fields += ",comments"
    return json.loads(await _run_gh("issue", "view", str(number), "-R", REPO, "--json", fields))


def _owner_name() -> tuple[str, str]:
    owner, _, name = REPO.strip().partition("/")
    return owner, name


# Un ticket lié peut venir d'un autre dépôt (« autre/depot#3 bloque #12 ») : chaque référence porte son adresse et
# son dépôt, pour ne jamais l'ouvrir (ni la délier) comme le ticket du même numéro d'ici.
_WHERE = "url repository{nameWithOwner}"
_REL = f"number title state {_WHERE} labels(first:20){{nodes{{name}}}} body"
# Le coût GraphQL se calcule sur les `first` demandés, pas sur ce qui revient : les connexions
# imbriquées (blockedBy × labels) pesaient l'essentiel. 46 points par tableau avant, 13 après.
_ISSUE_FIELDS = f"""id number title state body url updatedAt createdAt
  labels(first:15){{nodes{{name}}}}
  parent{{number title state {_WHERE} labels(first:10){{nodes{{name}}}}}}
  subIssuesSummary{{total completed}}
  blockedBy(first:10){{nodes{{number title state {_WHERE} labels(first:6){{nodes{{name}}}}}}}}"""


async def _graphql(query: str, **variables: Any) -> dict[str, Any]:
    if not settings.work.enabled:
        raise TicketsDisabled("Aucun dépôt de tickets configuré (work.github_repo)")
    args = ["api", "graphql", "-f", f"query={query}"]
    for k, v in variables.items():
        args += ["-F" if isinstance(v, int) else "-f", f"{k}={v}"]
    data = json.loads(await _run_gh(*args, json_ok=True))
    errors = data.get("errors") or []
    # Une PR liée illisible (dépôt privé, SSO) ne doit pas faire tomber toute la fiche.
    tolerated = ("timelineItems", "closedByPullRequestsReferences")
    if errors and data.get("data") and all(any(k in (e.get("path") or []) for k in tolerated) for e in errors):
        errors = []
    if errors or not data.get("data"):
        raise RuntimeError("; ".join(e.get("message", "?") for e in errors) or "réponse de GitHub vide")
    return data["data"]


def _flat_labels(issue: dict[str, Any]) -> dict[str, Any]:
    labels = issue.get("labels")
    if isinstance(labels, dict):
        issue["labels"] = labels.get("nodes", [])
    return issue


def _rel(node: dict[str, Any] | None) -> dict[str, Any] | None:
    """Ticket lié (parent, partie, blocage). `external` : il vient d'un autre dépôt, `label` le nomme
    (« autre/depot#3 », « #3 » ici) et `url` l'ouvre sur GitHub."""
    if not node:
        return None
    _flat_labels(node)
    repo = ((node.get("repository") or {}).get("nameWithOwner") or "").strip()
    external = bool(repo) and not same_repo(repo)
    out = {"number": node["number"], "title": node["title"], "status": _status(node),
           "url": node.get("url"), "repo": repo or REPO.strip(), "external": external,
           "label": f"{repo}#{node['number']}" if external else f"#{node['number']}"}
    if "body" in node:
        steps = parse_steps(node.get("body", ""))
        out["steps_done"], out["steps_total"] = sum(x["done"] for x in steps), len(steps)
    return out


def _board_row(issue: dict[str, Any], open_todos: dict[int, int] | None = None) -> dict[str, Any]:
    _flat_labels(issue)
    row = _summary(issue)
    row["parent"] = _rel(issue.get("parent"))
    sub = issue.get("subIssuesSummary") or {}
    row["children_total"], row["children_done"] = sub.get("total", 0), sub.get("completed", 0)
    row["blocked_by"] = [r for r in (_rel(n) for n in (issue.get("blockedBy") or {}).get("nodes", [])) if r and r["status"] != "fait"]
    row["blocked"] = ticket_blocked(row["status"], row["blocked_by"])
    row["files"] = len(ticket_files(issue["number"]))
    row["todos"] = (open_todos if open_todos is not None else _open_todos_map()).get(issue["number"], 0)
    return row


# Le tableau est partagé par tous les clients (ordinateurs, téléphones, onglets) qui le relisent toutes les
# 30 s : sans cache, trois clients dépassaient à eux seuls le quota GraphQL (5 000 points/h) du
# compte, quota que les sessions Claude utilisent aussi. On garde les tickets bruts BOARD_TTL
# secondes, une seule requête à la fois ; toute écriture (Studio ou outils MCP) vide le cache.
BOARD_TTL = 60
_board_lock = asyncio.Lock()


def _board_file() -> Path:
    return settings.data_path / "board-cache.json"


def _load_board_cache() -> tuple[float, list[dict[str, Any]]] | None:
    # Relu au démarrage, périmé d'office : sert de secours si GitHub refuse juste après un redémarrage. Le fichier
    # porte son dépôt : celui d'un autre (réglage changé) est ignoré, comme l'ancien format qui n'en avait pas.
    try:
        data = json.loads(_board_file().read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not same_repo(data.get("repo")) or not isinstance(data.get("nodes"), list):
        return None
    return (0.0, data["nodes"])


_board_raw: tuple[float, list[dict[str, Any]]] | None = _load_board_cache()
# Dépôt du tableau en mémoire : un tableau d'un autre dépôt n'est ni servi ni compté (pastille).
_board_repo: str = REPO.strip()


def _board_mine() -> list[dict[str, Any]] | None:
    """Tickets bruts du tableau en mémoire, s'ils sont bien ceux du dépôt actuel."""
    return _board_raw[1] if _board_raw and same_repo(_board_repo) else None


def _board_file_mtime() -> float:
    if _board_raw is None:
        return 0.0
    try:
        return _board_file().stat().st_mtime
    except OSError:
        return 0.0


# Dernière lecture réussie (survit à un redémarrage par la date du fichier de cache), et, quand GitHub refuse et
# que l'ancien tableau est servi à la place : (heure de cette dernière lecture, erreur de GitHub). Les routes s'en
# servent pour dire « GitHub indisponible · tickets de HH:MM » au lieu de présenter l'ancien tableau comme frais.
_board_ok_at: float = _board_file_mtime()
board_stale: tuple[float, str] | None = None
# Génération du tableau : une lecture partie AVANT une écriture ne doit pas ranger son résultat
# (d'avant l'écriture) comme frais pour 60 s, sinon une carte déplacée revient dans sa colonne.
_board_gen = 0


def invalidate_board() -> None:
    """Marque le tableau périmé : la prochaine lecture refait la requête, mais garde l'ancien en
    secours si GitHub refuse (quota épuisé)."""
    global _board_raw, _board_gen
    _board_gen += 1
    if _board_raw:
        _board_raw = (0.0, _board_raw[1])


def after_restore() -> None:
    """tasks.db vient d'être restaurée (Réglages > Entretien) : les rattachements au dépôt déjà faits dans ce
    processus sont oubliés (la base restaurée peut dater d'avant), et le tableau est relu. Les rappels déjà
    passés de la copie sont marqués donnés : ils étaient en attente le jour de la sauvegarde et partiraient tous
    d'un coup."""
    _migrated.clear()
    invalidate_board()
    with _db() as con:
        con.execute("UPDATE todo SET reminded = 1 WHERE reminded = 0 AND remind_ts IS NOT NULL AND remind_ts <= ?",
                    (time.time(),))


# ---------------------------------------------------------------- qui touche un ticket
# Chaque écriture réussie est notée avec son auteur, pour que le Studio dise « Claude Code (terminal) a coché
# l'étape 2 il y a 4 min » au lieu de proposer « Confier à Claude » sur un ticket où quelqu'un travaille déjà.
# L'auteur vient, dans l'ordre : d'un réglage explicite (routes du Studio : toi ; modèle local : Nova), de
# NOVA_ACTOR (posé par Nova dans la config MCP des Claude et Gemini qu'elle lance), des variables que Claude
# Code (CLAUDECODE, CLAUDE_CODE_ENTRYPOINT) et Gemini CLI (GEMINI_CLI) posent pour leurs outils.
ACTOR_LABELS = {
    "studio": "Toi",
    "nova": "Nova",
    "claude-nova": "Claude (dans Nova)",
    "gemini-nova": "Gemini (dans Nova)",
    "claude-code-desktop": "Claude Code (app)",
    "claude-code-cli": "Claude Code (terminal)",
    "claude-code": "Claude Code",
    "gemini-cli": "Gemini CLI",
    "outil": "Outil externe",
}
# Agents qui travaillent hors du Studio : leur action récente signale « quelqu'un est déjà dessus ».
EXTERNAL_ACTORS = {"claude-code-desktop", "claude-code-cli", "claude-code", "gemini-cli", "outil"}
_actor: contextvars.ContextVar[str | None] = contextvars.ContextVar("work_actor", default=None)
_default_actor: str | None = None


def set_default_actor(actor: str) -> None:
    """Auteur des écritures de ce processus quand rien d'autre n'est précisé (le backend : Nova)."""
    global _default_actor
    _default_actor = actor


def acting_as(actor: str) -> contextvars.Token[str | None]:
    """Auteur des écritures de la tâche en cours (ex. une route du Studio : « studio »)."""
    return _actor.set(actor)


def current_actor() -> str:
    explicit = _actor.get() or os.environ.get("NOVA_ACTOR", "").strip()
    if explicit:
        return explicit
    if os.environ.get("CLAUDECODE") == "1" or os.environ.get("CLAUDE_CODE_ENTRYPOINT"):
        entry = os.environ.get("CLAUDE_CODE_ENTRYPOINT", "")
        return "claude-code-desktop" if "desktop" in entry else "claude-code-cli" if entry == "cli" else "claude-code"
    if os.environ.get("GEMINI_CLI") == "1":
        return "gemini-cli"
    return _default_actor or "outil"


def _activity_db() -> sqlite3.Connection:
    con = _db()
    con.execute(
        """CREATE TABLE IF NOT EXISTS ticket_activity (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket INTEGER NOT NULL,
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            at REAL NOT NULL
        )"""
    )
    con.execute("CREATE INDEX IF NOT EXISTS ticket_activity_t ON ticket_activity(ticket, at)")
    # Dépôt du ticket : le journal d'avant (sans dépôt) est rattaché une fois au dépôt actuel.
    if "repo" not in {r[1] for r in con.execute("PRAGMA table_info(ticket_activity)")}:
        _add_column(con, "ticket_activity", "repo", "TEXT NOT NULL DEFAULT ''")
    con.execute("CREATE INDEX IF NOT EXISTS ticket_activity_r ON ticket_activity(repo, ticket, at)")

    def assign() -> None:
        with con:
            con.execute("UPDATE ticket_activity SET repo = ? WHERE repo = ''", (REPO.strip(),))
    _migrate_once("activity", settings.data_path / "tasks.db", assign)
    return con


def record_activity(ticket: int, action: str, actor: str | None = None) -> None:
    try:
        with _activity_db() as con:
            con.execute("INSERT INTO ticket_activity (ticket, actor, action, at, repo) VALUES (?,?,?,?,?)",
                        (int(ticket), actor or current_actor(), action[:200], time.time(), REPO.strip()))
            # 60 jours suffisent : au-delà, la fiche montre le journal GitHub.
            con.execute("DELETE FROM ticket_activity WHERE at < ?", (time.time() - 60 * 86400,))
    except sqlite3.Error:
        pass   # le journal d'activité est un confort : il ne doit jamais faire échouer l'écriture


def _activity_row(r: sqlite3.Row) -> dict[str, Any]:
    return {"actor": r["actor"], "actor_label": ACTOR_LABELS.get(r["actor"], r["actor"]),
            "action": r["action"], "at": r["at"], "external": r["actor"] in EXTERNAL_ACTORS}


def ticket_activity(ticket: int, limit: int = 15) -> list[dict[str, Any]]:
    with _activity_db() as con:
        rows = con.execute("SELECT * FROM ticket_activity WHERE ticket=? AND repo=? COLLATE NOCASE "
                           "ORDER BY at DESC LIMIT ?", (int(ticket), REPO.strip(), limit)).fetchall()
    return [_activity_row(r) for r in rows]


def last_activity_map() -> dict[int, dict[str, Any]]:
    """Dernière action de chaque ticket (une requête pour tout le tableau)."""
    with _activity_db() as con:
        rows = con.execute(
            "SELECT a.* FROM ticket_activity a JOIN (SELECT ticket, MAX(at) m FROM ticket_activity "
            "WHERE repo = ?1 COLLATE NOCASE GROUP BY ticket) l ON a.ticket = l.ticket AND a.at = l.m "
            "WHERE a.repo = ?1 COLLATE NOCASE", (REPO.strip(),)).fetchall()
    return {r["ticket"]: _activity_row(r) for r in rows}


def _describe(name: str, args: dict[str, Any], result: Any) -> tuple[int | None, str]:
    """(ticket, phrase courte) d'une écriture, pour le journal d'activité."""
    number = args.get("number")
    if name == "ticket_create":
        number = result.get("number") if isinstance(result, dict) else None
        return number, "ticket créé"
    if name == "ticket_set_status":
        return number, f"statut passé à « {args.get('status')} »"
    if name == "ticket_step":
        step = args.get("step")
        label = f"étape {int(step) + 1}" if re.fullmatch(r"\d+", str(step), re.ASCII) else f"étape « {str(step)[:40]} »"
        return number, f"{label} {'cochée' if args.get('done', True) else 'décochée'}"
    if name == "ticket_add_steps":
        n = len(args.get("steps") or [])
        return number, f"{n} étape{'s' if n > 1 else ''} ajoutée{'s' if n > 1 else ''}"
    if name == "ticket_comment":
        text = " ".join(str(args.get("text", "")).split())
        return number, f"note au journal : {text[:80]}{'…' if len(text) > 80 else ''}"
    if name == "ticket_edit":
        return number, "ticket modifié"
    if name == "ticket_link":
        other = args.get("other")
        label = f"#{other}" if re.fullmatch(r"\d+", str(other).strip(), re.ASCII) else str(other).strip()
        return number, f"lien {'retiré' if args.get('remove') else 'ajouté'} ({args.get('kind')} {label})"
    return number, "ticket modifié"


def _writes(fn: Any) -> Any:
    """Écriture sur un ticket : vide le cache du tableau de CE processus (backend ou outils MCP
    nova-work, qui ont chacun le leur), même si l'écriture échoue à mi-chemin, et note l'action réussie
    avec son auteur."""
    sig = inspect.signature(fn)

    @functools.wraps(fn)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            result = await fn(*args, **kwargs)
        finally:
            invalidate_board()
        try:
            bound = sig.bind(*args, **kwargs)
            bound.apply_defaults()
            number, action = _describe(fn.__name__, dict(bound.arguments), result)
            if number:
                record_activity(int(number), action)
        except Exception:  # noqa: BLE001 - jamais au détriment de l'écriture elle-même
            pass
        return result

    return wrapper


async def _board_nodes(closed_days: int) -> list[dict[str, Any]]:
    global _board_raw, _board_ok_at, board_stale, _board_repo
    async with _board_lock:
        if _board_raw and not same_repo(_board_repo):
            _board_raw, board_stale = None, None   # tableau d'un autre dépôt : jamais servi, même en secours
        if _board_raw and time.time() - _board_raw[0] < BOARD_TTL:
            return _board_raw[1]
        # Les fermés sont filtrés par GitHub sur leur dernière mise à jour (une fermeture en est
        # une), puis ici sur la date de fermeture.
        cutoff = time.time() - closed_days * 86400
        since = datetime.fromtimestamp(cutoff, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        q = f"""query($o:String!,$n:String!,$s:DateTime!){{repository(owner:$o,name:$n){{
          open:issues(states:OPEN,first:60,orderBy:{{field:UPDATED_AT,direction:DESC}}){{nodes{{{_ISSUE_FIELDS}}}}}
          closed:issues(states:CLOSED,first:40,filterBy:{{since:$s}},orderBy:{{field:UPDATED_AT,direction:DESC}}){{nodes{{{_ISSUE_FIELDS} closedAt}}}}
        }}}}"""
        gen = _board_gen
        owner, name = _owner_name()
        try:
            repo = (await _graphql(q, o=owner, n=name, s=since))["repository"]
        except RuntimeError as exc:
            # Quota épuisé ou GitHub en panne : la dernière version connue vaut mieux qu'un tableau vide,
            # mais elle est marquée périmée (board_stale) pour que l'interface le dise.
            if _board_raw:
                board_stale = (_board_ok_at, str(exc) or "GitHub injoignable")
                return _board_raw[1]
            raise
        board_stale = None
        _board_ok_at = time.time()
        closed = [i for i in repo["closed"]["nodes"]
                  if datetime.fromisoformat(i["closedAt"].replace("Z", "+00:00")).timestamp() >= cutoff]
        _board_raw = (time.time() if gen == _board_gen else 0.0, repo["open"]["nodes"] + closed)
        _board_repo = REPO.strip()
        try:
            tmp = _board_file().with_suffix(".tmp")
            tmp.write_text(json.dumps({"repo": _board_repo, "nodes": _board_raw[1]}))
            tmp.replace(_board_file())
        except OSError:
            pass
        return _board_raw[1]


def ticket_blocked(status: str, blocked_by: list[dict[str, Any]]) -> bool:
    """Un ticket est bloqué s'il porte le statut « bloqué », ou s'il attend un ticket encore ouvert (`blocked_by` :
    ses blocages, faits compris ou non). Même règle partout : pastille, compteurs, résumé du matin, vue
    Aujourd'hui et tableau (livekit_app/components/studio/work/rules.ts). Un ticket fait n'est jamais bloqué."""
    if status == "fait":
        return False
    return status == "bloqué" or any(b.get("status") != "fait" for b in blocked_by)


def _node_blocked(node: dict[str, Any]) -> bool:
    """`ticket_blocked` d'un ticket brut du cache du tableau (réponse GraphQL)."""
    node = _flat_labels(copy.deepcopy(node))
    deps = [{"status": _status(_flat_labels(n))} for n in (node.get("blockedBy") or {}).get("nodes", []) if n]
    return ticket_blocked(_status(node), deps)


def attention_count() -> int:
    """Même règle que la pastille de l'icône du Studio : tâches en retard ou du jour (todo_bucket), plus tickets
    bloqués (ticket_blocked) du dernier tableau en cache (aucun appel GitHub ici)."""
    late = len(todos_urgent())
    blocked = 0
    nodes = _board_mine()
    if nodes and settings.work.enabled:
        blocked = sum(1 for n in nodes if _node_blocked(n))
    return late + blocked


async def ticket_board(closed_days: int = 14) -> list[dict[str, Any]]:
    """Tous les tickets ouverts plus ceux fermés depuis `closed_days` jours."""
    # Lignes recalculées à chaque appel : fichiers et rappels locaux restent à jour sans GitHub.
    nodes = await _board_nodes(closed_days)
    open_todos = _open_todos_map()   # une seule lecture de la todo pour tout le tableau
    rows = [_board_row(copy.deepcopy(i), open_todos) for i in nodes]
    try:
        last = last_activity_map()
    except sqlite3.Error:
        last = {}
    for row in rows:
        row["last_activity"] = last.get(row["number"])
        row["pr"] = _pr_badge(row["number"])
    return rows


async def ticket_get(number: int) -> dict[str, Any]:
    q = f"""query($o:String!,$n:String!,$k:Int!){{repository(owner:$o,name:$n){{issue(number:$k){{
      {_ISSUE_FIELDS}
      subIssues(first:50){{nodes{{{_REL}}}}}
      blocking(first:20){{nodes{{number title state {_WHERE} labels(first:10){{nodes{{name}}}}}}}}
      comments(last:20){{nodes{{author{{login}} createdAt body}}}}
      closedByPullRequestsReferences(first:10,includeClosedPrs:true){{nodes{{{_PR}}}}}
      timelineItems(itemTypes:[CROSS_REFERENCED_EVENT],last:20){{nodes{{... on CrossReferencedEvent{{source{{... on PullRequest{{{_PR}}}}}}}}}}}
    }}}}}}"""
    try:
        owner, name = _owner_name()
        issue = (await _graphql(q, o=owner, n=name, k=int(number)))["repository"]["issue"]
    except TicketsDisabled:
        raise
    except RuntimeError as exc:
        if _NOT_FOUND.search(str(exc)):
            raise TicketNotFound(f"Ticket {number} introuvable") from exc
        raise
    if not issue:
        raise TicketNotFound(f"Ticket {number} introuvable")
    out = _board_row(issue)
    out["body"] = issue.get("body", "")
    # Version du corps : ticket_edit(expected_version=…) refuse d'écraser un corps changé depuis cette lecture.
    out["version"] = body_version(out["body"])
    out["steps"] = parse_steps(out["body"])
    out["children"] = [_rel(n) for n in issue["subIssues"]["nodes"]]
    out["blocking"] = [_rel(n) for n in issue["blocking"]["nodes"]]
    out["blocked_by_all"] = [_rel(n) for n in (issue.get("blockedBy") or {}).get("nodes", [])]
    out["file_list"] = ticket_files(number)
    out["todo_list"] = [t for t in todo_list() if t.get("ticket") == number]   # du dépôt actuel seulement (_row)
    out["comments"] = [
        {"author": (c.get("author") or {}).get("login"), "at": c.get("createdAt"), "body": c.get("body", "")}
        for c in issue["comments"]["nodes"]
    ]
    out["prs"] = _linked_prs(issue)
    _prs_seen[int(number)] = (time.time(), REPO.strip(), out["prs"])
    try:
        out["activity"] = ticket_activity(number)
    except sqlite3.Error:
        out["activity"] = []
    return out


_PR = "number title state isDraft url commits(last:1){nodes{commit{statusCheckRollup{state}}}}"

# PR vues à la dernière ouverture de chaque fiche : posées sur sa carte du tableau sans les demander à GitHub pour
# tous les tickets (+23 % du coût GraphQL de chaque lecture du tableau, relu toutes les 30 s par chaque écran).
# Gardées PR_SEEN_TTL secondes : plus vieilles, l'état de la CI ou de la fusion ne veut plus rien dire.
PR_SEEN_TTL = 6 * 3600
_prs_seen: dict[int, tuple[float, str, list[dict[str, Any]]]] = {}


def _pr_badge(number: int) -> dict[str, Any] | None:
    """PR la plus utile du ticket (ouverte d'abord, sinon la plus récente) vue à la dernière ouverture de sa fiche."""
    seen = _prs_seen.get(number)
    if not seen or time.time() - seen[0] > PR_SEEN_TTL or not same_repo(seen[1]) or not seen[2]:
        return None
    pr = seen[2][0]
    return {"number": pr["number"], "state": pr["state"], "draft": pr["draft"], "checks": pr["checks"],
            "url": pr["url"], "count": len(seen[2]), "seen_at": seen[0]}


def _linked_prs(issue: dict[str, Any]) -> list[dict[str, Any]]:
    """PR qui ferment le ticket (« Fixes #N ») puis celles qui le mentionnent, sans doublon."""
    # Clé = adresse : une PR d'un autre dépôt qui cite le ticket peut porter le même numéro.
    closing = {n["url"] for n in (issue.get("closedByPullRequestsReferences") or {}).get("nodes", []) if n}
    seen: dict[str, dict[str, Any]] = {}
    nodes = list((issue.get("closedByPullRequestsReferences") or {}).get("nodes", []))
    nodes += [(t or {}).get("source") for t in (issue.get("timelineItems") or {}).get("nodes", [])]
    for pr in nodes:
        if not pr or "url" not in pr or pr["url"] in seen:
            continue
        commits = (pr.get("commits") or {}).get("nodes") or []
        rollup = ((commits[-1] or {}).get("commit") or {}).get("statusCheckRollup") if commits else None
        seen[pr["url"]] = {
            "number": pr["number"],
            "title": pr["title"],
            "state": pr["state"],
            "draft": bool(pr.get("isDraft")),
            "url": pr["url"],
            "checks": (rollup or {}).get("state"),
            "closes": pr["url"] in closing,
        }
    # Ouvertes d'abord, puis les plus récentes.
    return sorted(seen.values(), key=lambda p: (p["state"] != "OPEN", -p["number"]))


async def _node_ids(*numbers: int) -> list[str]:
    parts = " ".join(f"i{n}:issue(number:{int(n)}){{id}}" for n in numbers)
    owner, name = _owner_name()
    try:
        repo = (await _graphql(f"query($o:String!,$n:String!){{repository(owner:$o,name:$n){{{parts}}}}}",
                               o=owner, n=name))["repository"]
    except RuntimeError as exc:
        # Numéro absent : message de GitHub en anglais, et un 404 sur le ticket qu'on modifie, qui existe.
        if _NOT_FOUND.search(str(exc)):
            missing = re.findall(r"number of (\d+)", str(exc)) or [str(n) for n in numbers]
            raise ValueError(f"Ticket {', '.join('#' + m for m in missing)} introuvable") from None
        raise
    ids = []
    for n in numbers:
        node = repo.get(f"i{n}")
        if not node:
            raise ValueError(f"Ticket {n} introuvable")
        ids.append(node["id"])
    return ids


async def _external_node_id(repo: str, number: int) -> str:
    """Identifiant GraphQL d'un ticket d'un autre dépôt (lien vers « autre/depot#3 »)."""
    owner, _, name = repo.partition("/")
    q = "query($o:String!,$n:String!,$k:Int!){repository(owner:$o,name:$n){issue(number:$k){id}}}"
    try:
        node = ((await _graphql(q, o=owner, n=name, k=int(number))).get("repository") or {}).get("issue")
    except TicketsDisabled:
        raise
    except RuntimeError as exc:
        if _NOT_FOUND.search(str(exc)) or "could not resolve to a repository" in str(exc).lower():
            raise ValueError(f"Ticket {repo}#{number} introuvable (ou dépôt inaccessible)") from exc
        raise
    if not node:
        raise ValueError(f"Ticket {repo}#{number} introuvable (ou dépôt inaccessible)")
    return node["id"]


LINK_KINDS = ("parent", "enfant", "bloqué par", "bloque")
_REF = re.compile(r"^(?:https?://github\.com/)?([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)(?:#|/issues/)(\d+)/?$")


def parse_ref(other: int | str) -> tuple[str | None, int]:
    """Ticket à lier : « 12 », « #12 » (dépôt des tickets), « autre/depot#12 » ou son adresse GitHub. Rend
    (dépôt, numéro), dépôt None pour celui des tickets."""
    text = str(other).strip()
    if re.fullmatch(r"\d+", text.lstrip("#"), re.ASCII):
        repo, n = None, int(text.lstrip("#"))
    else:
        m = _REF.match(text)
        if not m:
            raise ValueError(f"Ticket à lier illisible : « {text[:60]} » (attendu 12, #12 ou propriétaire/dépôt#12)")
        repo, n = (None if same_repo(m.group(1)) else m.group(1)), int(m.group(2))
    if n <= 0:
        raise ValueError("Numéro de ticket invalide")
    return repo, n


def _blocking_path(start: int, goal: int, nodes: list[dict[str, Any]]) -> list[int] | None:
    """Chemin d'attente start → … → goal parmi les tickets ouverts du tableau (« #a attend #b » : b bloque a),
    ou None. Les blocages venus d'un autre dépôt et les tickets fermés ne comptent pas."""
    waits: dict[int, list[int]] = {}
    for node in nodes:
        if str(node.get("state", "")).upper() != "OPEN":
            continue
        for b in (node.get("blockedBy") or {}).get("nodes", []) or []:
            if not b or str(b.get("state", "")).upper() != "OPEN":
                continue
            if not same_repo((b.get("repository") or {}).get("nameWithOwner") or REPO):
                continue
            waits.setdefault(int(node["number"]), []).append(int(b["number"]))
    prev: dict[int, int | None] = {start: None}
    queue = [start]
    while queue:
        cur = queue.pop(0)
        if cur == goal:
            path = [cur]
            while prev[path[-1]] is not None:
                path.append(prev[path[-1]])  # type: ignore[arg-type]
            return path[::-1]
        for nxt in waits.get(cur, []):
            if nxt not in prev:
                prev[nxt] = cur
                queue.append(nxt)
    return None


_CHAIN_FIELDS = "number state blockedBy(first:10){nodes{number state repository{nameWithOwner}}}"
_CHAIN_MAX = 200


async def _with_missing_blockers(nodes: list[dict[str, Any]], start: int) -> list[dict[str, Any]]:
    """Tableau complété des tickets ouverts d'une chaîne d'attente partant de `start` qui n'y sont pas : il ne porte
    que les 60 ouverts les plus récents, et une boucle passant par un ticket plus ancien passait inaperçue. Parcours
    de proche en proche ; les tickets inconnus atteints sont lus par paquets, au plus _CHAIN_MAX en tout. Un échec
    (quota, délai) laisse la vérification sur ce qui est connu."""
    by_number = {int(n["number"]): n for n in nodes if n.get("number") is not None}

    def blockers(node: dict[str, Any]) -> list[int]:
        out = []
        for b in (node.get("blockedBy") or {}).get("nodes", []) or []:
            if b and str(b.get("state", "")).upper() == "OPEN" and \
                    same_repo((b.get("repository") or {}).get("nameWithOwner") or REPO):
                out.append(int(b["number"]))
        return out

    seen, frontier, fetched = {start}, [start], 0
    while frontier:
        missing = [n for n in frontier if n not in by_number]
        if missing and fetched < _CHAIN_MAX:
            batch = missing[:min(50, _CHAIN_MAX - fetched)]
            fetched += len(batch)
            owner, name = _owner_name()
            q = "query($o:String!,$n:String!){repository(owner:$o,name:$n){" + "".join(
                f"i{n}:issue(number:{n}){{{_CHAIN_FIELDS}}}" for n in batch) + "}}"
            try:
                repo = (await _graphql(q, o=owner, n=name)).get("repository") or {}
            except (RuntimeError, ValueError):
                repo = None
            if repo is None:
                fetched = _CHAIN_MAX   # plus de lecture : on finit le parcours sur le connu
            else:
                for n in batch:
                    node = repo.get(f"i{n}")
                    by_number[n] = node or {"number": n, "state": "CLOSED"}
                    if node:
                        nodes.append(node)
            continue   # le même front, maintenant lu (ou laissé de côté au-delà du plafond)
        nxt = []
        for n in frontier:
            node = by_number.get(n)
            if not node or str(node.get("state", "")).upper() != "OPEN":
                continue
            for b in blockers(node):
                if b not in seen:
                    seen.add(b)
                    nxt.append(b)
        frontier = nxt
    return nodes


async def _refuse_cycle(waiter: int, blocker: int) -> None:
    """« waiter attend blocker » ferait une boucle si blocker attend déjà (de proche en proche) waiter."""
    # Tableau relu : celui en cache (60 s, par processus) ignorerait un lien posé entre-temps par l'autre côté
    # (le Studio passe par le backend, Claude Code par le serveur MCP).
    invalidate_board()
    nodes = await _with_missing_blockers(list(await _board_nodes(14)), blocker)
    path = _blocking_path(blocker, waiter, nodes)
    if path:
        chain = f"#{waiter} attendrait #{blocker}" + "".join(f", qui attend #{n}" for n in path[1:])
        raise ValueError(f"Lien refusé : il créerait une boucle de blocages ({chain}). "
                         "Retire d'abord l'un de ces liens.")


async def ticket_reread(number: int) -> dict[str, Any]:
    """Fiche relue après une écriture réussie. Si la relecture échoue (délai, quota), l'écriture est faite : on
    le dit avec un avertissement au lieu d'une erreur, qui ferait recommencer (ticket, étape ou note en double)."""
    try:
        return await ticket_get(number)
    except TicketNotFound:
        raise
    except RuntimeError as exc:
        log.warning("ticket #%s écrit mais pas relu : %s", number, exc)
        return {"number": number, "saved": True,
                "warning": f"Enregistré sur GitHub, mais la fiche n'a pas pu être relue : {exc}"}


@_writes
async def ticket_link(number: int, other: int | str, kind: str, remove: bool = False) -> dict[str, Any]:
    """Lie deux tickets. kind (vu depuis `number`) : parent (other est le parent), enfant (other est une
    partie / un sous-ticket), bloqué par (other doit finir avant), bloque (number doit finir avant other).
    `other` : numéro d'un ticket du dépôt, ou « propriétaire/dépôt#N » pour un ticket d'un autre dépôt."""
    if kind not in LINK_KINDS:
        raise ValueError(f"Lien inconnu : {kind} (attendu : {', '.join(LINK_KINDS)})")
    other_repo, other_n = parse_ref(other)
    if other_repo is None and number == other_n:
        raise ValueError("Un ticket ne se lie pas à lui-même")
    if not remove and other_repo is None and kind in ("bloqué par", "bloque"):
        await _refuse_cycle(*((number, other_n) if kind == "bloqué par" else (other_n, number)))
    if other_repo is None:
        a, b = await _node_ids(number, other_n)
    else:
        (a,) = await _node_ids(number)
        b = await _external_node_id(other_repo, other_n)
    if kind == "parent":
        parent, child, mut = b, a, "SubIssue"
    elif kind == "enfant":
        parent, child, mut = a, b, "SubIssue"
    elif kind == "bloqué par":
        parent, child, mut = a, b, "BlockedBy"
    else:
        parent, child, mut = b, a, "BlockedBy"
    verb = "remove" if remove else "add"
    if mut == "SubIssue":
        extra = "" if remove else ", replaceParent: true"
        m = f'mutation{{{verb}SubIssue(input:{{issueId:"{parent}", subIssueId:"{child}"{extra}}}){{issue{{number}}}}}}'
    else:
        m = f'mutation{{{verb}BlockedBy(input:{{issueId:"{parent}", blockingIssueId:"{child}"}}){{issue{{number}}}}}}'
    await _graphql(m)
    return await ticket_reread(number)


_labels_ready: set[str] = set()


async def _ensure_status_labels() -> None:
    """Étiquettes de statut présentes dans le dépôt. « --force » : créer une étiquette qui existe déjà (deux cartes
    déplacées en même temps, ou le Studio et Claude) n'est pas une erreur, et aucune liste limitée à 200
    étiquettes n'est lue. Une fois par dépôt et par processus."""
    if REPO in _labels_ready:
        return
    for name, color in STATUS_LABELS.items():
        await _run_gh("label", "create", name, "-R", REPO, "--color", color, "--description", "Statut (Nova)",
                      "--force")
    _labels_ready.add(REPO)


_MISSING_LABEL = re.compile(r"could not add label: '([^']+)' not found", re.I)
# Puce tapée par habitude devant une étape (« - », « * », « 1. », « [ ] », « - [x] ») : la case est ajoutée par Nova.
_STEP_MARK = re.compile(r"^(?:[-*+•]\s+|\d+[.)]\s+)?(?:\[[ xX]?\]\s*)?")


def _steps_md(steps: list[str]) -> str:
    # Une étape tient sur une ligne : un retour à la ligne y glisserait d'autres lignes (« - [x] … » déjà cochée).
    lines = (_STEP_MARK.sub("", " ".join(str(x).split()), count=1).strip() for x in steps)
    return "\n".join(f"- [ ] {t}" for t in lines if t)


@_writes
async def ticket_create(title: str, body: str = "", steps: list[str] | None = None, labels: list[str] | None = None,
                        parent: int | None = None) -> dict[str, Any]:
    title = title.strip()
    if not title:
        raise ValueError("Titre vide")
    if parent:
        # Parent vérifié AVANT de créer : un numéro mal tapé faisait créer le ticket, puis échouer le lien (erreur
        # rendue, ticket bien là), et chaque nouvel essai en créait un autre.
        await _node_ids(int(parent))
    text = body.strip()
    if steps:
        text = (text + "\n\n## Étapes\n" if text else "## Étapes\n") + _steps_md(steps)
    args = ["issue", "create", "-R", REPO, "--title", title, "--body-file", "-"]
    for lbl in labels or []:
        args += ["--label", lbl]
    started = time.time()
    warning = ""
    try:
        try:
            out = await _run_gh(*args, stdin=text or " ")
        except GhTimeout:
            raise
        except RuntimeError as exc:
            # Étiquette absente du dépôt (« plan » n'existe pas par défaut sur GitHub) : gh refuse AVANT de créer le
            # ticket. On la crée (sans --force : une étiquette du même nom n'est jamais repeinte), puis on réessaie.
            missing = _MISSING_LABEL.findall(str(exc))
            if not missing:
                raise
            for name in missing:
                with contextlib.suppress(RuntimeError):   # créée entre-temps ailleurs : rien à faire
                    await _run_gh("label", "create", name, "-R", REPO, "--color", "BFD4F2",
                                  "--description", "Étiquette (Nova)")
            out = await _run_gh(*args, stdin=text or " ")
        url = out.strip().splitlines()[-1]
        number = int(url.rstrip("/").rsplit("/", 1)[-1])
    except GhTimeout:
        # GitHub a pu créer le ticket sans que la réponse arrive : le rendre (parent compris) plutôt qu'une erreur,
        # qui ferait recréer un doublon au nouvel essai.
        late = await _created_meanwhile(title, text, started)
        if late is None:
            raise GhTimeout("GitHub ne répond pas : le ticket a peut-être été créé quand même, regarde le tableau "
                            "avant de recommencer") from None
        number, warning = late, f"GitHub a répondu en retard : le ticket #{late} est bien créé"
    if parent:
        try:
            out = await ticket_link(number, int(parent), "parent")
        except (RuntimeError, ValueError) as exc:
            # Le ticket existe : on le rend (pas d'erreur, qui ferait recréer un doublon), avec ce qui a manqué.
            out = await ticket_reread(number)
            out["warning"] = " ; ".join(filter(None, [
                warning, f"Ticket #{number} créé, mais pas rattaché au parent #{parent} : {exc}"]))
            return out
    else:
        out = await ticket_reread(number)
    if warning:
        out["warning"] = " ; ".join(filter(None, [warning, out.get("warning")]))
    return out


_LATE_TRIES, _LATE_WAIT_S = 3, 3.0


async def _created_meanwhile(title: str, text: str, since: float) -> int | None:
    """Ticket créé par cette demande malgré le délai : même titre et même texte, créé depuis `since` (une minute de
    marge pour l'horloge de GitHub) ; le plus ancien s'il y en a plusieurs. Lu dans la liste des derniers créés (pas
    par la recherche de GitHub, en retard justement quand GitHub est lent), en quelques essais espacés."""
    for attempt in range(_LATE_TRIES):
        if attempt:
            await asyncio.sleep(_LATE_WAIT_S)
        try:
            raw = await _run_gh("issue", "list", "-R", REPO, "--state", "all", "--limit", "20",
                                "--json", "number,title,createdAt,body")
            rows = json.loads(raw or "[]")
        except (RuntimeError, ValueError):
            continue
        found = []
        for r in rows:
            try:
                at = datetime.fromisoformat(str(r.get("createdAt", "")).replace("Z", "+00:00")).timestamp()
            except ValueError:
                continue
            if str(r.get("title", "")).strip() == title and str(r.get("body") or "").strip() == text.strip() \
                    and at >= since - 60:
                found.append(int(r["number"]))
        if found:
            return min(found)
    return None


async def _write_body(number: int, body: str) -> None:
    await _run_gh("issue", "edit", str(number), "-R", REPO, "--body-file", "-", stdin=body)


@_writes
async def ticket_set_status(number: int, status: str) -> dict[str, Any]:
    if status not in STATUSES:
        raise ValueError(f"Statut inconnu : {status} (attendu : {', '.join(STATUSES)})")
    issue = await _issue(number)
    current = _status(issue)
    if status == "fait":
        if current != "fait":
            await _run_gh("issue", "close", str(number), "-R", REPO)
        # Fermé : plus « en cours » ni « bloqué » (rouvert, il repartirait sinon avec son ancien statut).
        stale = [name for name in STATUS_LABELS if any(lbl["name"] == name for lbl in issue.get("labels", []))]
        if stale:
            args = ["issue", "edit", str(number), "-R", REPO]
            for name in stale:
                args += ["--remove-label", name]
            await _run_gh(*args)
    else:
        if current == "fait":
            await _run_gh("issue", "reopen", str(number), "-R", REPO)
        await _ensure_status_labels()
        args = ["issue", "edit", str(number), "-R", REPO]
        for name in STATUS_LABELS:
            if name == status:
                args += ["--add-label", name]
            elif any(lbl["name"] == name for lbl in issue.get("labels", [])):
                args += ["--remove-label", name]
        if len(args) > 5:
            await _run_gh(*args)
    out = await ticket_reread(number)
    out["previous_status"] = current   # les alertes ne redisent pas « bloqué » à un ticket qui l'était déjà
    return out


def body_version(body: str | None) -> str:
    """Version du corps d'un ticket (rendue par ticket_get) : empreinte courte de son texte."""
    text = (body or "").replace("\r\n", "\n")
    return hashlib.sha256(text.encode()).hexdigest()[:16]


class TicketConflict(ValueError):
    """Le corps du ticket a changé depuis la lecture de l'auteur de l'écriture (409 côté routes)."""


CONFLICT_MESSAGE = "Le ticket a changé depuis ta lecture : relis-le (ticket_get) puis recommence"


@_writes
async def ticket_edit(number: int, title: str | None = None, body: str | None = None,
                      add_labels: list[str] | None = None, remove_labels: list[str] | None = None,
                      expected_version: str | None = None) -> dict[str, Any]:
    """Modifie titre, corps, étiquettes. `expected_version` (la `version` de ticket_get) : refusé, sans rien
    écrire, si le corps a changé depuis cette lecture (une étape cochée dans le Studio entre-temps serait
    défaite par un corps complet réécrit de mémoire). La vérification et l'écriture se font sous le verrou du
    ticket, partagé avec les étapes cochées (même processus ou non)."""
    args = ["issue", "edit", str(number), "-R", REPO]
    if title:
        args += ["--title", title]
    for lbl in add_labels or []:
        args += ["--add-label", lbl]
    for lbl in remove_labels or []:
        args += ["--remove-label", lbl]
    guard = (expected_version or "").strip()
    async with _body_lock(number) if body is not None or guard else contextlib.nullcontext():
        if guard and body_version((await _issue(number)).get("body")) != guard:
            raise TicketConflict(CONFLICT_MESSAGE)
        if len(args) > 5:
            await _run_gh(*args)
        if body is not None:
            await _write_body(number, body)
    return await ticket_reread(number)


# Cocher une étape ou en ajouter relit tout le corps puis le réécrit : deux écritures du même ticket en même temps
# (deux cases cochées coup sur coup) feraient perdre la première. Un verrou par ticket les met en file, dans ce
# processus et entre processus (le Studio passe par le backend, Claude Code par le serveur MCP nova-work) : un
# fichier verrouillé dans le dossier de données, commun aux deux.
_body_locks: dict[int, asyncio.Lock] = {}


def _lock_file(path: Path) -> Any:
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+b")  # noqa: SIM115 - fermé par _unlock_file
    if os.name == "nt":
        import msvcrt

        while True:
            try:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
                break
            except OSError:   # LK_LOCK abandonne après 10 s : on attend encore
                time.sleep(0.05)
    else:
        import fcntl

        fcntl.flock(f, fcntl.LOCK_EX)
    return f


def _unlock_file(f: Any) -> None:
    try:
        if os.name == "nt":
            import msvcrt

            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(f, fcntl.LOCK_UN)
    finally:
        f.close()


@contextlib.asynccontextmanager
async def _body_lock(number: int) -> AsyncIterator[None]:
    async with _body_locks.setdefault(int(number), asyncio.Lock()):
        f = await asyncio.to_thread(_lock_file, settings.data_path / "locks" / f"ticket-{int(number)}.lock")
        try:
            yield
        finally:
            _unlock_file(f)


@_writes
async def ticket_step(number: int, step: int | str, done: bool = True, text: str | None = None) -> dict[str, Any]:
    """Coche ou décoche une étape, désignée par son index (0 = la première) ou un bout de son texte. Avec un index,
    `text` (le texte de l'étape vue par le client) est vérifié : le plan a pu changer entre-temps (étape ajoutée,
    retirée, réordonnée ailleurs) et l'index désignerait une autre étape. Sans `text` (anciens clients), l'index
    seul fait foi."""
    async with _body_lock(number):
        issue = await _issue(number)
        lines = _body_lines(issue.get("body"))
        found = _step_lines(lines)
        by_index = isinstance(step, int) or bool(re.fullmatch(r"\d+", str(step).strip(), re.ASCII))
        target = None
        if by_index:
            k = int(step)
            if 0 <= k < len(found):
                target = found[k]
                if text is not None and target[1].group(4).strip() != text.strip():
                    raise ValueError(f"Le plan du ticket {number} a changé : l'étape {k + 1} n'est plus "
                                     f"« {text.strip()[:60]} ». Recharge le ticket puis recommence.")
        else:
            # Par le texte : le texte exact d'abord, sinon un bout de texte parmi les étapes pas encore dans l'état
            # voulu (« tests » ne recoche pas « Écrire les tests », déjà faite, au lieu de « Lancer les tests »).
            want = str(step).strip().lower()
            exact = [f for f in found if f[1].group(4).strip().lower() == want]
            todo = [f for f in found if want in f[1].group(4).lower() and (f[1].group(2).lower() == "x") != done]
            if exact:
                target = exact[0]
            elif len(todo) > 1:
                names = " ; ".join(f"« {f[1].group(4).strip()[:50]} »" for f in todo[:4])
                raise ValueError(f"Plusieurs étapes correspondent à « {step} » : {names}. Donne le texte exact.")
            elif todo:
                target = todo[0]
            else:
                target = next((f for f in found if want in f[1].group(4).lower()), None)
        if target is None:
            raise ValueError(f"Étape « {step} » introuvable dans le ticket {number}")
        i, m = target
        lines[i] = f"{m.group(1)}{'x' if done else ' '}{m.group(3)}{m.group(4)}"
        await _write_body(number, "\n".join(lines))
    return await ticket_reread(number)


@_writes
async def ticket_add_steps(number: int, steps: list[str]) -> dict[str, Any]:
    async with _body_lock(number):
        issue = await _issue(number)
        body = (issue.get("body") or "").rstrip()
        added = _steps_md(steps)
        if not added:
            raise ValueError("Aucune étape à ajouter (texte vide)")
        if not parse_steps(body):
            body += "\n\n## Étapes"
        await _write_body(number, body + "\n" + added)
    return await ticket_reread(number)


@_writes
async def ticket_comment(number: int, text: str) -> dict[str, Any]:
    await _run_gh("issue", "comment", str(number), "-R", REPO, "--body-file", "-", stdin=text)
    return {"ok": True, "number": number}


async def ticket_file_comment(number: int, text: str) -> None:
    """Commentaire automatique d'un fichier joint : le journal a déjà sa ligne « fichier joint : … », pas une
    seconde « note au journal »."""
    await _run_gh("issue", "comment", str(number), "-R", REPO, "--body-file", "-", stdin=text)


# ---------------------------------------------------------------- fichiers joints (sur le Mac)

_SAFE = re.compile(r"[^\w.\- ()]+", re.UNICODE)


def _files_root() -> Path:
    return settings.data_path / "work-files"


def _migrate_files() -> None:
    """Dossiers d'avant (work-files/ticket-N, sans dépôt) : déplacés une fois sous le dépôt actuel. Un dossier
    déjà présent des deux côtés est fusionné, un nom déjà pris renuméroté (« log (2).txt »)."""
    root = _files_root()

    def move() -> None:
        try:
            legacy = [d for d in root.iterdir() if d.is_dir() and re.fullmatch(r"ticket-\d+", d.name)]
        except OSError:
            return
        for d in legacy:
            target = root / _repo_slug() / d.name
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                if not target.exists():
                    d.rename(target)
                    continue
                for f in list(d.iterdir()):
                    f.rename(_free_name(target, f.name) if (target / f.name).exists() else target / f.name)
                d.rmdir()
            except OSError:
                pass   # rien de perdu : le dossier reste où il était, réessayé au prochain démarrage
    _migrate_once("files", root, move)


def files_dir(number: int) -> Path:
    """Fichiers joints d'un ticket : work-files/<propriétaire>__<dépôt>/ticket-N (un ticket #3 d'un autre dépôt
    n'a pas les fichiers de celui d'ici)."""
    _migrate_files()
    return _files_root() / _repo_slug() / f"ticket-{int(number)}"


def ticket_files(number: int) -> list[dict[str, Any]]:
    d = files_dir(number)
    if not d.is_dir():
        return []
    return [
        {"name": f.name, "size": f.stat().st_size, "path": str(f), "mtime": f.stat().st_mtime}
        for f in sorted(d.iterdir(), key=lambda f: f.stat().st_mtime)
        if f.is_file() and not f.name.startswith(".")
    ]


def _free_name(d: Path, name: str) -> Path:
    name = _SAFE.sub("_", Path(name).name).strip()
    if name.strip(".") == "":   # « . », « .. » : pas un nom de fichier
        name = "fichier"
    # Fichier caché (« .env ») : la liste des fichiers du ticket les ignore, il serait enregistré sans jamais
    # apparaître ni pouvoir être retiré du Studio.
    name = name.lstrip(".") or "fichier"
    stem, suffix = Path(name).stem, Path(name).suffix
    if len(suffix.encode()) > 20:  # « extension » démesurée : elle fait partie du nom
        stem, suffix = name, ""
    # 255 octets au plus par nom (APFS, ext4, NTFS) : on coupe sans casser un caractère, avec de la marge pour
    # l'extension et « (N) ».
    stem = stem.encode()[:200].decode("utf-8", "ignore").strip() or "fichier"
    target, i = d / f"{stem}{suffix}", 2
    while target.exists():
        target = d / f"{stem} ({i}){suffix}"
        i += 1
    return target


def ticket_save_file(number: int, name: str, data: bytes) -> dict[str, Any]:
    d = files_dir(number)
    d.mkdir(parents=True, exist_ok=True)
    target = _free_name(d, name)
    target.write_bytes(data)
    record_activity(number, f"fichier joint : {target.name}")
    return {"name": target.name, "size": len(data), "path": str(target)}


def ticket_attach_path(number: int, source: str) -> dict[str, Any]:
    src = Path(source).expanduser()
    if not src.is_file():
        raise ValueError(f"Fichier introuvable : {src}")
    if src.stat().st_size > 200 * 1024 * 1024:
        raise ValueError("Fichier trop gros (plus de 200 Mo)")
    d = files_dir(number)
    d.mkdir(parents=True, exist_ok=True)
    target = _free_name(d, src.name)
    shutil.copy2(src, target)
    record_activity(number, f"fichier joint : {target.name}")
    return {"name": target.name, "size": target.stat().st_size, "path": str(target)}


def ticket_file_path(number: int, name: str) -> Path:
    d = files_dir(number).resolve()
    f = (d / name).resolve()
    if f.parent != d or not f.is_file():
        raise ValueError("Fichier introuvable")
    return f


def ticket_delete_file(number: int, name: str) -> dict[str, Any]:
    ticket_file_path(number, name).unlink()
    record_activity(number, "fichier joint retiré")
    return {"ok": True}


def _open_todos_map() -> dict[int, int]:
    """Nombre de tâches ouvertes liées à chaque ticket (une requête pour tout le tableau)."""
    with _db() as con:
        return {r[0]: r[1] for r in con.execute(
            "SELECT ticket, COUNT(*) FROM todo WHERE ticket IS NOT NULL AND done_at IS NULL"
            " AND (ticket_repo IS NULL OR ticket_repo = ? COLLATE NOCASE) GROUP BY ticket", (REPO.strip(),))}
