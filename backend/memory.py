"""Mémoire : historique SQLite persistant + RAG local (bge-m3 via Ollama) sur ~/NovaMemory."""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import numpy as np

from . import llm
from .config import settings

log = logging.getLogger("nova.memory")

INDEXED_SUFFIXES = {".md", ".markdown", ".txt", ".org", ".rst", ".json", ".yaml", ".yml", ".csv",
                    ".py", ".js", ".ts", ".tsx", ".html", ".css", ".sh", ".swift", ".php", ".sql"}
MAX_FILE_BYTES = 2_000_000
CHUNK_CHARS = 1200
CHUNK_OVERLAP = 200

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
        while len(para) > CHUNK_CHARS:  # paragraphe géant : coupe dure
            chunks.append((current + "\n\n" + para[:CHUNK_CHARS]).strip())
            current = ""
            para = para[CHUNK_CHARS - CHUNK_OVERLAP:]
        if len(current) + len(para) + 2 > CHUNK_CHARS and current:
            chunks.append(current)
            current = current[-CHUNK_OVERLAP:] + "\n\n" + para
        else:
            current = (current + "\n\n" + para).strip()
    if current:
        chunks.append(current)
    return chunks


class MemoryStore:
    def __init__(self, db_path: Path, memory_dir: Path, embed_base_url: str, embed_model: str):
        self.memory_dir = memory_dir
        self.db_path = db_path   # montré dans le panneau Session du Studio
        self.embed_base_url = embed_base_url.rstrip("/")
        self.embed_model = embed_model
        self._db = sqlite3.connect(db_path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.executescript(SCHEMA)
        # Récit d'une IA de code gardé avec sa réponse (backend/agent_events.py), ajouté aux bases existantes.
        if "agent" not in {r["name"] for r in self._db.execute("PRAGMA table_info(messages)")}:
            self._db.execute("ALTER TABLE messages ADD COLUMN agent TEXT")
        self._lock = threading.Lock()
        self._index_lock = asyncio.Lock()
        self._matrix: np.ndarray | None = None
        self._meta: list[tuple[str, str]] = []
        self.last_index: dict[str, Any] = {}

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
        title = first_text.strip().replace("\n", " ")[:60] or "Conversation"
        return self.create_conversation(title, cid if create_with_id else None)

    def add_message(self, cid: str, role: str, content: str, engine: str | None = None,
                    model: str | None = None, tokens_per_s: float | None = None,
                    agent: list[dict[str, Any]] | None = None) -> None:
        now = time.time()
        trace = json.dumps(agent, ensure_ascii=False) if agent else None
        self._q("INSERT INTO messages (conversation_id, role, content, engine, model, tokens_per_s, created_at, agent) "
                "VALUES (?,?,?,?,?,?,?,?)", (cid, role, content, engine, model, tokens_per_s, now, trace))
        self._q("UPDATE conversations SET updated_at=? WHERE id=?", (now, cid))

    def history(self, cid: str, limit: int) -> list[dict[str, str]]:
        rows = self._q("SELECT role, content FROM messages WHERE conversation_id=? ORDER BY id DESC LIMIT ?", (cid, limit))
        return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]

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

    def list_conversations(self, limit: int = 50, query: str = "") -> list[dict[str, Any]]:
        """Conversations les plus récentes ; avec `query`, celles dont le titre ou un message le contient
        (avec un extrait du passage trouvé)."""
        q = query.strip()
        if not q:
            rows = self._q("SELECT id, title, updated_at FROM conversations ORDER BY updated_at DESC LIMIT ?", (limit,))
            return [dict(r) for r in rows]
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        rows = self._q(
            "SELECT c.id, c.title, c.updated_at, "
            "(SELECT m.content FROM messages m WHERE m.conversation_id = c.id AND m.content LIKE ? ESCAPE '\\' "
            " ORDER BY m.id DESC LIMIT 1) AS hit "
            "FROM conversations c WHERE c.title LIKE ? ESCAPE '\\' OR EXISTS (SELECT 1 FROM messages m "
            "WHERE m.conversation_id = c.id AND m.content LIKE ? ESCAPE '\\') ORDER BY c.updated_at DESC LIMIT ?",
            (like, like, like, limit),
        )
        out = []
        for r in rows:
            d = {"id": r["id"], "title": r["title"], "updated_at": r["updated_at"]}
            hit = r["hit"] or ""
            i = hit.lower().find(q.lower())
            if i >= 0:
                start = max(0, i - 40)
                d["excerpt"] = ("…" if start else "") + " ".join(hit[start:i + len(q) + 60].split())
            out.append(d)
        return out

    def delete_conversation(self, cid: str) -> None:
        self._q("DELETE FROM messages WHERE conversation_id=?", (cid,))
        self._q("DELETE FROM conversations WHERE id=?", (cid,))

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

    def conversations_for_ticket(self, number: int, limit: int = 10) -> list[dict[str, Any]]:
        """Conversations lancées par « Confier à Claude » sur ce ticket, la plus récente d'abord."""
        rows = self._q(
            "SELECT id, title, created_at, updated_at, meta FROM conversations "
            "WHERE json_extract(meta, '$.ticket') = ? ORDER BY created_at DESC LIMIT ?",
            (number, limit),
        )
        out = []
        for r in rows:
            last = self._q(
                "SELECT content FROM messages WHERE conversation_id=? AND role='assistant' ORDER BY id DESC LIMIT 1",
                (r["id"],),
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
        """Indexation incrémentale (mtime). Sans Ollama joignable : on garde l'index existant."""
        async with self._index_lock:
            started = time.perf_counter()
            on_disk = await asyncio.to_thread(self._scan)
            known = {r["path"]: (r["mtime"], r["size"]) for r in self._q("SELECT path, mtime, size FROM files")}
            removed = [p for p in known if p not in on_disk]
            changed = [p for p, meta in on_disk.items() if known.get(p) != meta]
            for path in removed:
                self._q("DELETE FROM chunks WHERE path=?", (path,))
                self._q("DELETE FROM files WHERE path=?", (path,))
            indexed, errors, unreachable = 0, 0, 0
            for rel in changed:
                try:
                    text = settings.resolve_memory(rel)[0].read_text(encoding="utf-8", errors="replace")
                    pieces = chunk_text(text) or [text[:CHUNK_CHARS]]
                    vectors: list[list[float]] = []
                    for i in range(0, len(pieces), 16):
                        vectors.extend(await llm.embed(self.embed_base_url, self.embed_model,
                                                       [f"{rel}\n{p}" for p in pieces[i:i + 16]]))
                except Exception as exc:  # noqa: BLE001
                    errors += 1
                    log.warning("Indexation de %s impossible : %s", rel, exc)
                    # Seul un serveur d'embeddings injoignable (ou sans son modèle) arrête la passe : un fichier
                    # illisible ou refusé ne doit pas bloquer pour toujours ceux qui le suivent.
                    if isinstance(exc, httpx.TransportError) or (
                            isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 404):
                        unreachable += 1
                        if unreachable >= 3:
                            break
                    continue
                with self._lock:
                    # Une erreur au milieu (disque plein) ne doit pas laisser la connexion dans une
                    # transaction ouverte : tous les messages suivants ne seraient plus validés.
                    self._db.execute("BEGIN")
                    try:
                        self._db.execute("DELETE FROM chunks WHERE path=?", (rel,))
                        self._db.executemany(
                            "INSERT INTO chunks (path, idx, text, embedding) VALUES (?,?,?,?)",
                            [(rel, i, p, np.asarray(v, dtype=np.float32).tobytes())
                             for i, (p, v) in enumerate(zip(pieces, vectors))],
                        )
                        mtime, size = on_disk[rel]
                        self._db.execute("INSERT OR REPLACE INTO files (path, mtime, size) VALUES (?,?,?)",
                                         (rel, mtime, size))
                        self._db.execute("COMMIT")
                    except Exception:
                        self._db.execute("ROLLBACK")
                        raise
                indexed += 1
            if removed or indexed:
                self._matrix = None
            self.last_index = {"files": len(on_disk), "indexed": indexed, "removed": len(removed), "errors": errors,
                               "seconds": round(time.perf_counter() - started, 2), "at": time.time()}
            return self.last_index

    def _load_matrix(self) -> None:
        rows = self._q("SELECT path, text, embedding FROM chunks")
        if not rows:
            self._matrix, self._meta = np.zeros((0, 1), dtype=np.float32), []
            return
        mat = np.vstack([np.frombuffer(r["embedding"], dtype=np.float32) for r in rows])
        mat /= np.linalg.norm(mat, axis=1, keepdims=True) + 1e-9
        self._matrix, self._meta = mat, [(r["path"], r["text"]) for r in rows]

    async def search(self, query: str, top_k: int = 5, min_score: float = 0.0) -> list[dict[str, Any]]:
        if self._matrix is None:
            await asyncio.to_thread(self._load_matrix)
        # Copies locales : une réindexation qui tourne pendant l'appel d'embedding remet la matrice à
        # None, et la recherche ne doit pas tomber dessus.
        matrix, meta = self._matrix, self._meta
        if matrix is None or not len(meta):
            return []
        try:
            vec = np.asarray((await llm.embed(self.embed_base_url, self.embed_model, [query]))[0], dtype=np.float32)
        except Exception as exc:  # noqa: BLE001
            log.warning("Recherche sémantique indisponible : %s", exc)
            return []
        vec /= np.linalg.norm(vec) + 1e-9
        scores = matrix @ vec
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
        """Repli sans embeddings : noms de fichiers et texte des chunks."""
        like = f"%{query}%"
        rows = self._q("SELECT DISTINCT path, substr(text, 1, 400) AS text FROM chunks WHERE text LIKE ? OR path LIKE ? LIMIT ?",
                       (like, like, limit))
        return [dict(r) for r in rows]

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
