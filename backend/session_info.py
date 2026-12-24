"""Panneau « Session » d'une conversation du Studio : où travaille l'IA de code, où sont rangées les choses, et ce
qui a changé dans son dossier (git), en lecture seule.

Le Studio en déduit lui-même ce qui vient du récit de l'IA (tâches, tâches de fond, fichiers créés, contexte) ;
ce module ne donne que ce que la machine maison est seule à savoir : chemins, branche, modifications git.

git tourne dans le dossier du projet de la conversation, et seulement lui, sans rien écrire (pas de verrou
optionnel ni d'index rafraîchi) et sans ce qui pourrait lancer un programme du dépôt (fsmonitor, diff externe,
textconv).
"""

from __future__ import annotations

import asyncio
import os
import platform
import subprocess
import time
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from . import ai_sessions, worktrees
from .config import expand, settings

# Clés de la conversation qui portent la session et le dossier de chaque IA (main.py s'en sert aussi).
SESSION_KEY = {"claude": "claude_session", "codex": "codex_session", "antigravity": "antigravity_session",
               "gemini": "gemini_session"}
DIR_KEY = {"claude": "claude_project", "codex": "codex_dir", "antigravity": "antigravity_dir", "gemini": "gemini_dir"}
ENGINES = {"claude": "Claude Code", "codex": "Codex", "antigravity": "Antigravity", "gemini": "Gemini CLI"}
# Consignes lues par les IA de code à la racine du projet.
INSTRUCTION_FILES = ("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", "GEMINI.md")

CACHE_S = 5.0
GIT_TIMEOUT_S = 4.0
MAX_FILES = 200          # fichiers modifiés montrés au plus
MAX_DIFF_BYTES = 64_000  # diff d'un fichier, au-delà : tronqué
MAX_DIFF_LINES = 1500
MAX_COUNT_BYTES = 1_000_000   # fichier non suivi plus gros : lignes non comptées

_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"   # arbre vide de git : dépôt sans commit
# Rien qui écrive dans le dépôt ni n'y lance un programme.
_GIT_SAFE = ["-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false", "-c", "diff.external=",
             "-c", "core.quotePath=false", "-c", "color.ui=false"]


# ====================================================================== chemins
def short(path: Path | str) -> str:
    """Chemin montré : le dossier personnel devient ~."""
    p = str(path)
    home = str(Path.home())
    if home and (p == home or p.startswith(home + os.sep)):
        return "~" + p[len(home):]
    return p


def _entry(label: str, path: Path, kind: str) -> dict[str, Any]:
    return {"label": label, "path": str(path), "short": short(path), "kind": kind}


def conversation_ai(meta: dict[str, Any]) -> str | None:
    """IA de code de la conversation : celle de la limite atteinte, sinon celle qui y a une session ou un dossier."""
    lim = meta.get("limit") or {}
    if lim.get("provider") in SESSION_KEY:
        return str(lim["provider"])
    for keys in (SESSION_KEY, DIR_KEY):
        found = next((p for p, k in keys.items() if meta.get(k)), None)
        if found:
            return found
    return None


def project_of(meta: dict[str, Any]) -> Path | None:
    """Dossier de travail de l'IA de code de la conversation, s'il existe encore ; sa copie, si elle en a une."""
    if worktrees.is_open(meta.get("worktree")):
        return worktrees.workdir(meta["worktree"]).resolve()
    provider = conversation_ai(meta)
    raw = meta.get(DIR_KEY[provider]) if provider else None
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        path = expand(raw).resolve()
    except (OSError, RuntimeError):
        return None
    return path if path.is_dir() else None


def safe_relative(project: Path, rel: str) -> Path:
    """Fichier `rel` du projet ; ValueError pour un chemin absolu, avec « .. », ou qui sort du projet (lien)."""
    if not rel or len(rel) > 1000 or "\x00" in rel or "\\" in rel:
        raise ValueError("Chemin refusé")
    if PurePosixPath(rel).is_absolute() or PureWindowsPath(rel).is_absolute() or PureWindowsPath(rel).drive:
        raise ValueError("Chemin refusé")
    parts = PurePosixPath(rel).parts
    if not parts or any(p in {"..", "."} for p in parts):
        raise ValueError("Chemin refusé")
    root = project.resolve()
    target = (root / rel).resolve()
    if not target.is_relative_to(root):
        raise ValueError("Chemin hors du projet refusé")
    return target


# ====================================================================== git
def _git(project: Path, *args: str, limit: int = 2_000_000) -> tuple[int, str]:
    """git en lecture seule dans le dossier du projet. (127, "") sans git, (124, "") au-delà du délai."""
    extra: dict[str, Any] = {}
    if os.name == "nt":
        extra["creationflags"] = subprocess.CREATE_NO_WINDOW
    # Chemins pris à la lettre : un nom de fichier comme « :(glob)* » n'est pas lu comme un motif.
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C",
           "GIT_LITERAL_PATHSPECS": "1"}
    env.pop("GIT_DIR", None)
    env.pop("GIT_WORK_TREE", None)
    try:
        proc = subprocess.run(["git", *_GIT_SAFE, *args], cwd=project, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=GIT_TIMEOUT_S, **extra)
    except (FileNotFoundError, PermissionError, NotADirectoryError):
        return 127, ""
    except subprocess.TimeoutExpired:
        return 124, ""
    return proc.returncode, proc.stdout[:limit].decode("utf-8", errors="replace")


def _base(project: Path) -> str:
    code, _ = _git(project, "rev-parse", "--verify", "--quiet", "HEAD")
    return "HEAD" if code == 0 else _EMPTY_TREE


def branch(project: Path) -> str | None:
    code, out = _git(project, "rev-parse", "--abbrev-ref", "HEAD")
    if code != 0:
        code, out = _git(project, "symbolic-ref", "--short", "HEAD")   # dépôt sans commit
        if code != 0:
            return None
    name = out.strip()
    if name == "HEAD":   # tête détachée
        code, sha = _git(project, "rev-parse", "--short", "HEAD")
        return f"détachée ({sha.strip()})" if code == 0 and sha.strip() else None
    return name or None


def _is_repo(project: Path) -> bool:
    code, out = _git(project, "rev-parse", "--is-inside-work-tree")
    return code == 0 and out.strip() == "true"


def _count_lines(path: Path) -> tuple[int | None, bool]:
    """(lignes, binaire) d'un fichier non suivi ; lignes None s'il est trop gros pour être compté."""
    try:
        if path.stat().st_size > MAX_COUNT_BYTES:
            return None, False
        data = path.read_bytes()
    except OSError:
        return None, False
    if b"\x00" in data[:8000]:
        return None, True
    return data.count(b"\n") + (0 if not data or data.endswith(b"\n") else 1), False


def base_of(meta: dict[str, Any]) -> str | None:
    """Copie de travail : ses modifications se comptent depuis son départ, commits compris."""
    wt = meta.get("worktree")
    return str(wt["base"]) if worktrees.is_open(wt) else None


def changes(project: Path, since: str | None = None) -> dict[str, Any] | None:
    """Fichiers modifiés depuis le dernier commit, ou depuis le commit `since` (suivis et nouveaux) : chemin relatif au
    projet, +/−. None hors d'un dépôt git."""
    if not _is_repo(project):
        return None
    base = since or _base(project)
    files: dict[str, dict[str, Any]] = {}
    code, out = _git(project, "diff", "--relative", "--numstat", "-z", "--no-renames", "--no-ext-diff",
                     "--no-textconv", base, "--")
    if code == 0:
        for rec in out.split("\x00"):
            fields = rec.split("\t", 2)
            if len(fields) != 3 or not fields[2]:
                continue
            added, removed, path = fields
            binary = added == "-"
            files[path] = {"path": path, "status": "modified", "added": None if binary else int(added),
                           "removed": None if binary else int(removed), "binary": binary}
        code, out = _git(project, "diff", "--relative", "--name-status", "-z", "--no-renames", base, "--")
        if code == 0:
            parts = out.split("\x00")
            for status, path in zip(parts[::2], parts[1::2], strict=False):
                if path in files:
                    files[path]["status"] = {"A": "added", "D": "deleted"}.get(status[:1], "modified")
    code, out = _git(project, "ls-files", "--others", "--exclude-standard", "-z")
    if code == 0:
        budget = MAX_COUNT_BYTES * 8   # lecture totale des fichiers nouveaux pour compter leurs lignes
        for path in sorted(p for p in out.split("\x00") if p and p not in files)[: MAX_FILES * 2]:
            lines, binary = (None, False)
            if budget > 0:
                try:
                    budget -= (project / path).stat().st_size
                except OSError:
                    pass
                lines, binary = _count_lines(project / path)
            files[path] = {"path": path, "status": "untracked", "added": lines, "removed": None if binary else 0,
                           "binary": binary}
    ordered = sorted(files.values(), key=lambda f: f["path"])
    return {
        "files": ordered[:MAX_FILES],
        "total": len(ordered),
        "added": sum(f["added"] or 0 for f in ordered),
        "removed": sum(f["removed"] or 0 for f in ordered),
    }


def _cap(text: str) -> tuple[str, bool]:
    lines = text.splitlines(keepends=True)
    truncated = False
    if len(lines) > MAX_DIFF_LINES:
        lines, truncated = lines[:MAX_DIFF_LINES], True
    out = "".join(lines)
    if len(out.encode("utf-8")) > MAX_DIFF_BYTES:
        out, truncated = out.encode("utf-8")[:MAX_DIFF_BYTES].decode("utf-8", errors="ignore"), True
    return out, truncated


def file_diff(project: Path, rel: str, since: str | None = None) -> dict[str, Any]:
    """Diff d'un fichier modifié du projet (lecture seule, taille bornée). ValueError pour un chemin refusé ou
    un fichier qui n'a pas changé."""
    target = safe_relative(project, rel)
    summary = changes(project, since)
    entry = next((f for f in (summary or {}).get("files", []) if f["path"] == rel), None)
    if entry is None:
        raise ValueError("Ce fichier n'a pas de modification")
    out: dict[str, Any] = {"path": rel, "status": entry["status"], "binary": entry["binary"], "diff": "",
                           "truncated": False}
    if entry["binary"]:
        return out
    if entry["status"] == "untracked":
        try:
            if target.stat().st_size > MAX_COUNT_BYTES * 4:
                return {**out, "truncated": True}
            text = target.read_bytes()[: MAX_DIFF_BYTES * 2].decode("utf-8", errors="replace")
        except OSError:
            return out
        body = "".join(f"+{line}" for line in text.splitlines(keepends=True))
        diff = f"--- /dev/null\n+++ b/{rel}\n" + body
    else:
        code, diff = _git(project, "diff", "--relative", "--no-color", "--no-ext-diff", "--no-textconv",
                          "--no-renames", since or _base(project), "--", rel, limit=MAX_DIFF_BYTES * 2)
        if code != 0:
            diff = ""
    out["diff"], out["truncated"] = _cap(diff)
    return out


# ====================================================================== informations de la session
def _session_file(provider: str, meta: dict[str, Any]) -> Path | None:
    sid = meta.get(SESSION_KEY[provider])
    if not isinstance(sid, str) or not sid:
        return None
    try:
        if provider == "claude":
            found = ai_sessions.find_claude(sid)
            return found[0] if found else None
        if provider == "gemini":
            found_g = ai_sessions.find_gemini(sid)
            return found_g[0] if found_g else None
        if provider == "codex":
            return ai_sessions.find_codex(sid)
    except OSError:
        return None
    return None


def _model_of(provider: str) -> str:
    cfg = getattr(settings, provider, None)
    return str(getattr(cfg, "model", "") or "")


def _claude_permission(nova_mode: str) -> str:
    # Même règle que mcp_servers/claude_delegate.py : en Demander, même les éditions passent par le Studio.
    return "default" if nova_mode == "ask" else settings.claude.permission_mode


def _agent_permission(provider: str | None, nova_mode: str) -> str | None:
    """Mode de validation propre à l'IA de code, quand Nova le choisit (Claude Code, Gemini CLI)."""
    if provider == "claude":
        return _claude_permission(nova_mode)
    if provider == "gemini":
        # Même règle que backend/agent.py (_run_gemini) : Sans limite passe en yolo, sinon le mode configuré.
        from mcp_servers.gemini_delegate import approval_for

        return approval_for(nova_mode)
    return None


def gemini_global_memory() -> Path:
    """Consignes de Gemini CLI pour tous les projets (lues avec le GEMINI.md du projet)."""
    return Path.home() / ".gemini" / "GEMINI.md"


def build(meta: dict[str, Any], db_path: Path, nova_mode: str) -> dict[str, Any]:
    provider = conversation_ai(meta)
    project = project_of(meta)
    env: dict[str, Any] = {
        "machine": settings.mac.label,
        "host": platform.node() or None,
        "provider": provider,
        "engine": ENGINES.get(provider or ""),
        "model": _model_of(provider) if provider else "",
        "nova_permission": nova_mode,
        "agent_permission": _agent_permission(provider, nova_mode),
        "project": short(project) if project else None,
        "project_path": str(project) if project else None,
        "branch": branch(project) if project else None,
    }
    stores = [_entry("Mémoire de Nova", settings.memory_path, "folder")]
    if project:
        for name in INSTRUCTION_FILES:
            if (project / name).is_file():
                stores.append(_entry(f"Consignes du projet ({name})", project / name, "file"))
    if provider == "gemini" and gemini_global_memory().is_file():
        stores.append(_entry("Consignes de Gemini CLI (GEMINI.md)", gemini_global_memory(), "file"))
    if provider and (session := _session_file(provider, meta)):
        stores.append(_entry(f"Session de {ENGINES[provider]}", session, "file"))
    stores.append(_entry("Conversations de Nova", db_path, "file"))
    return {"environment": env, "memory": stores, "changes": changes(project, base_of(meta)) if project else None,
            "worktree": _worktree(meta)}


def _worktree(meta: dict[str, Any]) -> dict[str, Any] | None:
    """Copie de travail de la conversation, pour le panneau : où elle en est, et ce qu'on peut en faire."""
    wt = meta.get("worktree")
    if not isinstance(wt, dict):
        return None
    out = {k: wt.get(k) for k in ("branch", "from", "state", "left_out")} | {"project": Path(wt["repo"]).name}
    if wt.get("state") != "open":
        return out
    try:
        return {**out, **worktrees.status(wt)}
    except worktrees.WorktreeError:
        return {**out, "missing": True}


async def session_info(cid: str, meta: dict[str, Any], db_path: Path, nova_mode: str,
                       fresh: bool = False) -> dict[str, Any]:
    """Informations du panneau Session, gardées quelques secondes (le panneau se rafraîchit souvent)."""
    now = time.monotonic()
    hit = _cache.get(cid)
    if hit and not fresh and now - hit[0] < CACHE_S:
        return hit[1]
    info = await asyncio.to_thread(build, meta, db_path, nova_mode)
    info = {"id": cid, **info}
    if len(_cache) > 64:
        _cache.clear()
    _cache[cid] = (now, info)
    return info


def clear_cache() -> None:
    _cache.clear()

