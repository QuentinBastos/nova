"""Copie de travail d'une conversation (commande /worktree) : un « git worktree » du projet, sur sa propre branche.

Plusieurs IA de code peuvent ainsi travailler en même temps sur le même projet sans se gêner : le dossier d'origine ne
change qu'au moment de fusionner, et seulement si la fusion passe sans conflit. Jeter une copie garde son travail dans
le dépôt (refs/nova/jete/…), d'où il peut être repris. Le dossier d'une copie fusionnée ou jetée n'est pas effacé non
plus : il est mis de côté (« rangees ») KEPT_DAYS jours, car git n'y garde pas tout (fichiers ignorés).

Les copies sont rangées à côté des données de Nova (~/.nova-worktrees), pas dedans : ce dossier-là est protégé, chaque
lecture y demanderait un accord. Les fichiers ignorés par git n'y sont pas ; ceux
que liste `.worktreeinclude` à la racine du projet (même format que .gitignore, comme pour Claude Code) sont recopiés.
"""

from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import threading
import time
import unicodedata
from pathlib import Path, PurePosixPath
from typing import Any

TRASH = "refs/nova/jete/"
PREFIX = "nova/"
TIMEOUT_S = 120.0
HOOKS_TIMEOUT_S = 280.0               # commit et fusion : les vérifications du projet (hooks) y tournent
KEPT_DAYS = 14                        # dossiers des copies fusionnées ou jetées
ASIDE = "rangees"
# Dossiers ignorés qui se refabriquent : pas la peine de les signaler quand une copie est rangée.
REBUILT = {"node_modules", ".venv", "venv", "__pycache__", "dist", "build", "target", ".next", ".turbo", ".cache",
           ".pytest_cache", ".ruff_cache", ".mypy_cache", "coverage"}
MAX_INCLUDED = 2000                   # fichiers recopiés au plus d'après .worktreeinclude
MAX_INCLUDED_BYTES = 200_000_000
_locks: dict[str, threading.RLock] = {}
_locks_guard = threading.Lock()


class WorktreeError(RuntimeError):
    """Refus à montrer tel quel. `files` : fichiers en cause (conflit)."""

    def __init__(self, message: str, files: list[str] | None = None):
        super().__init__(message)
        self.files = files or []


def root(data: Path) -> Path:
    return data.with_name(data.name + "-worktrees")


def _git(cwd: Path | str, *args: str, check: bool = True, timeout: float = TIMEOUT_S) -> str:
    extra: dict[str, Any] = {}
    if os.name == "nt":
        extra["creationflags"] = subprocess.CREATE_NO_WINDOW
    full = {k: v for k, v in os.environ.items() if k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}}
    full |= {"GIT_TERMINAL_PROMPT": "0", "GIT_EDITOR": "true", "LC_ALL": "C"}
    try:
        done = subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=cwd, env=full,
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, **extra)
    except FileNotFoundError as exc:
        raise WorktreeError("git est introuvable, ou le dossier n'existe plus") from exc
    except subprocess.TimeoutExpired as exc:
        raise WorktreeError("git ne répond pas (une signature ou un mot de passe demandé ?)") from exc
    out = done.stdout.decode("utf-8", errors="replace")
    if check and done.returncode != 0:
        reason = (done.stderr.decode("utf-8", errors="replace").strip() or out.strip()).splitlines()
        raise WorktreeError(f"git a refusé : {' '.join(reason[-3:])[:400]}")
    return out


def _ok(cwd: Path | str, *args: str) -> bool:
    try:
        _git(cwd, *args)
        return True
    except WorktreeError:
        return False


def _lock(repo: str) -> threading.RLock:
    with _locks_guard:
        return _locks.setdefault(repo, threading.RLock())


def repo_of(path: Path | str) -> Path | None:
    """Racine du dépôt qui contient ce dossier ; pour une copie de travail, celle de la copie."""
    try:
        out = _git(path, "rev-parse", "--show-toplevel").strip()
    except (WorktreeError, OSError):
        return None
    return Path(out).resolve() if out else None


def _slug(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:32].strip("-") or "projet"


def _branch(repo: Path) -> str:
    return _git(repo, "symbolic-ref", "--quiet", "--short", "HEAD", check=False).strip()


def _dirty(path: Path | str) -> int:
    return sum(1 for x in _git(path, "status", "--porcelain", "-z", "--untracked-files=all").split("\0") if x)


def create(project: Path, where: Path, key: str) -> dict[str, Any]:
    """Copie du projet à son dernier commit, sur une branche neuve. `key` : identifiant de la conversation."""
    repo = repo_of(project)
    if repo is None:
        raise WorktreeError("Ce dossier n'est pas un projet git")
    with _lock(str(repo)):
        if not _ok(repo, "rev-parse", "--verify", "--quiet", "HEAD"):
            raise WorktreeError("Ce projet n'a pas encore de commit")
        source = _branch(repo)
        if not source:
            raise WorktreeError("Ce projet n'est sur aucune branche (tête détachée)")
        base = _git(repo, "rev-parse", "HEAD").strip()
        name = f"{_slug(repo.name)}-{_slug(key)[:12]}"
        path, branch = where / name, PREFIX + name
        # Demandé à git : la casse ou les accents du chemin tapé peuvent différer de ceux du disque.
        sub = _git(project, "rev-parse", "--show-prefix").strip().rstrip("/")
        if path.exists() or _ok(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"):
            raise WorktreeError("Une copie de travail existe déjà pour cette conversation")
        where.mkdir(mode=0o700, parents=True, exist_ok=True)
        purge(where)
        try:
            _git(repo, "worktree", "add", "-b", branch, str(path), base)
            copied, left_out = _include(repo, path), _dirty(repo)
        except (WorktreeError, OSError) as exc:
            _remove(repo, path, branch)
            raise WorktreeError(f"Copie impossible : {exc}") from exc
        return {"repo": str(repo), "path": str(path), "branch": branch, "from": source, "base": base,
                "sub": sub, "created_at": time.time(), "state": "open", "copied": copied,
                # Travail pas encore commité dans le projet : la copie part du dernier commit, sans lui.
                "left_out": left_out}


def _include(repo: Path, path: Path) -> int:
    """Fichiers ignorés par git que le projet demande de recopier (.worktreeinclude)."""
    wanted = repo / ".worktreeinclude"
    if not wanted.is_file():
        return 0
    listed = set(_git(repo, "ls-files", "--others", "--ignored", "-z", f"--exclude-from={wanted}").split("\0"))
    ignored = set(_git(repo, "ls-files", "--others", "--ignored", "-z", "--exclude-standard").split("\0"))
    size = 0
    done: list[str] = []
    for rel in sorted(x for x in listed & ignored if x):
        src, dst = repo / rel, path / rel
        # Un lien n'est pas suivi : il mènerait hors du projet.
        if src.is_symlink() or not src.is_file() or dst.exists():
            continue
        size += src.stat().st_size
        if len(done) >= MAX_INCLUDED or size > MAX_INCLUDED_BYTES:
            break
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        done.append(rel)
    # Le .gitignore du projet n'est peut-être pas commité : la copie ne l'a pas, et ces fichiers (souvent des secrets)
    # y seraient commités. Ceux-là n'y restent pas.
    seen = set(_git(path, "ls-files", "--others", "--exclude-standard", "-z").split("\0"))
    for rel in seen.intersection(done):
        (path / rel).unlink()
        done.remove(rel)
    return len(done)


def workdir(wt: dict[str, Any]) -> Path:
    """Dossier où l'IA travaille : celui du projet, dans la copie."""
    path = Path(wt["path"])
    inside = path / wt["sub"] if wt.get("sub") else path
    return inside if inside.is_dir() else path


def translate(wt: dict[str, Any], path: str) -> str:
    """Un chemin du projet d'origine devient le même dans la copie ; un autre reste tel quel."""
    try:
        full = Path(path).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):   # « ~30 euros » n'est pas un chemin
        return path
    rel = _under(Path(wt["repo"]), full)
    return path if rel is None else str(Path(wt["path"]) / rel)


def _under(repo: Path, path: Path) -> Path | None:
    """Chemin relatif au projet, reconnu par son dossier et non par son texte : lien symbolique, autre casse."""
    parts = path.parts
    for n in range(2, len(parts) + 1):
        try:
            if os.path.samefile(Path(*parts[:n]), repo):
                rel = Path(*parts[n:])
                return None if ".." in rel.parts else rel
        except (OSError, ValueError):
            return None
    return None


# Chemin absolu ou « ~/… » dans un texte ; « \\ » échappe un caractère, comme dans un terminal.
_IN_TEXT = re.compile(r"(?<![\w:/.~\\-])~?(?:/(?:[\w.@+-]|\\[^\w\n])+)+")


# Sous Windows : lecteur, barres dans les deux sens, et « \\ » n'échappe rien.
_IN_TEXT_WIN = re.compile(r"(?<!\w)(?:[A-Za-z]:|~)(?:[\\/]+[\w.@+~-]+)+")


def is_path(text: str) -> bool:
    """Commence comme un chemin complet, ou du dossier personnel."""
    return text.startswith(("/", "~")) or re.match(r"[A-Za-z]:[\\/]", text) is not None


def localize(wt: dict[str, Any], text: str, windows: bool = os.name == "nt") -> str:
    """Consigne pour l'IA : les chemins du projet d'origine y deviennent ceux de la copie."""
    def shell(path: str) -> str:
        return re.sub(r"([^\w/.~-])", r"\\\1", path)

    repo, home = wt["repo"], str(Path.home())
    for written in [repo, "~" + repo[len(home):]] if repo.startswith(home + os.sep) else [repo]:
        if windows:   # même dossier quelles que soient la casse et les barres
            forms = {r"[\\/]+".join(map(re.escape, re.split(r"[\\/]+", written))): wt["path"]}
        else:   # tel quel, ou échappé comme dans un terminal (« Mon\\ projet »)
            forms = {re.escape(written): wt["path"], re.escape(shell(written)): shell(wt["path"])}
        for old, new in forms.items():
            # Ni un dossier voisin (« site.fr » à côté de « site »), ni la fin d'un autre chemin.
            text = re.sub(rf"(?<![\w.~-]){old}(?![\w-]|\.\w)", lambda _m, n=new: n, text,
                          flags=re.IGNORECASE if windows else 0)

    def other(m: re.Match[str]) -> str:
        """Même projet écrit autrement (lien, casse) : l'IA irait sinon travailler dans l'original."""
        written = m.group(0)
        end = written[len(written.rstrip(".")):]
        plain = written.removesuffix(end) if end else written
        escaped = not windows and "\\" in plain
        if escaped:
            plain = re.sub(r"\\(.)", r"\1", plain)
        rel = _under(Path(repo), Path(os.path.expanduser(plain)))
        if rel is None:
            return written
        moved = str(Path(wt["path"]) / rel)
        return (shell(moved) if escaped else moved) + end

    return (_IN_TEXT_WIN if windows else _IN_TEXT).sub(other, text)


def note(wt: dict[str, Any]) -> str:
    """Ce que l'IA doit savoir de son dossier."""
    return (f"Tu travailles dans une copie git à part du projet, sur la branche {wt['branch']} : {workdir(wt)}. "
            f"L'original ({wt['repo']}) ne doit pas changer : n'y écris rien, et ne change pas de branche. Ne "
            f"fusionne pas ta branche dans {wt['from']} et ne pousse pas : l'utilisateur le fera depuis Nova.")


def is_open(wt: Any) -> bool:
    return isinstance(wt, dict) and wt.get("state") == "open" and Path(str(wt.get("path") or "")).is_dir()


def status(wt: dict[str, Any]) -> dict[str, Any]:
    """Où en est la copie : commits faits, fichiers pas encore commités, avancée du projet entre-temps."""
    path, repo = Path(wt["path"]), Path(wt["repo"])
    if not path.is_dir() or not repo.is_dir() or not _linked(path):
        return {"missing": True}
    tip = _git(path, "rev-parse", "HEAD").strip()
    source = f"refs/heads/{wt['from']}"
    here = _ok(repo, "rev-parse", "--verify", "--quiet", source)
    return {
        "missing": False,
        # Sur sa branche aussi, si l'IA en a changé : ce travail-là compte.
        "commits": int(_git(path, "rev-list", "--count", f"^{wt['base']}", tip, *_own(repo, wt)).strip() or 0),
        "uncommitted": _dirty(path),
        "behind": int(_git(path, "rev-list", "--count", f"{tip}..{source}").strip() or 0) if here else 0,
    }


def _linked(path: Path) -> bool:
    """Faux quand le projet a été recloné (ou son .git refait) : git n'y connaît plus cette copie. Lu dans le fichier,
    sans lancer git : un échec passager ne doit pas passer pour une copie détachée."""
    try:
        return (path / (path / ".git").read_text(encoding="utf-8").strip().removeprefix("gitdir: ")).is_dir()
    except OSError:
        return False


def _own(repo: Path, wt: dict[str, Any]) -> list[str]:
    """Branche de la copie, si elle existe encore."""
    ref = f"refs/heads/{wt['branch']}"
    return [ref] if _ok(repo, "rev-parse", "--verify", "--quiet", ref) else []


def _stage(path: Path, base: str) -> None:
    """Prépare tout le contenu de la copie. Un dépôt git glissé dedans est refusé : git n'en garderait que le nom."""
    _git(path, "add", "-A")
    fields = _git(path, "diff", "--cached", "--raw", "--no-renames", "-z", base).split("\0")
    modules = _git(path, "config", "--file", ".gitmodules", "--get-regexp", r"\.path$", check=False)
    known = {line.split(" ", 1)[1] for line in modules.splitlines() if " " in line}
    for info, name in zip(fields[::2], fields[1::2], strict=False):
        modes = info.lstrip(":").split(" ")
        if len(modes) > 1 and modes[1] == "160000" and modes[0] != "160000" and name not in known:
            _git(path, "reset", "-q")
            raise WorktreeError(f"La copie contient un autre dépôt git ({name}/) : son contenu serait perdu. Déplace-le, "
                                "ou retire son dossier .git")
    # Sous-module du projet : son dépôt vit avec la copie et part avec elle.
    for entry in _git(path, "ls-files", "-s", "-z").split("\0"):
        if not entry.startswith("160000 "):
            continue
        name = entry.split("\t", 1)[1]
        lib = path / name
        if not (lib / ".git").exists():
            continue
        old = _git(path, "rev-parse", "--verify", "--quiet", f"{base}:{name}", check=False).strip()
        known_old = [old] if old and _ok(lib, "cat-file", "-e", f"{old}^{{commit}}") else []
        if _dirty(lib) or _git(lib, "rev-list", "-n1", "HEAD", "--branches", "--glob=refs/stash", "--not", "--remotes",
                               *known_old).strip():
            _git(path, "reset", "-q")
            raise WorktreeError(f"Le sous-module {name}/ contient un travail qui n'existe que dans la copie : commite-le "
                                "et pousse-le d'abord")


def _snapshot(path: Path, base: str, message: str) -> str:
    """Commit de tout ce que contient la copie, sans toucher à sa branche ni lancer les scripts du dépôt (hooks)."""
    tip = _git(path, "rev-parse", "HEAD").strip()
    _stage(path, base)
    if not _dirty(path):
        return tip
    tree = _git(path, "write-tree").strip()
    return _git(path, "commit-tree", tree, "-p", tip, "-m", message).strip()


def merge(wt: dict[str, Any], title: str) -> dict[str, Any]:
    """Fusionne la copie dans la branche d'où elle vient, puis la retire. Tout ou rien : la fusion est essayée à part
    d'abord, et un refus laisse le projet et la copie comme ils étaient."""
    repo, path = Path(wt["repo"]), Path(wt["path"])
    with _lock(str(repo)):
        if not path.is_dir():
            raise WorktreeError("La copie de travail n'existe plus")
        if _branch(path) != wt["branch"]:
            raise WorktreeError(f"La copie n'est plus sur sa branche {wt['branch']} : remets-la dessus d'abord")
        if _branch(repo) != wt["from"]:
            raise WorktreeError(f"Le projet n'est plus sur {wt['from']} : remets-le sur cette branche pour fusionner")
        if (repo / _git(repo, "rev-parse", "--git-path", "MERGE_HEAD").strip()).exists():
            raise WorktreeError("Une fusion est déjà en cours dans le projet : termine-la d'abord")
        left = sorted({x.split("\t", 1)[1] for x in _git(path, "ls-files", "-u", "-z").split("\0") if "\t" in x})
        if left:
            # Fusion laissée en plan par l'IA : la commiter mettrait les marques de conflit dans le projet.
            raise WorktreeError(f"La copie a encore des conflits à régler : {', '.join(left[:5])}. Rien n'a été fusionné",
                                left)
        _stage(path, wt["base"])
        added = set(_git(path, "diff", "--cached", "--name-only", "--no-renames", "--diff-filter=A", "-z",
                         wt["base"]).split("\0"))
        hidden = {x.rstrip("/") for x in
                  _git(repo, "ls-files", "--others", "--ignored", "--exclude-standard", "-z").split("\0")}
        # Un lien « data » remplacerait tout le dossier data/ du projet ; un dossier local/, son fichier « local ».
        above = {str(p) for x in hidden for p in PurePosixPath(x).parents}
        private = {x for x in added if x in hidden or x in above
                   or not hidden.isdisjoint(str(p) for p in PurePosixPath(x).parents)}
        if private - {""}:
            # git remplacerait sans rien dire un fichier que le projet ignore (.env).
            _git(path, "reset", "-q")
            names = ", ".join(sorted(private - {""})[:5])
            raise WorktreeError(f"La fusion remplacerait des fichiers que ton projet garde hors de git : {names}. "
                                "Retire-les de la copie d'abord")
        if _dirty(path):
            # Un vrai commit, avec les vérifications du projet (hooks) : ce qu'elles refusent n'entre pas.
            _git(path, "commit", "-m", title.strip()[:200] or "Travail fait avec Nova", timeout=HOOKS_TIMEOUT_S)
        tip = _git(path, "rev-parse", "HEAD").strip()
        head = _git(repo, "rev-parse", "HEAD").strip()
        if tip == head or _ok(repo, "merge-base", "--is-ancestor", tip, head):
            merged = False   # rien de nouveau
        else:
            files = conflicts(repo, head, tip)
            if files:
                raise WorktreeError(f"Conflit avec {wt['from']} : {', '.join(files[:5])}"
                                    f"{'…' if len(files) > 5 else ''}. Rien n'a été fusionné", files)
            try:
                # Sans mise de côté automatique : git rendrait la main sur un projet en conflit, comme si tout allait.
                _git(repo, "merge", "--no-autostash", "--no-edit", "-m", f"Fusion de {wt['branch']}", tip,
                     timeout=HOOKS_TIMEOUT_S)
            except WorktreeError:
                if _git(repo, "rev-parse", "HEAD").strip() == head:
                    _git(repo, "merge", "--abort", check=False)
                raise
            merged = True
        extra = _ignored(repo, path)
        aside = _remove(repo, path, wt["branch"])
        return {"merged": merged, "head": _git(repo, "rev-parse", "HEAD").strip(),
                # Écrits dans la copie mais ignorés par git : pas fusionnés, à reprendre à la main si besoin.
                "ignored": extra[:20], "aside": str(aside) if extra and aside else ""}


def _ignored(repo: Path, path: Path) -> list[str]:
    """Fichiers et dossiers de la copie que git ignore et que le projet n'a pas à l'identique, sauf ceux qui se
    refabriquent (node_modules)."""
    out = _git(path, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z").split("\0")
    names = [x for x in out if x and PurePosixPath(x).name not in REBUILT]

    def same(rel: str) -> bool:
        try:
            return (repo / rel).read_bytes() == (path / rel).read_bytes()
        except OSError:
            return False

    def differs(rel: str) -> bool:
        if not rel.endswith("/"):
            return not same(rel)
        return any(not same(str(f.relative_to(path))) for f in (path / rel).rglob("*")
                   if f.is_file() and REBUILT.isdisjoint(f.relative_to(path).parts))

    return [x for x in names if differs(x)]


def only_here(wt: dict[str, Any]) -> list[str]:
    """Ce que la copie contient et que git ne garderait pas."""
    return _ignored(Path(wt["repo"]), Path(wt["path"]))


def conflicts(repo: Path, ours: str, theirs: str) -> list[str]:
    """Fichiers en conflit si on fusionnait, sans rien écrire dans le projet."""
    out = _git(repo, "merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", ours, theirs, check=False)
    return [x for x in out.split("\0")[1:] if x]


def discard(wt: dict[str, Any], key: str, keep: bool = True) -> str:
    """Retire la copie. Son travail reste dans le dépôt (refs/nova/jete/<key>), restaurable par `restore`. `keep` faux :
    copie sans aucune modification, il n'y a rien à garder."""
    repo, path = Path(wt["repo"]), Path(wt["path"])
    ref = TRASH + _slug(key)
    if not repo.is_dir() or (path.is_dir() and not _linked(path)):
        return ""   # projet déplacé, effacé ou recloné : rien n'est touché, le dossier de la copie reste où il est
    with _lock(str(repo)):
        own = _own(repo, wt)
        if path.is_dir():
            kept = _snapshot(path, wt["base"], f"Copie de travail jetée ({wt['branch']})")
            if own and not _ok(repo, "merge-base", "--is-ancestor", own[0], kept):
                # L'IA avait changé de branche : le travail resté sur la première est gardé avec le reste.
                kept = _git(repo, "commit-tree", f"{kept}^{{tree}}", "-p", kept, "-p", own[0], "-m",
                            f"Copie de travail jetée ({wt['branch']}, deux branches)").strip()
        elif own:
            # Rangement coupé en route : la référence a déjà tout, y compris ce qui n'était pas commité.
            saved = _ok(repo, "merge-base", "--is-ancestor", own[0], ref)
            kept = _git(repo, "rev-parse", ref if saved else own[0]).strip()
        else:   # déjà retirée à la main
            _forget(repo, path)
            return ""
        if keep or kept != wt["base"]:
            _git(repo, "update-ref", ref, kept)
        _remove(repo, path, wt["branch"])
    return ref


def restore(wt: dict[str, Any], key: str) -> None:
    """Remet une copie jetée, avec son travail."""
    repo, path = Path(wt["repo"]), Path(wt["path"])
    ref = TRASH + _slug(key)
    with _lock(str(repo)):
        if path.exists():
            raise WorktreeError("Le dossier de la copie est déjà occupé")
        if not _ok(repo, "rev-parse", "--verify", "--quiet", ref):
            raise WorktreeError("Le travail jeté n'est plus dans le dépôt")
        if _own(repo, wt):
            raise WorktreeError(f"Une branche {wt['branch']} existe déjà dans le projet")
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            _git(repo, "worktree", "add", "-b", wt["branch"], str(path), ref)
            kept = sorted((path.parent / ASIDE).glob(f"{glob.escape(path.name)}.*"), key=_aside_time)
            if kept:
                _fill(kept[-1], path)
            else:
                _include(repo, path)
        except (WorktreeError, OSError) as exc:
            # Tout ou rien : le travail reste sous sa référence et dans le dossier mis de côté au départ. Cette copie
            # ratée n'a que des doublons : la garder ferait repartir l'essai suivant d'un dossier incomplet.
            failed = _remove(repo, path, wt["branch"])
            if failed:
                shutil.rmtree(failed, ignore_errors=True)
            raise WorktreeError(f"Reprise impossible : {exc}") from exc
        _git(repo, "update-ref", "-d", ref)


def _copyable(path: str) -> bool:
    """Ni prise ni tube laissés par un serveur de développement."""
    return os.path.islink(path) or os.path.isfile(path) or os.path.isdir(path)


def _fill(src: Path, dst: Path) -> None:
    """Recopie ce qui manque : tout ce que git connaît est déjà là, il reste les fichiers qu'il ignore."""
    for entry in os.scandir(src):
        target = dst / entry.name
        if entry.name == ".git" or not _copyable(entry.path):
            continue
        if entry.is_symlink() or not entry.is_dir():
            if not target.exists() and not target.is_symlink():
                shutil.copy2(entry.path, target, follow_symlinks=False)
        elif target.is_dir():
            _fill(Path(entry.path), target)
        elif not target.exists():
            shutil.copytree(entry.path, target, symlinks=True,
                            ignore=lambda d, names: {n for n in names if not _copyable(os.path.join(d, n))})


def _forget(repo: Path, path: Path) -> None:
    """Retire l'entrée de cette copie dans le dépôt, et d'elle seule : « worktree prune » oublierait aussi ceux de
    l'utilisateur dont le disque est débranché."""
    _git(repo, "worktree", "remove", "--force", "--force", str(path), check=False)


def _remove(repo: Path, path: Path, branch: str) -> Path | None:
    """Range le dossier et retire la branche. Appelé seulement quand le travail est fusionné ou gardé ailleurs. Le
    dossier quitte sa place d'un seul geste : une coupure ne laisse jamais une copie à moitié vide, dont les fichiers
    manquants passeraient pour des suppressions à fusionner. Rend où il est mis de côté."""
    aside = None
    if path.is_dir():
        aside = path.parent / ASIDE / f"{path.name}.{int(time.time() * 1000)}"
        try:
            aside.parent.mkdir(mode=0o700, exist_ok=True)
            os.replace(path, aside)
        except OSError as exc:
            raise WorktreeError(f"Le dossier de la copie est utilisé ailleurs ({exc.strerror}) : réessaie") from exc
    _forget(repo, path)
    _git(repo, "branch", "-D", branch, check=False)
    return aside


def _aside_time(path: Path) -> float:
    try:
        return float(path.name.rpartition(".")[2]) / 1000
    except ValueError:
        return time.time()


def purge(where: Path) -> None:
    """Efface les dossiers mis de côté depuis plus de KEPT_DAYS jours."""
    try:
        old = [p for p in (where / ASIDE).iterdir() if time.time() - _aside_time(p) > KEPT_DAYS * 86400]
    except OSError:
        return
    for p in old:
        shutil.rmtree(p, ignore_errors=True)
