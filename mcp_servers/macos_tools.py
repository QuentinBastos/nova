"""Serveur MCP « jarvis-macos » : mémoire, presse-papier, web, shell sandboxé, alimentation du PC fixe.

Utilisé en processus par le backend, ou en serveur MCP autonome :
    uv run python -m mcp_servers.macos_tools
"""

from __future__ import annotations

import asyncio
import os
import re
import shlex
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field

from backend.config import expand, settings
from backend.memory import get_store
from mcp_servers.registry import build_fastmcp, tool

GROUP = "macos"
MEMORY_ROOT = settings.memory_path


# ---------------------------------------------------------------- runtime partagé
class Runtime:
    """Le backend y branche son routeur, son pilote d'alimentation et sa diffusion."""

    def __init__(self) -> None:
        self.desktop: Any = None
        self.broadcast: Any = None
        self.timers: dict[str, asyncio.Task[None]] = {}

    def desktop_power(self) -> Any:
        if self.desktop is None:  # serveur MCP autonome : routeur local sans diffusion
            from backend.desktop import DesktopPower
            from backend.router import Router

            async def _noop(_: dict[str, Any]) -> None:
                return None

            self.desktop = DesktopPower(Router(settings, _noop))
        return self.desktop


runtime = Runtime()


async def notify_macos(title: str, text: str, sound: str = "Glass") -> None:
    """Notification sur la machine maison (macOS, Linux avec notify-send, Windows), sans erreur si absente.
    Nom historique gardé : les rappels et les minuteurs l'appellent."""
    from backend import oskit

    await oskit.notify(title, text, sound)


# ---------------------------------------------------------------- mémoire
def _safe_path(rel: str, write: bool = False) -> Path:
    target, readonly = settings.resolve_memory(rel)
    if write and readonly:
        raise ValueError(f"{rel.split('/')[0]}/ est en lecture seule (mémoire d'un autre outil)")
    return target


@tool(group=GROUP)
def memory_list(subdir: Annotated[str, Field(description="Sous-dossier relatif, vide pour la racine")] = "") -> dict[str, Any]:
    """Liste les fichiers et dossiers de la mémoire ~/JarvisMemory (les dossiers montés en lecture seule,
    comme la mémoire de Claude Code sur un projet, apparaissent à la racine)."""
    base = _safe_path(subdir)
    if not base.is_dir():
        return {"error": f"Dossier introuvable : {subdir}"}
    entries = []
    if not subdir.strip("/"):
        entries += [{"name": name + "/", "size": None, "readonly": True} for name in settings.mount_paths]
    for p in sorted(base.iterdir()):
        if p.name.startswith("."):
            continue
        entries.append({"name": p.name + ("/" if p.is_dir() else ""), "size": p.stat().st_size if p.is_file() else None})
    return {"dir": subdir.strip("/") or ".", "entries": entries[:200]}


@tool(group=GROUP)
def memory_read(path: Annotated[str, Field(description="Chemin relatif dans ~/JarvisMemory")]) -> dict[str, Any]:
    """Lit un fichier texte de la mémoire ~/JarvisMemory."""
    target = _safe_path(path)
    if not target.is_file():
        return {"error": f"Fichier introuvable : {path}"}
    text = target.read_text(encoding="utf-8", errors="replace")
    return {"path": path, "content": text[:30000], "truncated": len(text) > 30000}


def _confirm_write(args: dict[str, Any], _ctx: dict[str, Any]) -> str | None:
    try:
        target = _safe_path(args.get("path", ""))
    except ValueError:
        return None  # sera refusé à l'exécution
    if target.exists() and args.get("mode", "overwrite") == "overwrite":
        return f"Écraser le fichier existant {args.get('path')}"
    return None


@tool(group=GROUP, risk="write_local", confirm=_confirm_write)
def memory_write(
    path: Annotated[str, Field(description="Chemin relatif dans ~/JarvisMemory, ex. Notes/idees.md")],
    content: Annotated[str, Field(description="Contenu à écrire")],
    mode: Annotated[Literal["overwrite", "append"], Field(description="overwrite ou append")] = "append",
) -> dict[str, Any]:
    """Écrit ou complète un fichier de la mémoire ~/JarvisMemory (écraser un fichier existant demande confirmation)."""
    target = _safe_path(path, write=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    if mode == "append" and target.exists():
        with target.open("a", encoding="utf-8") as fh:
            fh.write(("" if content.startswith("\n") else "\n") + content)
    else:
        target.write_text(content, encoding="utf-8")
    return {"ok": True, "path": path, "bytes": target.stat().st_size}


@tool(group=GROUP)
async def memory_search(
    query: Annotated[str, Field(description="Question ou mots-clés")],
    top_k: Annotated[int, Field(ge=1, le=10)] = 5,
) -> dict[str, Any]:
    """Recherche sémantique (RAG bge-m3) dans les notes et documents de ~/JarvisMemory."""
    store = get_store()
    hits = await store.search(query, top_k=top_k, min_score=0.3)
    if not hits:
        hits = store.keyword_search(query, limit=top_k)
    return {"results": hits}


def quick_note(text: str) -> Path:
    day = datetime.now()
    target = MEMORY_ROOT / "Notes rapides" / f"{day:%Y-%m-%d}.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    header = "" if target.exists() else f"# Notes du {day:%d/%m/%Y}\n"
    with target.open("a", encoding="utf-8") as fh:
        fh.write(f"{header}\n- {day:%H:%M} {text.strip()}")
    return target


# ---------------------------------------------------------------- presse-papier, web
@tool(group=GROUP)
async def clipboard_read() -> dict[str, Any]:
    """Lit le texte actuellement dans le presse-papier macOS."""
    proc = await asyncio.create_subprocess_exec("pbpaste", stdout=asyncio.subprocess.PIPE)
    out, _ = await proc.communicate()
    text = out.decode("utf-8", errors="replace")
    return {"content": text[:20000], "truncated": len(text) > 20000, "empty": not text.strip()}


@tool(group=GROUP)
async def web_search(
    query: Annotated[str, Field(description="Requête de recherche")],
    max_results: Annotated[int, Field(ge=1, le=10)] = 5,
) -> dict[str, Any]:
    """Recherche web DuckDuckGo (titres, extraits, liens)."""
    def run() -> list[dict[str, Any]]:
        try:
            from ddgs import DDGS
        except ImportError:  # ancien nom du paquet
            from duckduckgo_search import DDGS  # type: ignore[no-redef]
        return list(DDGS().text(query, region="fr-fr", max_results=max_results))

    try:
        results = await asyncio.wait_for(asyncio.to_thread(run), 15)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"Recherche indisponible : {exc}"}
    return {"results": [{"title": r.get("title"), "snippet": r.get("body"), "url": r.get("href")} for r in results]}


# ---------------------------------------------------------------- shell
READ_ONLY_COMMANDS = {
    "ls", "cat", "head", "tail", "grep", "rg", "pwd", "echo", "wc", "which", "whoami", "date", "uptime", "df", "du",
    "file", "stat", "ps", "printenv", "sw_vers", "uname", "sysctl", "system_profiler", "mdfind", "sort", "uniq", "cut",
    "tr", "jq", "tree", "basename", "dirname", "realpath", "ping", "dig", "host", "nslookup", "id", "hostname",
    "vm_stat", "top", "lsof", "pmset", "diskutil", "networksetup", "defaults", "brew", "ollama", "tailscale", "find",
    "sed", "less", "column", "nl", "md5", "shasum", "otool", "mdls", "ifconfig", "netstat", "scutil", "launchctl",
    # Linux
    "free", "lsblk", "lscpu", "nproc", "nvidia-smi", "rocm-smi", "journalctl", "systemctl", "sha256sum", "md5sum",
}
READ_ONLY_SUBCOMMANDS = {
    "git": {"status", "log", "diff", "show", "branch", "remote", "rev-parse", "ls-files", "blame", "describe", "tag"},
    "brew": {"list", "info", "search", "outdated", "config", "doctor", "--version"},
    "ollama": {"list", "ps", "show", "--version", "-v"},
    "tailscale": {"status", "ip", "ping", "netcheck", "version"},
    "diskutil": {"list", "info"},
    "pmset": {"-g"},
    "defaults": {"read"},
    "launchctl": {"list", "print"},
    "top": {"-l"},
    "systemctl": {"status", "list-units", "list-timers", "is-active", "is-enabled", "show"},
}
DANGEROUS_FLAGS = {
    "find": {"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls"},
    "sed": {"-i"},
    # Options qui lancent un programme ou écrivent un fichier sous une commande de lecture.
    "rg": {"--pre", "--pre-glob"},
    "git": {"--ext-diff", "--output", "--textconv", "--exec-path"},
}
# Un « & » seul (arrière-plan) sépare deux commandes comme « ; » : chacune est jugée à part.
SEGMENT_SPLIT = re.compile(r"\|\||&&|(?<![>&0-9])&(?!>)|[;|\n]")
# Variables qui font lancer un autre programme à une commande de lecture (git, pager, chargeur).
DANGEROUS_ENV = re.compile(r"^(GIT_\w+|\w*PAGER|EDITOR|VISUAL|LD_\w+|DYLD_\w+|BASH_ENV|ENV|PERL5\w*|PYTHON\w*|NODE_OPTIONS|RUBYOPT)=")
SUBSTITUTION = re.compile(r"\$\(([^()]*)\)|`([^`]*)`|[<>=]\(([^()]*)\)")
SAFE_REDIRECT = re.compile(r"\d?>\s*/dev/null|2>&1")


def _writes_without_sandbox(prog: str, args: list[str]) -> bool:
    """Commandes de lecture qui peuvent écrire : sed (commandes e et w, impossibles à exclure à coup sûr),
    sort -o / --output, uniq avec un fichier de sortie (second argument)."""
    if prog == "sed":
        return True
    if prog == "sort":
        return any(a.startswith(("-o", "--output")) for a in args)
    if prog == "uniq":
        return len([a for a in args if not a.startswith("-")]) >= 2
    return False
_WIN_DESTRUCTIVE = re.compile(
    r"\b(remove-item|rm|rmdir|rd|del|erase|ri|clear-content|clear-item|clear-recyclebin|format-volume|"
    r"remove-itemproperty|stop-computer|restart-computer|set-content|out-file)\b", re.I)


def _sed_in_place(token: str) -> bool:
    """-i, -i.bak, --in-place et les options courtes groupées (-Ei, -ni)."""
    if token.startswith("--"):
        return token.split("=", 1)[0] == "--in-place"
    return token.startswith("-") and "i" in token[1:].split(".", 1)[0]


def _destructive(reason: str) -> bool:
    from .registry import _is_destructive_shell  # import tardif : registry importe ce module

    return _is_destructive_shell(reason)


def _git_destructive(args: list[str]) -> str | None:
    """Commandes git qui perdent du travail sans retour possible : validées même en mode Auto (le mot
    « suppression » les classe destructives). Push, merge et le reste des écritures restent libres en Auto."""
    # Options globales avant la sous-commande (git -C dossier reset --hard) : on les saute.
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in {"-C", "-c", "--git-dir", "--work-tree"} else 1
    if i >= len(args):
        return None
    sub, rest = args[i], args[i + 1:]
    if sub == "reset" and any(a in {"--hard", "--merge", "--keep"} for a in rest):
        return "git reset --hard : suppression des modifications non enregistrées"
    if sub == "clean" and not any(a in {"-n", "--dry-run"} for a in rest):
        return "git clean : suppression des fichiers non suivis"
    if sub == "checkout" and ("--" in rest or "." in rest or any(a in {"-f", "--force"} for a in rest)):
        return "git checkout -- : suppression des modifications des fichiers visés"
    if sub == "restore" and not any(a in {"--staged", "-S"} for a in rest):
        return "git restore : suppression des modifications des fichiers visés"
    if sub == "branch" and "-D" in rest:
        return "git branch -D : suppression d'une branche non fusionnée"
    if sub == "stash" and rest[:1] and rest[0] in {"drop", "clear"}:
        return f"git stash {rest[0]} : suppression de modifications mises de côté"
    if sub == "push" and any(a in {"-f", "--force", "--force-with-lease", "--mirror", "--delete", "-d"}
                             or a.startswith(("--force-with-lease=", "+")) for a in rest):
        return "git push forcé ou suppression distante : réécriture de l'historique du dépôt distant"
    return None


# branch, tag et remote ne font que lister sans argument ou avec ces options ; sinon ils créent, renomment
# ou suppriment (git branch nom, git tag -d v1, git remote add …).
_GIT_LIST_ONLY = {
    "branch": {"-a", "--all", "-r", "--remotes", "-v", "-vv", "--verbose", "--list", "-l", "--show-current",
               "--merged", "--no-merged", "--contains", "--no-contains", "--sort", "--format", "--color", "--no-color"},
    "tag": {"-l", "--list", "-n", "--sort", "--contains", "--no-contains", "--merged", "--points-at", "--format"},
    "remote": {"-v", "--verbose", "show", "get-url"},
}


def _git_listing(sub: str, rest: list[str]) -> bool:
    allowed = _GIT_LIST_ONLY.get(sub)
    if allowed is None:
        return True
    if sub == "remote" and rest[:1] and rest[0] in {"show", "get-url"}:
        return True
    if sub == "tag" and any(a in {"-l", "--list"} for a in rest):
        return all(a.split("=", 1)[0] in allowed or not a.startswith("-") for a in rest)
    if sub == "branch" and any(a in {"-l", "--list", "--contains", "--merged", "--no-merged", "--no-contains"} for a in rest):
        return all(a.split("=", 1)[0] in allowed or not a.startswith("-") for a in rest)
    return all(a.split("=", 1)[0] in allowed for a in rest)


def classify_shell(command: str) -> str | None:
    """None = lecture seule (sans confirmation) ; sinon la raison de la confirmation."""
    from backend import oskit

    if oskit.IS_WIN:
        # PowerShell ne se découpe pas comme un shell POSIX : aucune commande n'est jugée sûre d'office.
        # Les suppressions sont signalées comme telles (mot « suppression ») : elles restent validées même en
        # Sans limite avec la confirmation des actions critiques.
        if _WIN_DESTRUCTIVE.search(command):
            return "Commande Windows de suppression ou d'effacement : validation obligatoire"
        return "Pas de bac à sable sous Windows : chaque commande est validée"
    sandboxed = oskit.shell_sandbox()[0] is not None
    if "`" in command or "$(" in command or re.search(r"[<>=]\(", command):
        # Ce qui est lancé dedans est jugé aussi : « ls $(rm -rf ~/x) » est une suppression.
        for match in SUBSTITUTION.finditer(command):
            inner = next((g for g in match.groups() if g is not None), "")
            if (why := classify_shell(inner)) and _destructive(why):
                return why
        return "Substitution de commande"
    if re.search(r">", SAFE_REDIRECT.sub("", command)):
        return "Redirection vers un fichier"
    for segment in SEGMENT_SPLIT.split(command):
        segment = segment.strip()
        if not segment:
            continue
        try:
            tokens = shlex.split(segment)
        except ValueError:
            return "Commande mal formée"
        while tokens and re.match(r"^\w+=", tokens[0]):
            # GIT_EXTERNAL_DIFF=…, PAGER=…, LD_PRELOAD=… font lancer un autre programme.
            if DANGEROUS_ENV.match(tokens[0]):
                return f"Variable d'environnement dangereuse ({tokens[0].split('=', 1)[0]})"
            tokens.pop(0)
        if not tokens:
            continue
        prog = os.path.basename(tokens[0])
        if prog in {"sudo", "su", "doas"}:
            return "Élévation de privilèges"
        if prog == "git":
            if (why := _git_destructive(tokens[1:])):
                return why
            if len(tokens) < 2 or tokens[1] not in READ_ONLY_SUBCOMMANDS["git"]:
                return f"git {tokens[1] if len(tokens) > 1 else ''} modifie le dépôt"
            if not _git_listing(tokens[1], tokens[2:]):
                return f"git {tokens[1]} avec ces arguments modifie le dépôt"
            if any(t.split("=", 1)[0] in DANGEROUS_FLAGS["git"] for t in tokens[2:]):
                return "Option dangereuse pour git"
            continue
        if prog not in READ_ONLY_COMMANDS:
            return f"« {prog} » peut modifier le système"
        if not sandboxed and _writes_without_sandbox(prog, tokens[1:]):
            # sed (commandes e et w de GNU sed), sort -o, uniq entrée sortie : écrivent ou exécutent. Sans bac à
            # sable pour les arrêter, ils sont validés comme une écriture.
            return f"« {prog} » peut écrire un fichier (pas de bac à sable sur ce système)"
        if prog == "systemctl":
            sub = next((t for t in tokens[1:] if not t.startswith("-")), "")
            if sub not in READ_ONLY_SUBCOMMANDS["systemctl"]:
                return f"« systemctl {sub} » peut modifier le système"
        elif prog in READ_ONLY_SUBCOMMANDS and (len(tokens) < 2 or tokens[1] not in READ_ONLY_SUBCOMMANDS[prog]):
            return f"« {prog} {tokens[1] if len(tokens) > 1 else ''} » peut modifier le système"
        if any(t.split("=", 1)[0] in DANGEROUS_FLAGS.get(prog, set()) for t in tokens[1:]) or (
            prog == "sed" and any(_sed_in_place(t) for t in tokens[1:])
        ):
            return f"Option dangereuse pour {prog}"
    return None


@tool(group=GROUP, risk="write_local", confirm=lambda args, _ctx: classify_shell(args.get("command", "")))
async def run_shell(
    command: Annotated[str, Field(description="Commande zsh à exécuter")],
    cwd: Annotated[str, Field(description="Dossier de travail")] = "~",
) -> dict[str, Any]:
    """Exécute une commande shell sur la machine maison (zsh ou bash, PowerShell sous Windows). Lecture seule :
    bac à sable sans écriture disque quand le système en a un (macOS, Linux avec bubblewrap) ; toute commande qui
    modifie ou supprime quelque chose passe par une confirmation de l'utilisateur."""
    from backend import oskit

    workdir = expand(cwd)
    if not workdir.is_dir():
        return {"error": f"Dossier introuvable : {cwd}"}
    read_only = classify_shell(command) is None
    argv = oskit.shell_argv(command, read_only)
    sandboxed = read_only and oskit.shell_sandbox()[0] is not None
    env = os.environ | {"PATH": oskit.tool_path()}
    started = time.perf_counter()
    proc = await asyncio.create_subprocess_exec(*argv, cwd=workdir, env=env, stdin=asyncio.subprocess.DEVNULL,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), settings.security.shell_timeout_s)
    except TimeoutError:
        proc.kill()
        return {"error": f"Délai de {settings.security.shell_timeout_s} s dépassé", "command": command}
    text = out.decode("utf-8", errors="replace")
    limit = settings.security.shell_max_output
    return {"exit_code": proc.returncode, "sandboxed": sandboxed, "output": text[-limit:],
            "truncated": len(text) > limit, "seconds": round(time.perf_counter() - started, 2)}


# ---------------------------------------------------------------- minuteurs
def start_timer(seconds: int, label: str) -> dict[str, Any]:
    timer_id = f"t{int(time.time() * 1000) % 10_000_000}"
    due = datetime.now() + timedelta(seconds=seconds)

    async def ring() -> None:
        await asyncio.sleep(seconds)
        text = label or "Minuteur terminé"
        await notify_macos("Nova", text)
        if runtime.broadcast:
            await runtime.broadcast({"type": "notice", "level": "timer", "text": f"⏰ {text}"})
        runtime.timers.pop(timer_id, None)

    runtime.timers[timer_id] = asyncio.get_running_loop().create_task(ring())
    return {"ok": True, "id": timer_id, "due": due.strftime("%H:%M:%S"), "label": label}


@tool(group=GROUP)
def create_timer(
    seconds: Annotated[int, Field(ge=1, le=86400, description="Durée en secondes")],
    label: Annotated[str, Field(description="Texte affiché à la fin")] = "",
) -> dict[str, Any]:
    """Lance un minuteur ; une notification sonne à la fin sur la machine maison."""
    return start_timer(seconds, label)


# ---------------------------------------------------------------- PC fixe
@tool(group=GROUP)
async def wake_desktop_pc(warmup: Annotated[bool, Field(description="Charger le modèle en VRAM après le réveil")] = True) -> dict[str, Any]:
    """Réveille le PC à GPU par Wake-on-LAN, attend qu'Ollama réponde puis préchauffe le modèle."""
    return await runtime.desktop_power().wake(warmup=warmup)


@tool(group=GROUP, risk="write_local", confirm=True)
async def sleep_desktop_pc(force: Annotated[bool, Field(description="Forcer même si Ollama génère")] = False) -> dict[str, Any]:
    """Met le PC fixe en veille (veille standard compatible Wake-on-LAN)."""
    return await runtime.desktop_power().sleep(force=force)


@tool(group=GROUP)
async def desktop_status() -> dict[str, Any]:
    """État du PC fixe : en ligne, latence Tailscale, modèle."""
    power = runtime.desktop_power()
    status = await power.router.check("desktop", force=True)
    return {"online": status.online, "latency_ms": status.latency_ms, "model": power.router.desktop_model,
            "models_installed": status.models, "error": status.error}


if __name__ == "__main__":
    build_fastmcp("jarvis-macos", {GROUP}).run()
