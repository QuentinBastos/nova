"""Sessions des IA de code (Claude Code, Gemini CLI) : liste, reprise dans Nova, limite d'utilisation, relais.

Claude Code écrit chaque session dans <profil>/projects/<dossier encodé>/<id>.jsonl : celles de Nova (son profil,
`claude.config_dir`) et celles lancées à la main sur la machine maison (~/.claude). Gemini CLI les écrit dans
~/.gemini/tmp/<projet>/chats/session-*.jsonl, le dossier du projet dans ~/.gemini/tmp/<projet>/.project_root.
Les fichiers peuvent peser des centaines de Mo : seuls leur début et leur fin sont lus.

Une session de Claude atteint sa limite d'utilisation (« You've hit your 5-hour limit · resets 7:40pm
(Europe/Paris) ») : Nova le repère (usage_limit), propose de la reprendre seule à l'heure dite, ou de passer la
main à l'autre IA avec un résumé de l'état (handoff_prompt)."""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .config import expand, settings

HEAD_BYTES = 256 * 1024
TAIL_BYTES = 512 * 1024
PROVIDERS = ("claude", "codex", "antigravity", "gemini")
NAMES = {"claude": "Claude", "codex": "Codex", "antigravity": "Antigravity", "gemini": "Gemini"}

# Messages techniques que Claude Code range parmi ceux de l'utilisateur.
_NOT_USER_TEXT = ("<command-", "<local-command", "Caveat:", "<system-reminder>", "<bash-", "<task-notification>",
                  "[Request interrupted")
_LIMIT_TEXT = re.compile(r"(hit your (?:[\w-]+ )?limit|usage limit reached|limit reached)", re.I)
_RESETS = re.compile(r"resets\s+(?:(?P<day>[A-Z][a-z]{2} \d{1,2}),?\s+)?(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>am|pm)"
                     r"(?:\s*\((?P<tz>[\w/+-]+)\))?", re.I)
_CODEX_LIMIT = re.compile(r"usage limit|hit your (?:usage )?limit|rate limit reached", re.I)
_TRY_AGAIN_IN = re.compile(r"try again in\s+(?:(\d+)\s*days?)?[\s,]*(?:(\d+)\s*hours?)?[\s,]*(?:(\d+)\s*min)?", re.I)
_GEMINI_LIMIT = re.compile(r"quota|RESOURCE_EXHAUSTED|rate limit|\b429\b|exhausted your", re.I)


# ---------------------------------------------------------------------------------------------- limites
def parse_resets(text: str, now: float | None = None) -> float | None:
    """Heure de retour d'un message de limite (« resets 7:40pm (Europe/Paris) », « resets Dec 12, 9am »)."""
    m = _RESETS.search(text or "")
    if not m:
        return None
    try:
        tz = ZoneInfo(m.group("tz")) if m.group("tz") else None
    except Exception:  # noqa: BLE001 - fuseau inconnu : celui de la machine
        tz = None
    base = datetime.fromtimestamp(now if now is not None else time.time(), tz)
    hour = int(m.group("h")) % 12 + (12 if m.group("ap").lower() == "pm" else 0)
    minute = int(m.group("m") or 0)
    if m.group("day"):
        try:
            day = datetime.strptime(f"{m.group('day')} {base.year}", "%b %d %Y").replace(tzinfo=base.tzinfo)
        except ValueError:
            return None
        at = day.replace(hour=hour, minute=minute)
        if at < base - timedelta(days=180):
            at = at.replace(year=base.year + 1)
    else:
        at = base.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if at <= base:
            at += timedelta(days=1)
    return at.timestamp()


def usage_limit(text: str, resets_at: float | None = None, said_at: float | None = None) -> dict[str, Any] | None:
    """Limite d'utilisation de Claude dans un message (texte de la CLI, ou heure donnée par l'API). `said_at` :
    quand le message a été écrit, pour que « resets 7:40pm » soit compté depuis ce moment, pas depuis maintenant
    (relu le soir même après un redémarrage, il tombait le lendemain)."""
    if not text or not _LIMIT_TEXT.search(text):
        return None
    return {"provider": "claude", "message": text.strip()[:300],
            "resets_at": resets_at or parse_resets(text, said_at)}


def _record_time(r: dict[str, Any]) -> float | None:
    """Heure d'un enregistrement de transcription (champ « timestamp » ISO de Claude Code)."""
    ts = r.get("timestamp")
    if not isinstance(ts, str):
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def codex_limit(text: str, resets_at: float | None = None) -> dict[str, Any] | None:
    """Limite d'utilisation de Codex (« You've hit your usage limit … try again in 2 days 3 hours »)."""
    if not text or not _CODEX_LIMIT.search(text):
        return None
    if resets_at is None and (m := _TRY_AGAIN_IN.search(text)) and any(m.groups()):
        d, h, mi = (int(x or 0) for x in m.groups())
        resets_at = time.time() + d * 86400 + h * 3600 + mi * 60
    return {"provider": "codex", "message": text.strip()[:300], "resets_at": resets_at or parse_resets(text)}


def antigravity_limit(text: str) -> dict[str, Any] | None:
    """Quota d'Antigravity épuisé (l'heure de retour se lit ensuite par `agy usage`)."""
    if not text or not (_GEMINI_LIMIT.search(text) or _CODEX_LIMIT.search(text)):
        return None
    return {"provider": "antigravity", "message": text.strip()[:300], "resets_at": parse_resets(text)}


def gemini_limit(text: str) -> dict[str, Any] | None:
    if not text or not _GEMINI_LIMIT.search(text):
        return None
    return {"provider": "gemini", "message": text.strip()[:300], "resets_at": None}


def find_resets_at(data: Any) -> float | None:
    """« resetsAt » d'une limite refusée, où qu'elle soit dans un événement de Claude Code."""
    stack = [data]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            if isinstance(cur.get("resetsAt"), (int, float)) and cur.get("status") in {"rejected", None}:
                return float(cur["resetsAt"])
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
    return None


# ---------------------------------------------------------------------------------------------- lecture
def _lines(data: bytes) -> list[str]:
    """Lignes d'un JSONL coupées sur « \\n » seulement : splitlines() coupe aussi sur U+2028, U+2029 et U+0085, que
    JSON.stringify n'échappe pas (texte collé d'un PDF ou de Word), et l'enregistrement entier était perdu."""
    return [ln.rstrip("\r") for ln in data.decode("utf-8", errors="replace").split("\n")]


HEAD_MAX_BYTES = 16 * 1024 * 1024


def _head_tail(path: Path) -> tuple[list[str], list[str]]:
    size = path.stat().st_size
    with path.open("rb") as f:
        if size <= HEAD_BYTES:
            lines = [ln for ln in _lines(f.read()) if ln]
            return lines, lines
        # Début lu ligne par ligne : une image collée dans le premier message (base64 dans l'enregistrement) fait
        # une ligne de plusieurs centaines de Ko ; coupée, la session disparaissait de la liste.
        head: list[bytes] = []
        read = 0
        while read < HEAD_MAX_BYTES and (read < HEAD_BYTES or len(head) < 4):
            line = f.readline()
            if not line:
                break
            read += len(line)
            if line.endswith(b"\n"):
                head.append(line)
        start = max(0, size - TAIL_BYTES)
        f.seek(start)
        tail = f.read()
    head_lines = [ln for ln in _lines(b"".join(head)) if ln]
    tail_lines = _lines(tail)
    if start > 0:
        tail_lines = tail_lines[1:]   # première ligne coupée
    return head_lines, [ln for ln in tail_lines if ln]


def _records(lines: list[str]) -> list[dict[str, Any]]:
    out = []
    for line in lines:
        if not line.startswith("{"):
            continue
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(d, dict):
            out.append(d)
    return out


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def _user_text(rec: dict[str, Any]) -> str:
    if rec.get("type") != "user" or rec.get("isMeta") or rec.get("isSidechain"):
        return ""
    text = _text_of((rec.get("message") or {}).get("content")).strip()
    return "" if text.startswith(_NOT_USER_TEXT) else text


def _assistant_text(rec: dict[str, Any]) -> str:
    if rec.get("type") != "assistant" or rec.get("isSidechain"):
        return ""
    return _text_of((rec.get("message") or {}).get("content")).strip()


def _short(text: str, n: int = 160) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


def claude_profiles() -> list[tuple[str, str, Path]]:
    """(clé, nom affiché, dossier du profil) : celui de Nova, puis celui de Claude Code lancé à la main."""
    out: list[tuple[str, str, Path]] = []
    nova = expand(settings.claude.config_dir) if settings.claude.config_dir.strip() else None
    if nova is not None:
        out.append(("nova", "Nova", nova))
    own = Path.home() / ".claude"
    if nova is None or own.resolve() != nova.resolve():
        out.append(("mac", "Claude Code de la machine", own))
    return out


_cache: dict[str, tuple[float, int, dict[str, Any] | None]] = {}


def _claude_session(path: Path, profile: str, label: str) -> dict[str, Any] | None:
    st = path.stat()
    key = str(path)
    hit = _cache.get(key)
    if hit and hit[0] == st.st_mtime and hit[1] == st.st_size:
        return hit[2]
    head, tail = _head_tail(path)
    first_recs, last_recs = _records(head), _records(tail)
    cwd = next((r["cwd"] for r in first_recs + last_recs if isinstance(r.get("cwd"), str)), None)
    first = next((t for r in first_recs if (t := _user_text(r))), "")
    title = ""
    for r in first_recs + last_recs:   # le dernier titre donné l'emporte
        if r.get("type") == "custom-title" and r.get("customTitle"):
            title = r["customTitle"]
        elif r.get("type") == "ai-title" and r.get("aiTitle") and not title:
            title = r["aiTitle"]
    last_text, last_role, limit, count = "", "", None, 0
    for r in last_recs:
        if (t := _user_text(r)):
            last_text, last_role, limit = t, "user", None
            count += 1
        elif r.get("type") == "assistant" and not r.get("isSidechain"):
            t = _assistant_text(r)
            if r.get("apiError") == "usage_limit_reached" or (r.get("isApiErrorMessage") and usage_limit(t)):
                limit = usage_limit(t, find_resets_at(r), _record_time(r)) or {"provider": "claude", "message": t,
                                                                "resets_at": find_resets_at(r)}
            elif t:
                last_text, last_role, limit = t, "assistant", None
                count += 1
    session = None
    if first and cwd:
        session = {
            "provider": "claude", "id": path.stem, "profile": profile, "profile_label": label, "project": cwd,
            "project_exists": Path(cwd).is_dir(), "title": _short(title or first, 80), "first": _short(first),
            "last": _short(last_text), "last_role": last_role, "updated_at": st.st_mtime, "limit": limit,
            "size": st.st_size,
        }
    _cache[key] = (st.st_mtime, st.st_size, session)
    return session


def list_claude(limit: int = 40) -> list[dict[str, Any]]:
    files: list[tuple[float, Path, str, str]] = []
    for key, label, root in claude_profiles():
        projects = root / "projects"
        if not projects.is_dir():
            continue
        for folder in projects.iterdir():
            if not folder.is_dir():
                continue
            for f in folder.glob("*.jsonl"):
                try:
                    files.append((f.stat().st_mtime, f, key, label))
                except OSError:
                    continue
    # Une session reprise par Nova existe deux fois (l'original et sa copie dans le profil de Nova) : une seule
    # ligne, celle de la copie que Nova poursuit, mais avec le plus récent des deux (la session a pu continuer à la
    # main dans le terminal).
    in_nova = {f.stem for _m, f, key, _l in files if key == "nova"}
    originals = {f.stem: (m, f, key, label) for m, f, key, label in files if key != "nova" and f.stem in in_nova}
    files = [(max(m, originals[f.stem][0]) if f.stem in originals else m, f, key, label)
             for m, f, key, label in files if key == "nova" or f.stem not in in_nova]
    files.sort(key=lambda x: x[0], reverse=True)
    out: list[dict[str, Any]] = []
    for _mtime, f, key, label in files:
        if len(out) >= limit:
            break
        try:
            s = _claude_session(f, key, label)
            if s and f.stem in originals:
                s = _with_original(s, f, originals[f.stem])
        except OSError:
            continue
        if s and s["project_exists"]:
            out.append(s)
    return out


def _with_original(info: dict[str, Any], copy: Path, original: tuple[float, Path, str, str]) -> dict[str, Any]:
    """Ligne de la copie de Nova reprise de l'original quand celui-ci est plus récent (dernier message, date,
    limite) ; `diverged` quand la session a continué aux deux endroits."""
    _m, path, key, label = original
    out = dict(info)
    src = _claude_session(path, key, label)
    if src and src["updated_at"] > out["updated_at"]:
        out.update({k: src[k] for k in ("last", "last_role", "updated_at", "limit", "size")})
    out["diverged"] = _copy_state(path, copy) == "diverged"
    return out


def describe(provider: str, session_id: str, profile: str | None = None) -> dict[str, Any] | None:
    """Une session (comme dans la liste), cherchée par son identifiant."""
    if provider == "claude":
        found = find_claude(session_id, profile)
        if found is None:
            return None
        path, key = found
        label = next((lbl for k, lbl, _r in claude_profiles() if k == key), key)
        return _claude_session(path, key, label)
    if provider == "codex":
        found_c = find_codex(session_id)
        return _codex_session(found_c) if found_c else None
    if provider == "antigravity":
        return next(iter(list_antigravity(1, session_id)), None)
    return next((s for s in list_gemini(200) if s["id"] == session_id), None)


def _gemini_messages(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """En-tête et messages d'une session de Gemini CLI (journal d'opérations ligne à ligne, ou ancien JSON)."""
    text = path.read_text(encoding="utf-8", errors="replace")
    try:
        whole = json.loads(text)
        if isinstance(whole, dict):
            return whole, list(whole.get("messages") or [])
    except json.JSONDecodeError:
        pass
    header: dict[str, Any] = {}
    messages: list[dict[str, Any]] = []
    for rec in _records([ln for ln in text.split("\n") if ln.strip()]):
        if "sessionId" in rec and "type" not in rec:
            header = rec
        elif isinstance(rec.get("$set"), dict):
            if isinstance(rec["$set"].get("messages"), list):
                messages = list(rec["$set"]["messages"])
            header.update({k: v for k, v in rec["$set"].items() if k != "messages"})
        elif rec.get("type") and "content" in rec:
            messages.append(rec)
    return header, messages


def _gemini_text(msg: dict[str, Any]) -> str:
    c = msg.get("content")
    if isinstance(c, list):
        c = "\n".join(p.get("text", "") for p in c if isinstance(p, dict))
    return str(c or "").strip()


def gemini_root() -> Path:
    return Path.home() / ".gemini" / "tmp"


def list_gemini(limit: int = 40) -> list[dict[str, Any]]:
    root = gemini_root()
    if not root.is_dir():
        return []
    def mtime(p: Path) -> float:
        try:
            return p.stat().st_mtime
        except OSError:   # effacée par le ménage de Gemini pendant la lecture
            return 0.0

    files = sorted(root.glob("*/chats/session-*.json*"), key=mtime, reverse=True)
    out: list[dict[str, Any]] = []
    for f in files:
        if len(out) >= limit:
            break
        try:
            st = f.stat()
            header, messages = _gemini_messages(f)
            project = (f.parent.parent / ".project_root").read_text(encoding="utf-8").strip()
        except OSError:
            continue
        users = [t for m in messages if m.get("type") == "user" and (t := _gemini_text(m))
                 and not t.startswith("<session_context>")]
        if not users or not header.get("sessionId") or not Path(project).is_dir():
            continue
        last = next((m for m in reversed(messages) if m.get("type") in {"user", "gemini", "error"}
                     and _gemini_text(m) and not _gemini_text(m).startswith("<session_context>")), None)
        last_text = _gemini_text(last) if last else ""
        lim = gemini_limit(last_text) if last and last.get("type") == "error" else None
        out.append({
            "provider": "gemini", "id": header["sessionId"], "profile": "gemini", "profile_label": "Gemini CLI",
            "project": project, "project_exists": Path(project).is_dir(), "title": _short(users[0], 80),
            "first": _short(users[0]), "last": _short(last_text),
            "last_role": "user" if last and last.get("type") == "user" else "assistant",
            "updated_at": st.st_mtime, "limit": lim, "size": st.st_size,
        })
    return out


def codex_root() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "sessions"


# Messages que Codex range parmi ceux de l'utilisateur sans qu'il les ait écrits.
_CODEX_NOT_USER = ("<environment_context>", "<user_instructions>", "# AGENTS.md", "<turn_aborted>")


def _codex_text(payload: dict[str, Any]) -> str:
    return "\n".join(c.get("text", "") for c in payload.get("content") or [] if isinstance(c, dict)).strip()


def _codex_session(path: Path) -> dict[str, Any] | None:
    st = path.stat()
    key = str(path)
    hit = _cache.get(key)
    if hit and hit[0] == st.st_mtime and hit[1] == st.st_size:
        return hit[2]
    head, tail = _head_tail(path)
    meta: dict[str, Any] = {}
    first = ""
    for r in _records(head):
        p = r.get("payload") if isinstance(r.get("payload"), dict) else {}
        if r.get("type") == "session_meta":
            meta = p
        elif not first and r.get("type") == "response_item" and p.get("type") == "message" and p.get("role") == "user":
            t = _codex_text(p)
            if t and not t.startswith(_CODEX_NOT_USER):
                first = t
    last_text, last_role, limit = "", "", None
    for r in _records(tail):
        p = r.get("payload") if isinstance(r.get("payload"), dict) else {}
        if r.get("type") == "response_item" and p.get("type") == "message" and p.get("role") in {"user", "assistant"}:
            t = _codex_text(p)
            if t and not t.startswith(_CODEX_NOT_USER):
                last_text, last_role, limit = t, p["role"], None
        elif r.get("type") == "event_msg" and p.get("type") == "error" and (lim := codex_limit(str(p.get("message")))):
            limit = lim
        elif r.get("type") == "event_msg" and p.get("type") == "token_count":
            rl = p.get("rate_limits") or {}
            full = [w for w in (rl.get("primary"), rl.get("secondary"))
                    if isinstance(w, dict) and (w.get("used_percent") or 0) >= 100]
            if full:
                limit = {"provider": "codex", "message": "Limite d'utilisation de Codex atteinte",
                         "resets_at": max(float(w.get("resets_at") or 0) for w in full) or None}
    cwd = meta.get("cwd")
    session = None
    if first and isinstance(cwd, str) and meta.get("id"):
        session = {
            "provider": "codex", "id": meta["id"], "profile": "codex", "profile_label": "Codex",
            "project": cwd, "project_exists": Path(cwd).is_dir(), "title": _short(first, 80), "first": _short(first),
            "last": _short(last_text), "last_role": last_role, "updated_at": st.st_mtime, "limit": limit,
            "size": st.st_size,
        }
    _cache[key] = (st.st_mtime, st.st_size, session)
    return session


def list_codex(limit: int = 40) -> list[dict[str, Any]]:
    root = codex_root()
    if not root.is_dir():
        return []
    files = sorted(root.glob("**/rollout-*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    out: list[dict[str, Any]] = []
    for f in files:
        if len(out) >= limit:
            break
        try:
            s = _codex_session(f)
        except OSError:
            continue
        if s and s["project_exists"]:
            out.append(s)
    return out


def find_codex(session_id: str) -> Path | None:
    if not re.fullmatch(r"[0-9a-fA-F-]{8,64}", session_id or ""):
        return None
    return next(codex_root().glob(f"**/rollout-*-{session_id}.jsonl"), None)


_PATCH_FILE = re.compile(r"\*\*\* (?:Update|Add|Delete) File: (.+)")


def _codex_digest(path: Path) -> tuple[list[str], list[tuple[str, str]]]:
    _head, tail = _head_tail(path)
    files: list[str] = []
    talk: list[tuple[str, str]] = []
    for r in _records(tail):
        p = r.get("payload") if isinstance(r.get("payload"), dict) else {}
        if r.get("type") != "response_item":
            continue
        if p.get("type") == "message" and p.get("role") in {"user", "assistant"}:
            t = _codex_text(p)
            if t and not t.startswith(_CODEX_NOT_USER):
                talk.append(("Utilisateur" if p["role"] == "user" else "Codex", t))
        elif p.get("type") in {"custom_tool_call", "function_call"}:
            body = str(p.get("input") or p.get("arguments") or "")
            for f in _PATCH_FILE.findall(body):
                f = f.strip().strip('"\\')
                if f not in files:
                    files.append(f)
    return files[-40:], talk[-8:]


def antigravity_root() -> Path:
    return Path.home() / ".gemini" / "antigravity-cli"


def list_antigravity(limit: int = 40, session_id: str | None = None) -> list[dict[str, Any]]:
    """Conversations d'Antigravity (son index conversation_summaries.db, lu sans le modifier). Seules les
    conversations principales : pas celles de ses sous-agents."""
    import sqlite3
    from urllib.parse import unquote, urlparse
    from urllib.request import url2pathname

    db = antigravity_root() / "conversation_summaries.db"
    if not db.is_file():
        return []
    where, params = ("AND conversation_id = ?", (session_id,)) if session_id else ("", ())
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True)
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "SELECT conversation_id, title, preview, last_modified_time, workspace_uris, status "
            "FROM conversation_summaries WHERE parent_conversation_id = '' AND nesting_depth = 0 "
            f"{where} ORDER BY last_modified_time DESC LIMIT ?", (*params, limit * 2)).fetchall()
        con.close()
    except sqlite3.Error:
        return []
    out: list[dict[str, Any]] = []
    for r in rows:
        try:
            uris = json.loads(r["workspace_uris"] or "[]")
        except json.JSONDecodeError:
            uris = []
        # « file:///C:/Users/… » sous Windows : url2pathname rend « C:\\Users\\… ».
        folders = [url2pathname(unquote(urlparse(u).path)) for u in uris if isinstance(u, str) and u.startswith("file:")]
        project = folders[0] if folders else str(Path.home())
        first = (r["preview"] or "").strip()
        if not first or not Path(project).is_dir():
            continue
        try:
            updated = datetime.fromisoformat(str(r["last_modified_time"]).replace(" ", "T")).timestamp()
        except ValueError:
            updated = 0.0
        out.append({
            "provider": "antigravity", "id": r["conversation_id"], "profile": "antigravity",
            "profile_label": "Antigravity", "project": project, "project_exists": True,
            "title": _short(r["title"] or first, 80), "first": _short(first), "last": "", "last_role": "",
            "updated_at": updated, "limit": None, "size": 0,
        })
        if len(out) >= limit:
            break
    return out


def list_sessions(provider: str, limit: int = 40) -> list[dict[str, Any]]:
    if provider == "antigravity":
        return list_antigravity(limit)
    if provider == "gemini":
        return list_gemini(limit)
    if provider == "codex":
        return list_codex(limit)
    return list_claude(limit)


def find_claude(session_id: str, profile: str | None = None) -> tuple[Path, str] | None:
    """Fichier d'une session de Claude Code (et son profil), cherché dans les profils connus."""
    if not re.fullmatch(r"[0-9a-fA-F-]{8,64}", session_id or ""):
        return None
    for key, _label, root in claude_profiles():
        if profile and key != profile:
            continue
        for f in (root / "projects").glob(f"*/{session_id}.jsonl"):
            return f, key
    return None


def find_gemini(session_id: str) -> tuple[Path, str] | None:
    """Fichier d'une session de Gemini CLI et son dossier de projet."""
    if not re.fullmatch(r"[0-9a-fA-F-]{8,64}", session_id or ""):
        return None
    root = gemini_root()
    for f in root.glob(f"*/chats/session-*-{session_id[:8]}.json*"):
        header, _ = _gemini_messages(f)
        if header.get("sessionId") == session_id:
            return f, (f.parent.parent / ".project_root").read_text(encoding="utf-8").strip()
    return None


def gemini_last_tokens(session_id: str) -> dict[str, Any] | None:
    """Jetons du dernier échange d'une session de Gemini CLI (champ `tokens` de sa dernière réponse : input, cache
    compris, output…) ; None si le fichier ou le champ manque."""
    found = find_gemini(session_id)
    if not found:
        return None
    _header, messages = _gemini_messages(found[0])
    last = next((m for m in reversed(messages) if m.get("type") == "gemini" and isinstance(m.get("tokens"), dict)),
                None)
    return last["tokens"] if last else None


def _stamp(path: Path) -> list[int]:
    st = path.stat()
    return [st.st_mtime_ns, st.st_size]


def _copy_mark(target: Path) -> Path:
    """Témoin posé à côté de la copie (point devant, autre extension : Claude Code ne lit que les *.jsonl)."""
    return target.with_name(f".{target.stem}.nova-copy.json")


def _copy_from(source: Path, target: Path) -> None:
    """Copie l'original dans le profil de Nova (d'un seul tenant) et note l'état des deux fichiers juste après."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.tmp")
    shutil.copy2(source, tmp)
    os.chmod(tmp, 0o600)
    os.replace(tmp, target)
    _copy_mark(target).write_text(json.dumps({"source": str(source), "source_stamp": _stamp(source),
                                              "copy_stamp": _stamp(target)}), encoding="utf-8")


def _copy_state(source: Path, target: Path) -> str:
    """Où en sont l'original et la copie de Nova depuis la dernière copie : "same" (rien de neuf), "source" (seul
    l'original a avancé, à recopier), "nova" (seule la copie a avancé) ou "diverged" (les deux)."""
    try:
        mark = json.loads(_copy_mark(target).read_text(encoding="utf-8"))
        src_moved = _stamp(source) != mark["source_stamp"]
        nova_moved = _stamp(target) != mark["copy_stamp"]
    except (OSError, ValueError, KeyError, TypeError):
        # Copie faite avant le témoin : on compare les contenus (Claude Code écrit à la suite du fichier).
        if _stamp(source) == _stamp(target):   # copy2 garde la date : rien n'a bougé depuis
            return "same"
        a, b = source.read_bytes(), target.read_bytes()
        if a == b:
            return "same"
        if a.startswith(b):
            return "source"
        state = "nova" if b.startswith(a) else "diverged"
        # Conclusion gardée dans un témoin (sinon les deux fichiers, souvent lourds, étaient relus en entier à
        # chaque liste) : la copie a avancé, et pour « diverged » l'original aussi ([0, 0] ne vaut aucun fichier).
        try:
            _copy_mark(target).write_text(json.dumps({
                "source": str(source), "source_stamp": [0, 0] if state == "diverged" else _stamp(source),
                "copy_stamp": [0, 0]}), encoding="utf-8")
        except OSError:
            pass
        return state
    if src_moved and nova_moved:
        return "diverged"
    return "source" if src_moved else "nova" if nova_moved else "same"


def _claude_original(session_id: str) -> tuple[Path, Path] | None:
    """(original, copie dans le profil de Nova) d'une session de la machine reprise par Nova ; None sinon."""
    if not re.fullmatch(r"[0-9a-fA-F-]{8,64}", session_id or ""):
        return None
    profiles = claude_profiles()
    nova = next((root for k, _l, root in profiles if k == "nova"), None)
    if nova is None:
        return None
    for key, _label, root in profiles:
        if key == "nova":
            continue
        for f in (root / "projects").glob(f"*/{session_id}.jsonl"):
            return f, nova / "projects" / f.parent.name / f.name
    return None


def sync_claude_copy(session_id: str) -> str:
    """Remet à jour la copie de Nova d'une session de la machine, poursuivie à la main dans le terminal depuis.
    Recopie seulement si Nova n'a rien écrit dans sa copie depuis la dernière copie ; si la session a continué aux
    deux endroits, la copie de Nova est gardée telle quelle. Renvoie "none" (rien à suivre), "copied", "updated",
    "same", "nova" ou "diverged"."""
    found = _claude_original(session_id)
    if found is None:
        return "none"
    source, target = found
    try:
        if not target.exists():
            _copy_from(source, target)
            return "copied"
        state = _copy_state(source, target)
        if state == "source" or (state == "same" and not _copy_mark(target).exists()):
            _copy_from(source, target)   # (copie ancienne identique : le témoin est posé)
            return "updated" if state == "source" else state
        return state
    except OSError:
        return "none"


def copy_diverged(session_id: str) -> bool:
    """La session a continué aux deux endroits (terminal et Nova) depuis la dernière copie."""
    found = _claude_original(session_id)
    try:
        return found is not None and found[1].exists() and _copy_state(*found) == "diverged"
    except OSError:
        return False


DIVERGED_NOTICE = ("La session a continué aux deux endroits (dans le terminal et dans Nova) : Nova poursuit sa "
                   "propre copie, la suite tapée dans le terminal n'y est pas.")


def adopt_claude(session_id: str, profile: str) -> tuple[str, str] | None:
    """Session de Claude Code prête à reprendre par Nova : (id, dossier du projet). Une session du profil de la
    machine est copiée dans celui de Nova (même dossier encodé, même id) : `claude --resume` la retrouve, et la
    copie consomme le compte de Nova, pas celui d'origine. L'original n'est pas touché ; s'il a avancé depuis la
    copie (suite tapée dans le terminal) sans que Nova écrive dans la sienne, la copie est refaite."""
    found = find_claude(session_id, profile)
    if found is None:
        return None
    path, key = found
    session = _claude_session(path, key, "")
    if session is None:
        return None
    if not any(k == "nova" for k, _l, _r in claude_profiles()):
        return (session_id, session["project"]) if key == "nova" else None
    sync_claude_copy(session_id)
    # Copie ratée (disque plein, droits, original disparu en route) : pas de « session reprise » qui échouerait
    # ensuite au --resume, l'appelant le dit tout de suite.
    if key != "nova" and (found_copy := _claude_original(session_id)) and not found_copy[1].exists():
        return None
    return session_id, session["project"]


# ---------------------------------------------------------------------------------------------- relais
def _claude_digest(path: Path) -> tuple[list[str], list[tuple[str, str]]]:
    """Fichiers modifiés et derniers échanges (rôle, texte) d'une session de Claude Code."""
    _head, tail = _head_tail(path)
    files: list[str] = []
    talk: list[tuple[str, str]] = []
    for r in _records(tail):
        if r.get("isSidechain"):
            continue
        if r.get("type") == "assistant":
            for b in (r.get("message") or {}).get("content") or []:
                if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") in {"Edit", "Write", "MultiEdit",
                                                                                               "NotebookEdit"}:
                    fp = (b.get("input") or {}).get("file_path") or (b.get("input") or {}).get("notebook_path")
                    if isinstance(fp, str) and fp not in files:
                        files.append(fp)
            if (t := _assistant_text(r)) and not r.get("isApiErrorMessage"):
                talk.append(("Claude", t))
        elif (t := _user_text(r)):
            talk.append(("Utilisateur", t))
    return files[-40:], talk[-8:]


def _gemini_digest(path: Path) -> tuple[list[str], list[tuple[str, str]]]:
    _header, messages = _gemini_messages(path)
    talk = [("Utilisateur" if m.get("type") == "user" else "Gemini", t) for m in messages
            if m.get("type") in {"user", "gemini"} and (t := _gemini_text(m)) and not t.startswith("<session_context>")]
    return [], talk[-8:]


# Messages écrits par Nova au nom de l'utilisateur (relance après une limite, passage de relais) : jamais pris pour
# la demande de départ, sinon un relais après une relance perdait la vraie demande.
_GENERATED = ("La limite d'utilisation est levée", "Tu reprends un travail")


def generated(text: str) -> bool:
    return (text or "").lstrip().startswith(_GENERATED)


def handoff_prompt(provider: str, session_id: str, profile: str | None = None,
                   history: list[dict[str, Any]] | None = None, limited: bool = True) -> tuple[str, str] | None:
    """Consigne pour que l'autre IA reprenne le travail d'une session arrêtée : (texte, dossier du projet)."""
    if provider == "claude":
        found = find_claude(session_id, profile)
        if found is None:
            return None
        path, key = found
        session = _claude_session(path, key, "")
        if session is None:
            return None
        project, first = session["project"], session["first"]
        files, talk = _claude_digest(path)
        who = "Claude Code"
    elif provider == "codex":
        found_c = find_codex(session_id)
        session_c = _codex_session(found_c) if found_c else None
        if found_c is None or session_c is None:
            return None
        path, project, first = found_c, session_c["project"], session_c["first"]
        files, talk = _codex_digest(path)
        who = "Codex"
    elif provider == "antigravity":
        info = next(iter(list_antigravity(1, session_id)), None)
        if info is None:
            return None
        project, first, files, talk, who = info["project"], info["first"], [], [], "Antigravity"
    else:
        found_g = find_gemini(session_id)
        if found_g is None:
            return None
        path, project = found_g
        files, talk = _gemini_digest(path)
        first = talk[0][1] if talk else ""
        who = "Gemini CLI"
    if history:   # tours de la conversation de Nova, quand la session y est rattachée
        first = next((m["content"] for m in history
                      if m.get("role") == "user" and m.get("content") and not generated(m["content"])), first)
    lines = [
        f"Tu reprends un travail commencé avec {who}"
        + (", arrêté avant la fin (limite d'utilisation atteinte)." if limited else "."),
        f"Dossier du projet : {project}",
        "",
        "Demande de départ :",
        _clip(first, 2000),
    ]
    if files:
        lines += ["", "Fichiers déjà modifiés :", *[f"- {f}" for f in files]]
    if talk:
        lines += ["", "Derniers échanges :"]
        lines += [f"[{who_}] {_clip(t, 1200)}" for who_, t in talk]
    lines += ["", "Regarde l'état actuel du projet (git status, git diff), puis termine ce qui reste à faire. "
                  "Dis d'abord en deux phrases où tu en es."]
    return "\n".join(lines), project


def _clip(text: str, n: int) -> str:
    text = text.strip()
    return text if len(text) <= n else text[: n - 1] + "…"
