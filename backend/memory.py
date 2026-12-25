"""Mémoire : historique SQLite persistant + RAG local (bge-m3 via Ollama) sur ~/NovaMemory."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sqlite3
import threading
import time
import unicodedata
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any

import httpx
import numpy as np

from . import compaction, llm
from .config import settings

log = logging.getLogger("nova.memory")

INDEXED_SUFFIXES = {".md", ".markdown", ".txt", ".org", ".rst", ".json", ".yaml", ".yml", ".csv",
                    ".py", ".js", ".ts", ".tsx", ".html", ".css", ".sh", ".swift", ".php", ".sql"}
MAX_FILE_BYTES = 2_000_000
CHUNK_CHARS = 1200
CHUNK_OVERLAP = 200
EMBED_COOLDOWN_S = 60.0          # serveur d'embeddings injoignable : pas de nouvel appel pendant ce temps
EMBED_KEY = "embed_index"        # kv : modèle et dimension des vecteurs enregistrés
VERSION_KEY = "memory_index_version"   # kv : augmente à chaque changement de l'index

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY, title TEXT, created_at REAL, updated_at REAL, meta TEXT DEFAULT '{}');
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL, role TEXT NOT NULL,
    content TEXT NOT NULL, engine TEXT, model TEXT, tokens_per_s REAL, created_at REAL,
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, id);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, mtime REAL, size INTEGER);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT NOT NULL, idx INTEGER, text TEXT, embedding BLOB);
CREATE INDEX IF NOT EXISTS idx_chunks_path ON chunks(path);
"""


def chunk_text(text: str) -> list[str]:
    """Découpe par paragraphes en blocs d'environ CHUNK_CHARS, avec recouvrement."""
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks: list[str] = []
    current = ""
    for para in paragraphs:
        if len(para) > CHUNK_CHARS:  # paragraphe géant : le bloc en cours part seul, puis coupe dure
            if current:
                chunks.append(current)
                current = ""
            while len(para) > CHUNK_CHARS:
                chunks.append(para[:CHUNK_CHARS])
                para = para[CHUNK_CHARS - CHUNK_OVERLAP:]
        if len(current) + len(para) + 2 > CHUNK_CHARS and current:
            chunks.append(current)
            current = current[-CHUNK_OVERLAP:] + "\n\n" + para
        else:
            current = (current + "\n\n" + para).strip()
    if current:
        chunks.append(current)
    return chunks


def conversation_title(first_text: str, limit: int = 80) -> str:
    """Titre tiré du premier message : coupé entre deux mots, avec « … », jamais au milieu d'un mot."""
    text = " ".join(first_text.split())
    if len(text) <= limit:
        return text or "Conversation"
    cut = text[:limit].rsplit(" ", 1)[0] if " " in text[:limit] else text[:limit]
    return cut.rstrip(" ,;:.-") + "…"


def normalize(text: str) -> str:
    """Texte sans casse ni accents (« Été » -> « ete ») : la recherche par mots-clés les ignore des deux côtés."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _blob(vector: Any) -> bytes | None:
    return None if vector is None else np.asarray(vector, dtype=np.float32).tobytes()


class EmbeddingsUnavailable(RuntimeError):
    """Serveur d'embeddings injoignable ou sans le modèle (déjà signalé une fois dans le journal)."""


class MemoryStore:
    def __init__(self, db_path: Path, memory_dir: Path, embed_base_url: str, embed_model: str):
        self.memory_dir = memory_dir
        self.db_path = db_path   # montré dans le panneau Session du Studio
        self.embed_base_url = embed_base_url.rstrip("/")
        self.embed_model = embed_model
        self._db = sqlite3.connect(db_path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys=ON")
        # Recherche des conversations sans casse ni accents (« video » trouve « Vidéos »).
        self._db.create_function("nova_fold", 1, lambda t: normalize(t) if isinstance(t, str) else t,
                                 deterministic=True)
        self._ensure_schema()
        self._lock = threading.Lock()
        self._index_lock = asyncio.Lock()
        self._matrix: np.ndarray | None = None
        self._meta: list[tuple[str, str]] = []
        self._loaded_version: Any = None
        self._embed_retry_at = 0.0   # time.monotonic() avant lequel le serveur d'embeddings n'est pas rappelé
        self._embed_down = False
        self.last_index: dict[str, Any] = {}

    def _ensure_schema(self) -> None:
        """Tables et colonnes ajoutées au fil des versions : à l'ouverture, et après une restauration (une
        sauvegarde peut dater d'avant une colonne)."""
        self._db.executescript(SCHEMA)
        # Récit d'une IA de code gardé avec sa réponse (backend/agent_events.py), ajouté aux bases existantes.
        if "agent" not in {r["name"] for r in self._db.execute("PRAGMA table_info(messages)")}:
            self._add_column("messages", "agent TEXT")
        # Texte normalisé (sans casse ni accents) de chaque chunk, pour la recherche par mots-clés.
        if "norm" not in {r["name"] for r in self._db.execute("PRAGMA table_info(chunks)")}:
            self._add_column("chunks", "norm TEXT")

    def _add_column(self, table: str, ddl: str) -> None:
        """Colonne ajoutée à une base d'avant. Le backend et le serveur MCP nova-memory ouvrent la base en même
        temps après une mise à jour : celui qui arrive en second la trouve déjà là, ce n'est pas une erreur."""
        try:
            self._db.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")
        except sqlite3.OperationalError as exc:
            if "duplicate column" not in str(exc).lower():
                raise

    def restore_from(self, src: Path, progress: Any = None) -> None:
        """Remplace le contenu de la base ouverte par celui de `src` (Réglages > Entretien > Restaurer), par
        l'API de sauvegarde de SQLite : la base reste ouverte et en WAL, les autres processus (serveur MCP
        nova-memory) la relisent normalement. La version de l'index repart au-dessus de l'ancienne et de la
        restaurée, et la matrice des vecteurs est relâchée : aucun processus ne garde l'index d'avant."""
        before = self._index_version()
        with self._lock, closing(sqlite3.connect(src)) as source:
            source.backup(self._db, progress=progress)
            self._ensure_schema()
        after = self._index_version()
        try:
            version = max(int(before or 0), int(after or 0)) + 1
        except (TypeError, ValueError):
            version = int(time.time())
        self.kv_set(VERSION_KEY, version)
        self._matrix, self._meta, self._loaded_version = None, [], None

    def kv_all(self) -> dict[str, str]:
        """Réglages et états gardés dans kv, bruts (restauration : remis tels quels après)."""
        with self._lock:
            return {r["key"]: r["value"] for r in self._db.execute("SELECT key, value FROM kv")}

    def kv_replace(self, values: dict[str, str]) -> None:
        """Remet kv tel qu'il était (sauf la version de l'index, relevée par restore_from)."""
        with self._lock:
            version = self._db.execute("SELECT value FROM kv WHERE key = ?", (VERSION_KEY,)).fetchone()
            self._db.execute("BEGIN")   # connexion en autocommit : une seule transaction pour tout remettre
            try:
                self._db.execute("DELETE FROM kv")
                self._db.executemany("INSERT INTO kv (key, value) VALUES (?, ?)",
                                     [(k, v) for k, v in values.items() if k != VERSION_KEY])
                if version is not None:
                    self._db.execute("INSERT INTO kv (key, value) VALUES (?, ?)", (VERSION_KEY, version["value"]))
                self._db.execute("COMMIT")
            except Exception:
                self._db.execute("ROLLBACK")
                raise

    def _q(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, params).fetchall()

    def close(self) -> None:
        """Arrêt du backend : le journal WAL est reporté dans la base, puis vidé. Sans ça, nova.sqlite3-wal reste
        sur le disque et serait rejoué sur une sauvegarde recopiée à la place de la base."""
        with self._lock:
            self._db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            self._db.close()

    # ---------- conversations ----------
    def create_conversation(self, title: str = "Nouvelle conversation", cid: str | None = None) -> str:
        cid = cid or uuid.uuid4().hex[:12]
        now = time.time()
        self._q("INSERT OR IGNORE INTO conversations (id, title, created_at, updated_at) VALUES (?,?,?,?)",
                (cid, title, now, now))
        return cid

    def has_conversation(self, cid: str) -> bool:
        return bool(self._q("SELECT 1 FROM conversations WHERE id=?", (cid,)))

    def ensure_conversation(self, cid: str | None, first_text: str, create_with_id: bool = False) -> str:
        """Conversation existante, sinon une nouvelle. `create_with_id` garde l'identifiant fourni
        (clients externes comme l'app Enchanted, qui ont leur propre identité de conversation)."""
        if cid and self._q("SELECT 1 FROM conversations WHERE id=?", (cid,)):
            return cid
        return self.create_conversation(conversation_title(first_text), cid if create_with_id else None)

    def add_message(self, cid: str, role: str, content: str, engine: str | None = None,
                    model: str | None = None, tokens_per_s: float | None = None,
                    agent: list[dict[str, Any]] | None = None, touch: bool = True) -> bool:
        """Ajoute un message. Faux, sans erreur, quand la conversation a été supprimée entre-temps (suppression
        pendant une réponse en cours) : le message n'a plus où aller, ce n'est pas une panne. `touch` faux : la
        conversation garde sa place dans la liste (résumé automatique)."""
        now = time.time()
        trace = json.dumps(agent, ensure_ascii=False) if agent else None
        try:
            self._q("INSERT INTO messages (conversation_id, role, content, engine, model, tokens_per_s, created_at, "
                    "agent) VALUES (?,?,?,?,?,?,?,?)", (cid, role, content, engine, model, tokens_per_s, now, trace))
        except sqlite3.IntegrityError:
            if self.has_conversation(cid):
                raise
            log.info("Message %s non gardé : la conversation %s a été supprimée pendant la réponse", role, cid)
            return False
        if touch:
            self._q("UPDATE conversations SET updated_at=? WHERE id=?", (now, cid))
        return True

    def history_ids(self, cid: str, after: int = 0) -> list[int]:
        """Rangs des messages rendus par `history`, dans le même ordre."""
        return [int(r["id"]) for r in self._q(
            "SELECT id FROM messages WHERE conversation_id=? AND id>? AND COALESCE(engine,'') NOT IN (?,?) ORDER BY id",
            (cid, after, *compaction.MARKERS))]

    def history(self, cid: str, limit: int, after: int = 0) -> list[dict[str, str]]:
        """Derniers messages, dans l'ordre, après le message `after` ; sans les repères de résumé (compaction.py)."""
        rows = self._q("SELECT role, content FROM messages WHERE conversation_id=? AND id>? "
                       "AND COALESCE(engine,'') NOT IN (?,?) ORDER BY id DESC LIMIT ?",
                       (cid, after, *compaction.MARKERS, limit))
        return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]

    def last_summary(self, cid: str) -> tuple[str, int]:
        """Dernier résumé de la conversation, et le rang du dernier message qu'il résume : le modèle local lit la suite
        (un message arrivé pendant la rédaction du résumé en fait partie). ("", 0) sans résumé."""
        rows = self._q("SELECT id, content FROM messages WHERE conversation_id=? AND engine=? ORDER BY id DESC LIMIT 1",
                       (cid, compaction.SUMMARY))
        if not rows:
            return "", 0
        return rows[0]["content"], int(self.get_meta(cid).get("summary_upto") or rows[0]["id"])

    def last_id(self, cid: str) -> int:
        return int(self._q("SELECT MAX(id) AS n FROM messages WHERE conversation_id=?", (cid,))[0]["n"] or 0)

    def last_assistant(self, cid: str) -> dict[str, Any] | None:
        """Dernière réponse de la conversation, avec le moteur qui l'a écrite."""
        rows = self._q("SELECT content, engine FROM messages WHERE conversation_id=? AND role='assistant' "
                       "ORDER BY id DESC LIMIT 1", (cid,))
        return dict(rows[0]) if rows else None

    def messages(self, cid: str) -> list[dict[str, Any]]:
        """Messages de la conversation ; `agent` (récit d'une IA de code) seulement quand il y en a un."""
        rows = self._q("SELECT role, content, engine, model, tokens_per_s, created_at, agent FROM messages "
                       "WHERE conversation_id=? ORDER BY id", (cid,))
        out = []
        for r in rows:
            item = dict(r)
            trace = item.pop("agent")
            if trace:
                try:
                    item["agent"] = json.loads(trace)
                except json.JSONDecodeError:
                    pass
            out.append(item)
        return out

    def list_conversations(self, limit: int = 50, query: str = "",
                           before: tuple[float, str] | None = None) -> list[dict[str, Any]]:
        """Conversations les plus récentes (updated_at puis id, décroissants) ; avec `query`, celles dont le titre
        ou un message le contient (avec un extrait du passage trouvé). `before` (updated_at, id) : page suivante,
        les conversations placées après celle-ci dans cet ordre."""
        q = query.strip()
        after, after_args = "", ()
        if before is not None:
            after = "(c.updated_at < ? OR (c.updated_at = ? AND c.id < ?))"
            after_args = (before[0], before[0], before[1])
        if not q:
            rows = self._q("SELECT c.id, c.title, c.updated_at FROM conversations c "
                           + (f"WHERE {after} " if after else "") + "ORDER BY c.updated_at DESC, c.id DESC LIMIT ?",
                           (*after_args, limit))
            return [dict(r) for r in rows]
        folded = normalize(q)
        like = "%" + folded.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        rows = self._q(
            "SELECT c.id, c.title, c.updated_at, "
            "(SELECT m.content FROM messages m WHERE m.conversation_id = c.id "
            " AND nova_fold(m.content) LIKE ? ESCAPE '\\' ORDER BY m.id DESC LIMIT 1) AS hit "
            "FROM conversations c WHERE (nova_fold(c.title) LIKE ? ESCAPE '\\' OR EXISTS (SELECT 1 FROM messages m "
            "WHERE m.conversation_id = c.id AND nova_fold(m.content) LIKE ? ESCAPE '\\')) "
            + (f"AND {after} " if after else "") + "ORDER BY c.updated_at DESC, c.id DESC LIMIT ?",
            (like, like, like, *after_args, limit),
        )
        out = []
        for r in rows:
            d = {"id": r["id"], "title": r["title"], "updated_at": r["updated_at"]}
            hit = r["hit"] or ""
            # Position dans le texte replié ; juste dans l'original tant que le repli garde la longueur (accents).
            folded_hit = normalize(hit)
            i = folded_hit.find(folded) if len(folded_hit) == len(hit) else hit.lower().find(q.lower())
            if i >= 0:
                start = max(0, i - 40)
                d["excerpt"] = ("…" if start else "") + " ".join(hit[start:i + len(q) + 60].split())
            out.append(d)
        return out

    def conversation_titles(self, ids: list[str]) -> dict[str, str]:
        """Titres de quelques conversations (tâches liées à une conversation du chat)."""
        ids = [i for i in dict.fromkeys(ids) if i][:500]
        if not ids:
            return {}
        rows = self._q(f"SELECT id, title FROM conversations WHERE id IN ({','.join('?' * len(ids))})", tuple(ids))
        return {r["id"]: r["title"] or "Conversation" for r in rows}

    def recent_metas(self, limit: int) -> list[dict[str, Any]]:
        """Réglages (meta) des dernières conversations qui en ont."""
        rows = self._q("SELECT meta FROM conversations WHERE meta IS NOT NULL ORDER BY updated_at DESC LIMIT ?", (limit,))
        return [m for r in rows if isinstance(m := json.loads(r["meta"] or "{}"), dict)]

    def set_title(self, cid: str, title: str) -> None:
        self._q("UPDATE conversations SET title=? WHERE id=?", (title, cid))

    def conversation_head(self, cid: str) -> dict[str, Any]:
        """Titre et date d'une conversation (ouverte par un lien ou la recherche, hors de la liste chargée)."""
        rows = self._q("SELECT title, updated_at FROM conversations WHERE id=?", (cid,))
        return {"title": rows[0]["title"] or "Conversation", "updated_at": rows[0]["updated_at"]} if rows else {}

    def delete_conversation(self, cid: str) -> bool:
        """Faux si la conversation n'existait pas."""
        existed = self.has_conversation(cid)
        self._q("DELETE FROM messages WHERE conversation_id=?", (cid,))
        self._q("DELETE FROM conversations WHERE id=?", (cid,))
        return existed

    def get_meta(self, cid: str) -> dict[str, Any]:
        rows = self._q("SELECT meta FROM conversations WHERE id=?", (cid,))
        return json.loads(rows[0]["meta"] or "{}") if rows else {}

    def set_meta(self, cid: str, **values: Any) -> None:
        meta = self.get_meta(cid) | values
        self._q("UPDATE conversations SET meta=? WHERE id=?", (json.dumps(meta), cid))

    def sessions_in_conversations(self) -> dict[str, str]:
        """Sessions de Claude Code, Codex, Antigravity et Gemini CLI rattachées à une conversation : {id de session: conversation}."""
        rows = self._q(
            "SELECT id, json_extract(meta, '$.claude_session') AS c, json_extract(meta, '$.gemini_session') AS g, "
            "json_extract(meta, '$.codex_session') AS x, json_extract(meta, '$.antigravity_session') AS a "
            "FROM conversations WHERE meta IS NOT NULL ORDER BY updated_at"
        )
        out: dict[str, str] = {}
        for r in rows:
            for sid in (r["c"], r["g"], r["x"], r["a"]):
                if isinstance(sid, str) and sid:
                    out[sid] = r["id"]
        return out

    def assign_ticket_repo(self, repo: str) -> None:
        """Sessions « Confier à Claude » d'avant (sans dépôt noté) : rattachées à `repo`, le dépôt actuel."""
        self._q("UPDATE conversations SET meta = json_set(meta, '$.ticket_repo', ?) "
                "WHERE json_extract(meta, '$.ticket') IS NOT NULL AND json_extract(meta, '$.ticket_repo') IS NULL",
                (repo,))

    def conversations_for_ticket(self, number: int, limit: int = 10, repo: str = "",
                                 elsewhere: bool = False) -> list[dict[str, Any]]:
        """Conversations lancées par « Confier à Claude » sur ce ticket, la plus récente d'abord. Avec `repo`
        (« propriétaire/dépôt ») : seulement celles de ce dépôt (le n° 12 d'un autre dépôt est un autre ticket) ;
        une session sans dépôt noté compte pour lui. `elsewhere` : l'inverse, celles du même numéro notées dans un
        autre dépôt que `repo`."""
        where = ("json_extract(meta, '$.ticket_repo') IS NOT NULL AND ? != '' "
                 "AND lower(json_extract(meta, '$.ticket_repo')) != lower(?)") if elsewhere else (
                 "(? = '' OR json_extract(meta, '$.ticket_repo') IS NULL "
                 "OR lower(json_extract(meta, '$.ticket_repo')) = lower(?))")
        rows = self._q(
            "SELECT id, title, created_at, updated_at, meta FROM conversations "
            f"WHERE json_extract(meta, '$.ticket') = ? AND {where} ORDER BY created_at DESC LIMIT ?",
            (number, repo, repo, limit),
        )
        out = []
        for r in rows:
            last = self._q(
                "SELECT content FROM messages WHERE conversation_id=? AND role='assistant' "
                "AND COALESCE(engine,'') NOT IN (?,?) ORDER BY id DESC LIMIT 1", (r["id"], *compaction.MARKERS),
            )
            out.append({
                "id": r["id"], "title": r["title"], "created_at": r["created_at"], "updated_at": r["updated_at"],
                "meta": json.loads(r["meta"] or "{}"), "last_reply": last[0]["content"] if last else None,
            })
        return out

    # ---------- réglages ----------
    def kv_get(self, key: str, default: Any = None) -> Any:
        rows = self._q("SELECT value FROM kv WHERE key=?", (key,))
        return json.loads(rows[0]["value"]) if rows else default

    def kv_set(self, key: str, value: Any) -> None:
        self._q("INSERT INTO kv (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value)))

    # ---------- RAG ----------
    def _scan(self) -> dict[str, tuple[float, int]]:
        found: dict[str, tuple[float, int]] = {}
        roots = [("", self.memory_dir)] + [(f"{name}/", p) for name, p in settings.mount_paths.items()]
        for prefix, root in roots:
            if not root.exists():
                continue
            root_real = root.resolve()
            for path in root.rglob("*"):
                rel = path.relative_to(root)
                if any(part.startswith(".") for part in rel.parts) or not path.is_file():
                    continue
                if prefix == "" and rel.parts and rel.parts[0] in settings.mount_paths:
                    continue
                if path.suffix.lower() not in INDEXED_SUFFIXES:
                    continue
                # État d'une page de notes (titre, étape, photos) : réécrit à chaque enregistrement, sans texte
                # utile à la recherche ; le contenu est dans note.md et transcription.md à côté.
                if path.name == "note.json" and rel.parts[:1] == ("Prises de notes",):
                    continue
                try:
                    if not path.resolve().is_relative_to(root_real):
                        continue   # lien vers un fichier hors de la mémoire : resolve_memory le refuserait
                except (OSError, RuntimeError):
                    continue
                stat = path.stat()
                if stat.st_size <= MAX_FILE_BYTES:
                    found[prefix + str(rel)] = (stat.st_mtime, stat.st_size)
        return found

    async def reindex(self) -> dict[str, Any]:
        """Indexation incrémentale (mtime). Le texte des chunks est toujours enregistré, même sans serveur
        d'embeddings (vecteur NULL) : la recherche par mots-clés le trouve, et les vecteurs manquants sont
        calculés aux passes suivantes, quand le serveur répond de nouveau."""
        async with self._index_lock:
            started = time.perf_counter()
            on_disk = await asyncio.to_thread(self._scan)
            known = {r["path"]: (r["mtime"], r["size"]) for r in self._q("SELECT path, mtime, size FROM files")}
            removed = [p for p in known if p not in on_disk]
            changed = [p for p, meta in on_disk.items() if known.get(p) != meta]
            touched = self._check_embed_model()
            for path in removed:
                self._q("DELETE FROM chunks WHERE path=?", (path,))
                self._q("DELETE FROM files WHERE path=?", (path,))
            touched |= self._fill_norm()
            indexed, errors = 0, 0
            for rel in changed:
                try:
                    text = settings.resolve_memory(rel)[0].read_text(encoding="utf-8", errors="replace")
                except Exception as exc:  # noqa: BLE001
                    errors += 1
                    log.warning("Lecture de %s impossible : %s", rel, exc)
                    continue
                pieces = chunk_text(text) or [text[:CHUNK_CHARS]]
                vectors: list[Any] = [None] * len(pieces)
                try:
                    got = await self._embed_pieces(rel, pieces)
                    if len(got) != len(pieces):
                        # Serveur qui rend moins de vecteurs que de morceaux : texte gardé sans vecteur (retenté plus
                        # tard), jamais des morceaux perdus en route.
                        raise ValueError(f"{len(got)} vecteurs pour {len(pieces)} morceaux")
                    vectors = got
                except EmbeddingsUnavailable:
                    pass   # serveur éteint : signalé une fois par _embed, le texte est gardé sans vecteur
                except Exception as exc:  # noqa: BLE001
                    # Fichier refusé par le serveur (trop gros, mal encodé) : texte gardé, vecteur retenté plus tard.
                    errors += 1
                    log.warning("Indexation de %s impossible : %s", rel, exc)
                with self._lock:
                    # Une erreur au milieu (disque plein) ne doit pas laisser la connexion dans une
                    # transaction ouverte : tous les messages suivants ne seraient plus validés.
                    self._db.execute("BEGIN")
                    try:
                        self._db.execute("DELETE FROM chunks WHERE path=?", (rel,))
                        self._db.executemany(
                            "INSERT INTO chunks (path, idx, text, embedding, norm) VALUES (?,?,?,?,?)",
                            [(rel, i, p, _blob(v), normalize(f"{rel}\n{p}"))
                             for i, (p, v) in enumerate(zip(pieces, vectors, strict=True))],
                        )
                        mtime, size = on_disk[rel]
                        self._db.execute("INSERT OR REPLACE INTO files (path, mtime, size) VALUES (?,?,?)",
                                         (rel, mtime, size))
                        self._db.execute("COMMIT")
                    except Exception:
                        self._db.execute("ROLLBACK")
                        raise
                indexed += 1
            embedded = await self._embed_pending()
            if removed or indexed or embedded or touched:
                self._bump_version()
            pending = self._q("SELECT count(*) AS n FROM chunks WHERE embedding IS NULL")[0]["n"]
            self.last_index = {"files": len(on_disk), "indexed": indexed, "removed": len(removed), "errors": errors,
                               "pending": pending, "embeddings": not self._embed_down,
                               "seconds": round(time.perf_counter() - started, 2), "at": time.time()}
            return self.last_index

    # ---------- embeddings : serveur en panne, modèle et dimension ----------
    def embeddings_paused(self) -> bool:
        """Serveur d'embeddings injoignable il y a moins d'EMBED_COOLDOWN_S : on ne le rappelle pas encore."""
        return time.monotonic() < self._embed_retry_at

    async def _embed(self, texts: list[str]) -> list[list[float]]:
        """Appel au serveur d'embeddings. Injoignable (ou sans le modèle) : pause d'EMBED_COOLDOWN_S sans
        nouvel appel, et un seul message au passage en panne puis au retour, au lieu d'un par recherche."""
        if self.embeddings_paused():
            raise EmbeddingsUnavailable("serveur d'embeddings en pause")
        try:
            out = await llm.embed(self.embed_base_url, self.embed_model, texts)
        except Exception as exc:
            if isinstance(exc, httpx.TransportError) or (
                    isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 404):
                self._embed_retry_at = time.monotonic() + EMBED_COOLDOWN_S
                if not self._embed_down:
                    self._embed_down = True
                    log.warning("Embeddings indisponibles (%s) : recherche par mots-clés en attendant", exc)
                raise EmbeddingsUnavailable(str(exc)) from exc
            raise
        self._embed_retry_at = 0.0
        if self._embed_down:
            self._embed_down = False
            log.info("Embeddings de nouveau disponibles")
        if out:
            self._check_dim(len(out[0]))
        return out

    async def _embed_pieces(self, rel: str, pieces: list[str]) -> list[Any]:
        vectors: list[Any] = []
        for i in range(0, len(pieces), 16):
            vectors.extend(await self._embed([f"{rel}\n{p}" for p in pieces[i:i + 16]]))
        return vectors

    async def _embed_pending(self) -> int:
        """Calcule les vecteurs des chunks gardés sans (serveur éteint à l'indexation, modèle changé)."""
        rows = self._q("SELECT id, path, text FROM chunks WHERE embedding IS NULL ORDER BY path, idx")
        if not rows:
            return 0
        by_path: dict[str, list[sqlite3.Row]] = {}
        for r in rows:
            by_path.setdefault(r["path"], []).append(r)
        done = 0
        for rel, items in by_path.items():
            if self.embeddings_paused():
                break
            try:
                vectors = await self._embed_pieces(rel, [r["text"] or "" for r in items])
                if len(vectors) != len(items):
                    raise ValueError(f"{len(vectors)} vecteurs pour {len(items)} morceaux")
            except EmbeddingsUnavailable:
                break
            except Exception as exc:  # noqa: BLE001
                log.debug("Vecteurs de %s toujours impossibles : %s", rel, exc)   # déjà signalé à l'indexation
                continue
            with self._lock:
                self._db.executemany("UPDATE chunks SET embedding=? WHERE id=?",
                                     [(_blob(v), r["id"]) for r, v in zip(items, vectors, strict=True)])
            done += len(items)
        return done

    def _check_embed_model(self) -> bool:
        """Modèle d'embeddings changé dans la configuration : les anciens vecteurs ne se comparent plus aux
        nouveaux (autre espace, souvent autre dimension). Ils sont effacés et recalculés ; le texte reste."""
        saved = self.kv_get(EMBED_KEY) or {}
        if saved.get("model") == self.embed_model:
            return False
        if saved.get("model"):
            log.info("Modèle d'embeddings changé (%s -> %s) : vecteurs recalculés", saved["model"], self.embed_model)
            self._q("UPDATE chunks SET embedding=NULL")
        self.kv_set(EMBED_KEY, {"model": self.embed_model, "dim": None})
        return bool(saved.get("model"))

    def _check_dim(self, dim: int) -> None:
        """Dimension des vecteurs notée au premier embedding réussi ; ceux d'une autre dimension (base d'avant
        ce réglage, modèle remplacé sous le même nom) sont effacés pour être recalculés."""
        saved = self.kv_get(EMBED_KEY) or {}
        if saved.get("model") == self.embed_model and saved.get("dim") == dim:
            return
        if saved.get("model") not in (None, self.embed_model):
            self._q("UPDATE chunks SET embedding=NULL")
        self._q("UPDATE chunks SET embedding=NULL WHERE embedding IS NOT NULL AND length(embedding) != ?", (dim * 4,))
        self.kv_set(EMBED_KEY, {"model": self.embed_model, "dim": dim})
        self._bump_version()

    # ---------- version de l'index : les autres processus (serveur MCP nova-memory) voient les nouveautés ----------
    def _index_version(self) -> Any:
        return self.kv_get(VERSION_KEY, 0)

    def _bump_version(self) -> None:
        self._q("INSERT INTO kv (key, value) VALUES (?, '1') "
                "ON CONFLICT(key) DO UPDATE SET value = CAST(value AS INTEGER) + 1", (VERSION_KEY,))
        self._matrix = None

    def _fill_norm(self) -> bool:
        """Bases d'avant la colonne `norm` (texte sans casse ni accents pour la recherche par mots-clés)."""
        rows = self._q("SELECT id, path, text FROM chunks WHERE norm IS NULL")
        if not rows:
            return False
        with self._lock:
            self._db.executemany("UPDATE chunks SET norm=? WHERE id=?",
                                 [(normalize(f"{r['path']}\n{r['text'] or ''}"), r["id"]) for r in rows])
        return True

    def _load_matrix(self) -> None:
        version = self._index_version()
        saved = self.kv_get(EMBED_KEY) or {}
        rows = [] if saved.get("model") not in (None, self.embed_model) else \
            self._q("SELECT path, text, embedding FROM chunks WHERE embedding IS NOT NULL")
        size = (saved.get("dim") or 0) * 4
        if rows and not size:   # base d'avant le réglage : dimension la plus fréquente
            lengths = [len(r["embedding"]) for r in rows]
            size = max(set(lengths), key=lengths.count)
        rows = [r for r in rows if len(r["embedding"]) == size and size]
        if not rows:
            self._matrix, self._meta = np.zeros((0, 1), dtype=np.float32), []
        else:
            mat = np.vstack([np.frombuffer(r["embedding"], dtype=np.float32) for r in rows])
            mat /= np.linalg.norm(mat, axis=1, keepdims=True) + 1e-9
            self._matrix, self._meta = mat, [(r["path"], r["text"]) for r in rows]
        self._loaded_version = version

    async def search(self, query: str, top_k: int = 5, min_score: float = 0.0) -> list[dict[str, Any]]:
        # Matrice relue quand la version a bougé : le serveur MCP nova-memory (autre processus) voit ainsi
        # les notes indexées par le backend.
        if self._matrix is None or self._index_version() != self._loaded_version:
            await asyncio.to_thread(self._load_matrix)
        # Copies locales : une réindexation qui tourne pendant l'appel d'embedding remet la matrice à
        # None, et la recherche ne doit pas tomber dessus.
        matrix, meta = self._matrix, self._meta
        if matrix is None or not len(meta) or self.embeddings_paused():
            return []
        try:
            vec = np.asarray((await self._embed([query]))[0], dtype=np.float32)
        except EmbeddingsUnavailable:
            return []
        except Exception as exc:  # noqa: BLE001
            log.warning("Recherche sémantique impossible : %s", exc)
            return []
        try:
            vec /= np.linalg.norm(vec) + 1e-9
            scores = matrix @ vec
        except Exception as exc:  # noqa: BLE001  (dimension différente : modèle changé, index pas encore refait)
            log.warning("Recherche sémantique impossible : %s", exc)
            return []
        best = np.argsort(-scores)[: top_k * 3]
        results, seen = [], set()
        for i in best:
            score = float(scores[i])
            path, text = meta[i]
            if score < min_score or (path, text[:80]) in seen:
                continue
            seen.add((path, text[:80]))
            results.append({"path": path, "score": round(score, 3), "text": text})
            if len(results) >= top_k:
                break
        return results

    def keyword_search(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        """Repli sans embeddings : mots de la requête (sans casse ni accents) dans le texte et le chemin des
        chunks. Les passages qui ont tous les mots passent d'abord, puis ceux qui en ont le plus ; un par fichier."""
        words = [w for w in re.split(r"[^\w]+", normalize(query)) if len(w) >= 3]
        if not words:
            words = [normalize(query).strip()]
        words = list(dict.fromkeys(w for w in words if w))[:8]
        if not words:
            return []
        likes = ["%" + w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%" for w in words]
        score = " + ".join(["(norm LIKE ? ESCAPE '\\')"] * len(likes))
        # Le meilleur passage de chaque fichier, puis les fichiers : un long fichier aux nombreux passages ne
        # remplit plus toute la limite et n'écarte plus les autres fichiers qui ont les mots.
        rows = self._q(f"SELECT path, text, hits FROM (SELECT path, substr(text, 1, 400) AS text, idx, "
                       f"({score}) AS hits, ROW_NUMBER() OVER (PARTITION BY path ORDER BY ({score}) DESC, idx) "
                       f"AS rang FROM chunks WHERE ({score}) > 0) WHERE rang = 1 ORDER BY hits DESC, path LIMIT ?",
                       (*likes, *likes, *likes, limit))
        out, seen = [], set()
        for r in rows:
            if r["path"] in seen:
                continue
            seen.add(r["path"])
            out.append({"path": r["path"], "text": r["text"], "matches": f"{r['hits']}/{len(words)}"})
            if len(out) >= limit:
                break
        return out

    async def reindex_forever(self, every_s: float = 300) -> None:
        while True:
            try:
                await self.reindex()
            except Exception:  # noqa: BLE001
                log.exception("Réindexation échouée")
            await asyncio.sleep(every_s)


_store: MemoryStore | None = None


def get_store() -> MemoryStore:
    global _store
    if _store is None:
        from .config import settings
        _store = MemoryStore(settings.data_path / "nova.sqlite3", settings.memory_path,
                             settings.mac.base_url, settings.mac.embed_model)
    return _store
