"""Serveur MCP « nova-macos » : mémoire, presse-papier, web, shell sandboxé, alimentation du PC fixe.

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
from backend.events import report_progress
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
    """Liste les fichiers et dossiers de la mémoire ~/NovaMemory (les dossiers montés en lecture seule,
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
    return {"dir": subdir.strip("/") or ".", "entries": entries[:200], "truncated": len(entries) > 200,
            "total": len(entries)}


@tool(group=GROUP)
def memory_read(
    path: Annotated[str, Field(description="Chemin relatif dans ~/NovaMemory")],
    offset: Annotated[int, Field(ge=0, description="Caractère où commencer (suite d'un fichier long : next_offset)")] = 0,
) -> dict[str, Any]:
    """Lit un fichier texte de la mémoire ~/NovaMemory, par morceaux de 30 000 caractères (next_offset donne la
    suite d'un long fichier)."""
    target = _safe_path(path)
    if not target.is_file():
        return {"error": f"Fichier introuvable : {path}"}
    text = target.read_text(encoding="utf-8", errors="replace")
    end = offset + 30000
    out: dict[str, Any] = {"path": path, "content": text[offset:end], "truncated": len(text) > end,
                           "length": len(text)}
    if len(text) > end:
        out["next_offset"] = end
    return out


def _replace_file(target: Path, data: bytes) -> None:
    """Écrit `data` à la place de `target` par un fichier temporaire (jamais un fichier vidé à moitié), en gardant
    les droits du fichier remplacé (un fichier en 600 restait lisible par tous après réécriture)."""
    tmp = target.with_name(f".{target.name}.{os.getpid()}.{time.monotonic_ns()}.tmp")
    try:
        tmp.write_bytes(data)
        if target.exists():
            os.chmod(tmp, target.stat().st_mode & 0o7777)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def _memory_name_error(path: str) -> str | None:
    """Noms refusés à l'écriture : vide, dossier (« Notes/ » créait un fichier Notes qui bloquait ensuite
    Notes/idees.md), caractère de contrôle, élément caché (jamais listé ni cherché)."""
    parts = [p for p in path.strip().strip("/").split("/") if p]
    if not parts or path.strip().endswith("/"):
        return f"Nom de fichier attendu, pas un dossier : {path!r}"
    if any(ord(c) < 32 or c == "\x7f" for c in path):
        return "Nom de fichier avec un caractère de contrôle (retour à la ligne, tabulation)"
    if any(p.startswith(".") for p in parts):
        return f"Nom caché (commençant par un point), jamais listé ni cherché : {path!r}"
    return None


def _confirm_write(args: dict[str, Any], _ctx: dict[str, Any]) -> str | None:
    if _memory_name_error(str(args.get("path", ""))):
        return None  # sera refusé à l'exécution
    try:
        target = _safe_path(args.get("path", ""))
    except ValueError:
        return None  # sera refusé à l'exécution
    if target.exists() and args.get("mode", "append") == "overwrite":   # même défaut que memory_write
        return f"Écraser le fichier existant {args.get('path')}"
    return None


@tool(group=GROUP, risk="write_local", confirm=_confirm_write)
def memory_write(
    path: Annotated[str, Field(description="Chemin relatif dans ~/NovaMemory, ex. Notes/idees.md")],
    content: Annotated[str, Field(description="Contenu à écrire")],
    mode: Annotated[Literal["overwrite", "append"], Field(description="overwrite ou append")] = "append",
) -> dict[str, Any]:
    """Écrit ou complète un fichier de la mémoire ~/NovaMemory (écraser un fichier existant demande confirmation)."""
    if (why := _memory_name_error(path)):
        return {"error": why}
    target = _safe_path(path, write=True)
    try:
        data = content.encode("utf-8")
    except UnicodeEncodeError:
        return {"error": "Contenu avec des caractères invalides (UTF-8 impossible) : rien n'a été écrit"}
    target.parent.mkdir(parents=True, exist_ok=True)
    if mode == "append" and target.exists():
        with target.open("ab") as fh:
            fh.write((b"" if content.startswith("\n") else b"\n") + data)
    else:
        # Fichier temporaire puis remplacement : une erreur (disque plein) ou une lecture pendant l'écriture ne
        # voit jamais un fichier vide.
        _replace_file(target, data)
    return {"ok": True, "path": path, "bytes": target.stat().st_size}


@tool(group=GROUP, risk="write_local")
def memory_edit(
    path: Annotated[str, Field(description="Chemin relatif dans ~/NovaMemory")],
    old_text: Annotated[str, Field(description="Passage exact à remplacer, tel qu'il est dans le fichier (memory_read), présent une seule fois")],
    new_text: Annotated[str, Field(description="Texte qui le remplace (vide pour le retirer)")],
) -> dict[str, Any]:
    """Remplace un passage d'un fichier de la mémoire (une section, une ligne) sans réécrire tout le fichier :
    rien d'autre ne change. Le passage doit y être exactement une fois ; sinon, rien n'est modifié."""
    if (why := _memory_name_error(path)):
        return {"error": why}
    target = _safe_path(path, write=True)
    if not target.is_file():
        return {"error": f"Fichier introuvable : {path}"}
    if not old_text:
        return {"error": "Passage à remplacer vide : memory_write ajoute à la fin"}
    # newline="" : les fins de ligne du fichier (\r\n d'un fichier Windows) restent telles quelles.
    with target.open(encoding="utf-8", newline="") as fh:
        text = fh.read()
    count = text.count(old_text)
    if count != 1:
        return {"error": f"Passage trouvé {count} fois (il en faut exactement une) : rien n'a été modifié"}
    try:
        data = text.replace(old_text, new_text).encode("utf-8")
    except UnicodeEncodeError:
        return {"error": "Contenu avec des caractères invalides (UTF-8 impossible) : rien n'a été écrit"}
    _replace_file(target, data)
    return {"ok": True, "path": path, "bytes": len(data)}


@tool(group=GROUP)
async def memory_search(
    query: Annotated[str, Field(description="Question ou mots-clés")],
    top_k: Annotated[int, Field(ge=1, le=10)] = 5,
) -> dict[str, Any]:
    """Recherche sémantique (RAG bge-m3) dans les notes et documents de ~/NovaMemory ; sans serveur d'embeddings
    ou sans résultat, recherche par mots-clés (sans casse ni accents)."""
    store = get_store()
    hits = await store.search(query, top_k=top_k, min_score=0.3)
    if hits:
        return {"results": hits, "mode": "sémantique"}
    return {"results": store.keyword_search(query, limit=top_k), "mode": "mots-clés"}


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
    "sleep", "true", "false",
    # Linux
    "free", "lsblk", "lscpu", "nproc", "nvidia-smi", "rocm-smi", "journalctl", "systemctl", "sha256sum", "md5sum",
}
# Lectures qui emportent des données dans le nom demandé (« dig <donnée>.exemple.test », « tailscale ping … ») ou
# montrent les variables d'environnement, donc les clés (printenv, et env sans programme à lancer) : le bac à sable
# de Nova n'interdit que l'écriture, pas le réseau. Validées en Auto, pour run_shell comme pour le Bash de Claude.
NETWORK_ASK = {"ping", "dig", "host", "nslookup", "tailscale", "printenv"}
READ_ONLY_SUBCOMMANDS = {
    "git": {"status", "log", "diff", "show", "branch", "remote", "rev-parse", "ls-files", "blame", "describe", "tag",
            "grep"},
    # Sans « outdated » : il peut mettre Homebrew à jour avant de répondre.
    "brew": {"list", "info", "search", "config", "doctor", "--version"},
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
# Variables qui font lancer un autre programme à une commande de lecture (git, pager, chargeur, less et son
# préprocesseur LESSOPEN, configuration de rg, PATH qui choisit le programme lancé).
DANGEROUS_ENV = re.compile(r"^(GIT_\w+|\w*PAGER|EDITOR|VISUAL|LD_\w+|DYLD_\w+|BASH_ENV|ENV|PERL5\w*|PYTHON\w*|NODE_OPTIONS|"
                           r"RUBYOPT|LESS\w*|PATH|RIPGREP_CONFIG_PATH|HOMEBREW_\w+|IFS)=")
# Seules ces variables passent en préfixe d'une commande de lecture (« LC_ALL=C sort ») : les autres (HOME,
# XDG_CONFIG_HOME, etc.) peuvent faire lire une configuration qui lance un programme.
SAFE_ENV = re.compile(r"^(LC_\w+|LANG|LANGUAGE|TZ|COLUMNS|LINES|TERM|NO_COLOR|CLICOLOR\w*)=")
SUBSTITUTION = re.compile(r"\$\(\(([^()]*)\)\)|\$\(([^()]*)\)|`([^`]*)`|[<>=]\(([^()]*)\)")
# Suivies d'un séparateur : « ls 2>&1foo » écrit dans le fichier « 1foo » (>& suivi d'un mot), « >/dev/nullx »
# vise un autre fichier.
SAFE_REDIRECT = re.compile(r"(?:\d?>\s*/dev/null|2>&1)(?=$|[\s;|&)])")
# Programme donné par son chemin : seulement depuis les dossiers du système (« /tmp/x/ls » n'est pas ls).
_SYSTEM_BIN = {"/bin", "/usr/bin", "/sbin", "/usr/sbin"}


def _mask_quoted(command: str) -> str | None:
    """La commande, même longueur, où ce qui est entre guillemets ou échappé est remplacé par « x » : un « | », un
    « ; » ou un « > » qui y figure est du texte (« grep -E 'mot|secret' », « rg '=>' »). None dès que la lecture
    n'est pas certaine (guillemet ouvert en fin de ligne, commentaire, « ${…} ») : l'appelant découpe alors sans tenir
    compte des guillemets, ce qui fait valider la commande."""
    out: list[str] = []
    quote = ""
    i = 0
    while i < len(command):
        c = command[i]
        if c == "\n" and quote:
            return None
        if quote != "'" and command.startswith("${", i):
            return None
        if quote == "'":
            quote = "" if c == "'" else quote
            out.append(c if c == "'" else "x")
        elif c == "\\":
            if i + 1 >= len(command) or command[i + 1] == "\n":
                return None
            out.append("xx")
            i += 1
        elif quote == '"':
            quote = "" if c == '"' else quote
            out.append(c if c == '"' else "x")
        elif c == "#" and (i == 0 or command[i - 1] in " \t\n;|&<>()"):
            return None
        else:
            quote = c if c in "'\"" else ""
            out.append(c)
        i += 1
    return None if quote else "".join(out)


def _segments(command: str) -> list[str]:
    """Commandes d'une ligne, séparées par ; | & ou un retour à la ligne hors guillemets."""
    masked = _mask_quoted(command)
    if masked is None:
        return SEGMENT_SPLIT.split(command)
    parts, start = [], 0
    for m in SEGMENT_SPLIT.finditer(masked):
        parts.append(command[start:m.start()])
        start = m.end()
    return [*parts, command[start:]]


def _long_opt(arg: str, *names: str) -> bool:
    """Option longue « --nom » ou « --nom=valeur », abrégée comme getopt l'accepte (« --out » pour --output)."""
    name = arg.split("=", 1)[0]
    return name.startswith("--") and len(name) > 2 and any(full.startswith(name) for full in names)


def _short_opt(arg: str, letters: str) -> bool:
    """Option courte, seule ou groupée (« -o », « -ao ») : l'une des lettres données y figure."""
    return arg.startswith("-") and not arg.startswith("--") and any(c in arg[1:] for c in letters)


# « sed -n 10,40p fichier » : affiche des lignes par leur numéro, la forme la plus courante. Seules des adresses
# chiffrées et la commande p : ni w, ni e, ni expression régulière où les cacher.
_SED_LINES = re.compile(r"(?:\d+|\$)(?:,(?:\d+|\$|\+\d+))?p(?:;(?:\d+|\$)(?:,(?:\d+|\$|\+\d+))?p)*")


def _sed_prints_lines(args: list[str]) -> bool:
    """sed -n suivi d'un script fait seulement de numéros de ligne et de p, puis de fichiers (ou l'entrée)."""
    options = [a for a in args if a.startswith("-")]
    rest = [a for a in args if not a.startswith("-")]
    return bool(rest) and set(options) <= {"-n", "-E", "-r"} and "-n" in options \
        and _SED_LINES.fullmatch(rest[0]) is not None


def _writes_without_sandbox(prog: str, args: list[str]) -> bool:
    """Commandes de lecture qui peuvent écrire : sed (commandes e et w, impossibles à exclure à coup sûr, sauf
    « sed -n 10,40p »),
    sort -o (aussi groupé, « -ro ») / --output, uniq avec un fichier de sortie (second argument), tree -o (et -R, qui écrit une page
    par dossier), file -C (compile un fichier magic), less -o / -O (journal)."""
    if prog == "sed":
        return not _sed_prints_lines(args)
    if prog == "sort":
        return any(_short_opt(a, "o") or _long_opt(a, "--output") for a in args)
    if prog == "uniq":
        # « - » est l'entrée standard, donc un fichier ; un motif ou des accolades peuvent en donner deux.
        files = [a for a in args if a == "-" or not a.startswith("-")]
        return len(files) >= 2 or "--" in args or any(c in a for a in files for c in "*?[{$")
    if prog == "tree":
        return any(_short_opt(a, "oR") or _long_opt(a, "--output") for a in args)
    if prog == "file":
        return any(_short_opt(a, "C") or _long_opt(a, "--compile") for a in args)
    if prog == "less":
        return any(_short_opt(a, "oO") or _long_opt(a, "--log-file", "--LOG-FILE") for a in args)
    return False


def _ps_shows_env(args: list[str]) -> bool:
    """ps montre l'environnement des programmes (clés comprises) : lettre e sans tiret (« ps eww », « ps auxe »),
    ou -E sous macOS. « ps -e » (tous les programmes sous Linux) n'en fait pas partie."""
    return any((a[:1] != "-" and a.isalpha() and "e" in a)
               or (a.startswith("-") and not a.startswith("--") and "E" in a) for a in args)


def _changes_setting(prog: str, args: list[str]) -> bool:
    """Commandes de la liste de lecture qui changent aussi un réglage du système (réseau, nom, heure, journaux,
    GPU) par un service du système : le bac à sable, qui n'interdit que l'écriture de fichiers, ne les arrête
    pas. Seules leurs formes de lecture passent sans validation."""
    values = [a for a in args if not a.startswith("-")]
    if prog == "networksetup":
        return bool(args) and not args[0].lower().startswith(
            ("-list", "-get", "-show", "-is", "-version", "-help", "-printcommands"))
    if prog == "scutil":
        # Sans argument, scutil lit ses ordres sur l'entrée (« echo … | scutil ») : il peut tout changer.
        if args[:1] == ["--nc"]:
            return args[1:2] not in (["list"], ["status"], ["show"], ["statistics"])
        # Sans -r ni -w : ils résolvent un nom donné, qui peut emporter une donnée lue plus tôt (comme ping, dig).
        return not args or args[0] not in {"--get", "--dns", "--proxy", "--nwi"}
    if prog == "sysctl":
        return any(a == "-w" or "=" in a or _short_opt(a, "wpf") or _long_opt(a, "--write", "--load", "--system")
                   for a in args)
    if prog == "hostname":
        return bool(values) or any(_short_opt(a, "Fb") or _long_opt(a, "--file", "--boot") for a in args)
    if prog == "date":
        if any(a.startswith("-s") or _long_opt(a, "--set") for a in args):
            return True
        if "-j" in args or any(_short_opt(a, "j") for a in args):
            return False   # macOS : -j n'applique jamais la date
        rest, skip = [], False
        for a in args:
            if skip:
                skip = False
            elif a in {"-r", "-d", "-f", "-v", "-z", "--date", "--reference", "--file"}:
                skip = True
            elif not a.startswith(("-", "+")):
                rest.append(a)
        return bool(rest)
    if prog == "ifconfig":
        # « ifconfig en0 » lit ; tout ce qui suit le nom de l'interface le change (« en0 down », « en0 -arp »).
        first = next((i for i, a in enumerate(args) if not a.startswith("-")), None)
        return first is not None and len(args) > first + 1
    if prog == "journalctl":
        return any(_long_opt(a, "--vacuum-time", "--vacuum-size", "--vacuum-files", "--rotate", "--flush", "--sync",
                             "--relinquish-var", "--smart-relinquish-var", "--setup-keys", "--update-catalog")
                   for a in args)
    if prog == "nvidia-smi":
        if values and not args[0].startswith("-"):
            return args[0] not in {"topo", "dmon", "pmon"}
        allowed = {"-q", "--query", "-L", "--list-gpus", "-x", "--xml-format", "-i", "--id", "-d", "--display",
                   "-l", "--loop", "-lms", "--loop-ms", "-u", "--unit", "-h", "--help", "--format", "--dtd"}
        return any(a.startswith("-") and a.split("=", 1)[0] not in allowed and not a.startswith("--query-")
                   for a in args)
    if prog == "rocm-smi":
        return any(a.split("=", 1)[0].startswith(("--set", "--reset", "--load", "--save", "--gpureset", "--ras"))
                   or a == "-r" for a in args)
    return False


def _quoting(command: str) -> tuple[bool, bool]:
    """Parenthèses de la commande : (hors de tout guillemet, entre guillemets doubles). Entre guillemets
    simples ou échappée, zsh n'en fait rien ; ailleurs, une parenthèse peut porter un qualificatif de glob
    (« ls *(e:'commande':) » lance la commande) ou un drapeau d'expansion (« "${(e)var}" »).
    Un commentaire (« # » hors guillemets en début de mot, jusqu'à la fin de la ligne) fait ignorer ses
    guillemets par zsh : une parenthèse qui s'y trouve compte comme hors guillemets, et la ligne suivante repart
    sans guillemet ouvert. Un « # » entre guillemets ou dans un mot (« "Fix #12 (x)" ») n'est pas un commentaire."""
    bare = other = dollar = False
    quote = ""
    i = 0
    while i < len(command):
        c = command[i]
        after_dollar, dollar = dollar, False
        if quote == "'":
            if c == "'":
                quote = ""
        elif quote == "$'":
            if c == "\\":
                i += 1
            elif c == "'":
                quote = ""
        elif c == "\\":
            i += 1   # « \( » est une parenthèse littérale : ni qualificatif ni drapeau
        elif quote == '"':
            if c == '"':
                quote = ""
            elif c in "()":
                other = True
        elif c == "'":
            # $'…' après tout « $ » nu, même le second de « $$ » (zsh lit « $$'a\'b' » comme $$ puis $'a\'b') ;
            # pas après « \$ », que l'échappement a déjà consommé
            quote = "$'" if after_dollar else "'"
        elif c == '"':
            quote = '"'
        elif c == "$":
            dollar = True
        elif c in "()":
            bare = True
        elif c == "#" and (i == 0 or command[i - 1] in " \t\n;|&<>"):
            end = command.find("\n", i)
            end = len(command) if end < 0 else end
            if "(" in command[i:end] or ")" in command[i:end]:
                bare = True
            i = end
            continue
        i += 1
    return bare, other


def _shell_rewrite(command: str) -> str | None:
    """Écritures que le shell transforme avant de lancer la commande, et que la lecture mot à mot ne voit pas :
    accolades (« find . {-exec,rm} -rf {} + » devient « find . -exec rm -rf {} + »), chaînes $'…' et $"…"
    (« $'-delete' »), affectation dans une expansion (« ${PATH::=.} », « ${HOME=…} »). Entre guillemets simples
    (et doubles pour les accolades), le shell n'en fait rien."""
    quote = ""
    i = 0
    while i < len(command):
        c = command[i]
        if quote == "'":
            if c == "'":
                quote = ""
        elif c == "\\":
            i += 1
        elif c == "$" and command[i + 1:i + 2] in ("'", '"'):
            return "Chaîne $'…' à décoder par le shell : commande dangereuse"
        elif c == "$" and command[i + 1:i + 2] == "{":
            end = command.find("}", i)
            body = command[i + 2:end if end >= 0 else len(command)]
            if "=" in body:
                return "Affectation dans une expansion (${…=…}) : commande dangereuse"
        elif quote == '"':
            if c == '"':
                quote = ""
        elif c == "'":
            quote = "'"
        elif c == '"':
            quote = '"'
        elif c == "{":
            end = command.find("}", i)
            body = command[i + 1:end] if end >= 0 else ""
            if ("," in body or ".." in body) and _brace_dangerous(command, i, body):
                return "Accolades développées par le shell ({…,…}) : commande dangereuse"
        i += 1
    return None


def _brace_dangerous(command: str, start: int, body: str) -> bool:
    """« cat src/{a,b}.py » donne des fichiers : libre. Dangereux : une variante qui commence par « - » en début de
    mot (une option cachée, « {-exec,rm} », « {-i,} »), ou des accolades dans le premier mot de la commande
    (« {rm,-rf,x} » lance rm)."""
    word_start = max(command.rfind(ch, 0, start) for ch in " \t\n;|&(") + 1
    prefix = re.sub(r"[{},'\"]", "", command[word_start:start])
    alternatives = re.split(r",|\.\.", body)
    if prefix.startswith("-"):
        return True   # « -{i,x} » donne -i et -x
    if not prefix and any(a.lstrip("'\"").startswith("-") or a == "" for a in alternatives):
        return True
    before = command[:word_start].rstrip()
    return not before or before[-1] in ";|&(\n" or bool(re.search(r"(?:^|[;|&(\n])\s*(?:\w+=\S*\s+)*$", before))


def _flag_matches(token: str, flags: set[str]) -> bool:
    """Option dangereuse, longue abrégée comprise (git accepte « --outp » pour --output, rg « --pr » pour --pre)."""
    if token.startswith("--"):
        return _long_opt(token, *(f for f in flags if f.startswith("--")))
    return token.split("=", 1)[0] in flags


def _paren_reason(command: str) -> str | None:
    bare, other = _quoting(command)
    if bare:
        # Le mot « dangereuse » la classe destructive : validée aussi en Auto pour Claude Code, et en Sans
        # limite avec la confirmation des actions critiques.
        return "Parenthèse hors guillemets (qualificatif de glob zsh, sous-shell) : commande dangereuse"
    if other:
        return "Parenthèse dans la commande (expansion du shell)"
    return None
_WIN_DESTRUCTIVE = re.compile(
    r"\b(remove-item|rm|rmdir|rd|del|erase|ri|clear-content|clear-item|clear-recyclebin|format-volume|"
    r"remove-itemproperty|stop-computer|restart-computer|set-content|out-file|stop-process|taskkill|"
    r"reg\s+delete|clear-disk|remove-partition|(?<!-)format(?!-)|move-item)\b", re.I)
# Code lancé sans être lu (Invoke-Expression, iex) : jugé comme une suppression possible.
_WIN_OPAQUE = re.compile(r"\b(invoke-expression|iex)\b", re.I)


def _sed_in_place(token: str) -> bool:
    """-i, -i.bak, --in-place et les options courtes groupées (-Ei, -ni)."""
    if token.startswith("--"):
        return token.split("=", 1)[0] == "--in-place"
    return token.startswith("-") and "i" in token[1:].split(".", 1)[0]


def _destructive(reason: str, command: str = "") -> bool:
    from .registry import _is_destructive_shell  # import tardif : registry importe ce module

    return _is_destructive_shell(reason, command)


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
    if sub == "remote" and rest[:1] == ["get-url"]:
        return True
    if sub == "remote" and rest[:1] == ["show"]:
        # « git remote show https://exemple.test/<donnée> » contacte l'adresse donnée : seul un nom de dépôt
        # distant déjà configuré (« origin ») reste une lecture.
        return all(not re.search(r"[:/@\\]", a) for a in rest[1:] if not a.startswith("-"))
    if sub == "tag" and any(a in {"-l", "--list"} for a in rest):
        return all(a.split("=", 1)[0] in allowed or not a.startswith("-") for a in rest)
    if sub == "branch" and any(a in {"-l", "--list", "--contains", "--merged", "--no-merged", "--no-contains"} for a in rest):
        return all(a.split("=", 1)[0] in allowed or not a.startswith("-") for a in rest)
    return all(a.split("=", 1)[0] in allowed for a in rest)


def classify_shell(command: str, sandboxed: bool | None = None, cd_followed: bool = False) -> str | None:
    """None = lecture seule (sans confirmation) ; sinon la raison de la confirmation.

    `sandboxed` : la commande tournera-t-elle dans le bac à sable de Nova ? Par défaut, oui s'il y en a un sur ce
    système (run_shell). Les commandes Bash de Claude Code tournent hors de ce bac à sable : False.
    `cd_followed` : l'appelant suit les cd de la commande et juge chaque chemin depuis le bon dossier (Bash de
    Claude, voir backend.agent._bash_doubt) : un cd n'est alors pas une raison de valider."""
    from backend import oskit

    from .registry import NOVA_API_REASON, nova_api_call

    if nova_api_call(command):
        return NOVA_API_REASON
    if oskit.IS_WIN:
        # PowerShell ne se découpe pas comme un shell POSIX : aucune commande n'est jugée sûre d'office.
        # Les suppressions sont signalées comme telles (mot « suppression ») : elles restent validées même en
        # Sans limite avec la confirmation des actions critiques.
        if _WIN_DESTRUCTIVE.search(command):
            return "Commande Windows de suppression ou d'effacement : validation obligatoire"
        if _WIN_OPAQUE.search(command):
            return "Commande Windows qui lance du code non lu (risque de suppression) : validation obligatoire"
        return "Pas de bac à sable sous Windows : chaque commande est validée"
    sandbox_tool = oskit.shell_sandbox()[0] if sandboxed is not False else None
    sandboxed = sandbox_tool is not None
    if "`" in command or "$(" in command or re.search(r"[<>=]\(", command):
        # Ce qui est lancé dedans est jugé aussi : « ls $(rm -rf ~/x) » est une suppression.
        for match in SUBSTITUTION.finditer(command):
            if match.group(1) is not None:
                continue   # $(( calcul )) : rien n'y est lancé
            inner = next((g for g in match.groups() if g is not None), "")
            if (why := classify_shell(inner)) and _destructive(why, inner):
                # Relue en entier, la commande ne montre pas ce que lance la substitution : la raison le dit.
                if "dangereuse" in why or "suppression" in why:
                    return why
                return f"{why} (substitution) : commande dangereuse"
        # Et autour : « rm -rf x $(pwd) » ou « ls $(pwd) *(e:'rm -rf x':) » restent destructives.
        rest = SUBSTITUTION.sub("", command)
        why = classify_shell(rest) if rest != command else _paren_reason(rest)
        if why and _destructive(why):
            return why
        return "Substitution de commande"
    paren = _paren_reason(command)
    if paren and _destructive(paren):
        return paren
    if (rewrite := _shell_rewrite(command)):
        return rewrite
    if re.search(r"/environ\b", command):
        # /proc/<pid>/environ : les variables (clés comprises) des autres programmes, Nova compris.
        return "Lecture des variables d'environnement d'un programme : validation"
    if re.search(r"\$\{?~", command):
        # ${~var} : le contenu de la variable devient un motif de glob, qualificatifs compris.
        return "Expansion de motif (${~…}) : commande dangereuse"
    if ">" in SAFE_REDIRECT.sub("", _mask_quoted(command) or command):
        return "Redirection vers un fichier"
    for segment in _segments(command):
        segment = segment.strip()
        if not segment:
            continue
        try:
            tokens = shlex.split(segment)
        except ValueError:
            return "Commande mal formée"
        assigned = False
        while tokens and re.match(r"^\w+=", tokens[0]):
            # GIT_EXTERNAL_DIFF=…, PAGER=…, LD_PRELOAD=…, LESSOPEN=… font lancer un autre programme.
            name = tokens[0].split("=", 1)[0]
            if DANGEROUS_ENV.match(tokens[0]):
                return f"Variable d'environnement dangereuse ({name})"
            if not SAFE_ENV.match(tokens[0]):
                return f"Variable d'environnement en préfixe ({name})"
            assigned = True
            tokens.pop(0)
        if not tokens:
            if assigned:
                # « X=… ; ls ${~X} » : une variable du shell posée ici sert plus loin dans la commande.
                return "Affectation de variable du shell"
            continue
        if "/" in tokens[0] and os.path.dirname(tokens[0]) not in _SYSTEM_BIN:
            return f"Programme désigné par un chemin ({tokens[0]})"
        prog = os.path.basename(tokens[0])
        if cd_followed and prog in {"cd", "pushd", "popd"}:
            continue
        if prog in {"sudo", "su", "doas"}:
            return "Élévation de privilèges"
        if prog == "git":
            if (why := _git_destructive(tokens[1:])):
                return why
            if len(tokens) < 2 or tokens[1] not in READ_ONLY_SUBCOMMANDS["git"]:
                return f"git {tokens[1] if len(tokens) > 1 else ''} modifie le dépôt"
            if not _git_listing(tokens[1], tokens[2:]):
                return f"git {tokens[1]} avec ces arguments modifie le dépôt"
            if any(_flag_matches(t, DANGEROUS_FLAGS["git"]) for t in tokens[2:]):
                return "Option dangereuse pour git"
            if tokens[1] == "grep" and any(_short_opt(t, "O") or _long_opt(t, "--open-files-in-pager") for t in tokens[2:]):
                return "Option dangereuse pour git grep (-O lance un programme)"
            continue
        if prog == "env" and all(t.startswith("-") or re.match(r"^\w+=", t) for t in tokens[1:]):
            return "« env » montre les variables d'environnement : validation"   # « env rm -rf x » : plus bas
        if prog not in READ_ONLY_COMMANDS:
            return f"« {prog} » peut modifier le système"
        if not sandboxed and _writes_without_sandbox(prog, tokens[1:]):
            # sed (commandes e et w de GNU sed), sort -o, uniq entrée sortie : écrivent ou exécutent. Sans bac à
            # sable pour les arrêter, ils sont validés comme une écriture.
            return f"« {prog} » peut écrire un fichier (pas de bac à sable sur ce système)"
        if prog == "sed" and sandbox_tool != "sandbox-exec" and not _sed_prints_lines(tokens[1:]):
            # GNU sed (Linux) lance un programme par sa commande e ou le drapeau e de s///. Le bac à sable n'arrête
            # que l'écriture de fichiers : le programme lancé garde le réseau. Le sed de macOS n'a pas de commande e.
            return "« sed » peut lancer un programme (commande e de GNU sed)"
        if prog == "sort" and any(_long_opt(t, "--compress-program") for t in tokens[1:]):
            # sort passe ses fichiers temporaires au programme nommé (« --compress-program=sh » exécute les lignes),
            # bac à sable ou non : il garde le réseau.
            return "Option dangereuse pour sort (--compress-program lance un programme)"
        if _changes_setting(prog, tokens[1:]):
            return f"« {prog} {tokens[1] if len(tokens) > 1 else ''} » peut modifier le système"
        if prog == "systemctl":
            sub = next((t for t in tokens[1:] if not t.startswith("-")), "")
            if sub not in READ_ONLY_SUBCOMMANDS["systemctl"]:
                return f"« systemctl {sub} » peut modifier le système"
        elif prog in READ_ONLY_SUBCOMMANDS and (len(tokens) < 2 or tokens[1] not in READ_ONLY_SUBCOMMANDS[prog]):
            return f"« {prog} {tokens[1] if len(tokens) > 1 else ''} » peut modifier le système"
        if prog == "brew" and any("/" in t or t.endswith(".rb") or _long_opt(t, "--github") for t in tokens[2:]):
            # « brew info ./x.rb » charge (et lance) la formule donnée ; --github ouvre le navigateur.
            return "« brew » avec un fichier de formule ou --github : validation"
        if any(_flag_matches(t, DANGEROUS_FLAGS.get(prog, set())) for t in tokens[1:]) or (
            prog == "sed" and any(_sed_in_place(t) for t in tokens[1:])
        ):
            return f"Option dangereuse pour {prog}"
        # Après les sous-commandes : « tailscale funnel 8420 » garde sa raison (modifie le système).
        if prog in NETWORK_ASK:
            return f"« {prog} » accède au réseau ou aux variables d'environnement : validation"
        if prog == "ps" and _ps_shows_env(tokens[1:]):
            return "« ps » avec e ou -E montre les variables d'environnement des programmes : validation"
    # Parenthèse entre guillemets doubles (« "${(e)var}" ») : validée, sans masquer un motif plus grave.
    return paren


# Réglages d'un dépôt qui font lancer un programme à une commande git de lecture (git status lance core.fsmonitor,
# git diff un diff.*.textconv). Ceux de ta configuration globale sont les tiens ; ceux d'un dépôt cloné peuvent
# être piégés.
_GIT_RUNS_CODE = re.compile(
    r"^(core\.(fsmonitor|pager|sshcommand|askpass|gitproxy)|diff\.external|diff\..+\.(textconv|command)"
    r"|pager\..+|filter\..+\.(clean|smudge|process)|credential\..*helper|gpg\..*program)$", re.I)
# Un fichier inclus par include.path apparaît avec la portée « local » : ses réglages sont lus comme les autres.


def _git_dir_args(command: str, cwd: Path) -> list[Path]:
    """Dossiers où tournent les commandes git de la ligne : le dossier de travail, ou celui de « git -C … »."""
    dirs: list[Path] = []
    for segment in _segments(command):
        try:
            tokens = shlex.split(segment)
        except ValueError:
            continue
        if not tokens or os.path.basename(tokens[0]) != "git":
            continue
        target = cwd
        if len(tokens) > 2 and tokens[1] == "-C":
            target = (cwd / os.path.expanduser(tokens[2])).resolve()
        dirs.append(target)
    return dirs


def git_repo_risk(command: str, cwd: str = "~") -> str | None:
    """Raison de valider une commande git de lecture dans un dépôt dont la configuration (locale, d'arbre de
    travail ou incluse par elle) lance un programme : le classement par mots ne la voit pas."""
    if "git" not in command:
        return None
    import subprocess

    base = expand(cwd) if cwd else Path.home()
    for target in _git_dir_args(command, base):
        if not os.path.isdir(target):   # Path.is_dir lève sur un dossier interdit
            continue
        try:
            out = subprocess.run(["git", "-C", str(target), "config", "--list", "--show-scope", "-z"],
                                 capture_output=True, text=True, timeout=10,
                                 env=os.environ | {"GIT_CONFIG_NOSYSTEM": "1"}).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        parts = out.split("\0")
        # -z : « portée\0clé\nvaleur\0 », entrée après entrée.
        for scope, entry in zip(parts[0::2], parts[1::2], strict=False):
            key, _, value = entry.partition("\n")
            if scope in ("local", "worktree") and _GIT_RUNS_CODE.match(key) \
                    and value.strip().lower() not in ("", "false", "0", "no", "off"):
                return f"Dépôt dont la configuration lance un programme ({key}) : validation"
    return None


# « cd dossier && … » en tête, dossier écrit en toutes lettres : la forme que les modèles écrivent le plus.
_LEADING_CD = re.compile(r"""\s*cd\s+(?:'([^'\n]+)'|"([^"$`\\\n]+)"|([\w./~@+][\w./@+-]*))\s*&&\s*(?=\S)""")


def _follow_cd(command: str, cwd: str) -> tuple[str, str]:
    """(suite de la commande, dossier où elle tourne) quand elle commence par un cd vers un dossier qui existe ;
    sinon la commande telle quelle, que son cd fait valider."""
    from backend import oskit

    m = _LEADING_CD.match(command)
    if m is None or oskit.IS_WIN or os.environ.get("CDPATH"):
        return command, cwd
    target = m.group(1) or m.group(2) or os.path.expanduser(m.group(3))
    if target.startswith("-") or (m.group(3) is None and target.startswith("~")):
        return command, cwd
    folder = expand(cwd) / target
    return (command[m.end():], str(folder.resolve())) if os.path.isdir(folder) else (command, cwd)


def _shell_reason(args: dict[str, Any]) -> str | None:
    command, cwd = _follow_cd(args.get("command", ""), args.get("cwd") or "~")
    return classify_shell(command) or git_repo_risk(command, cwd)


@tool(group=GROUP, risk="write_local", confirm=lambda args, _ctx: _shell_reason(args))
async def run_shell(
    command: Annotated[str, Field(description="Commande zsh à exécuter")],
    cwd: Annotated[str, Field(description="Dossier de travail")] = "~",
    max_seconds: Annotated[int, Field(ge=0, description="Durée maximale, seulement pour une commande qui ne finit "
                                      "jamais seule (serveur, tail -f) ; 0 : la laisser finir")] = 0,
) -> dict[str, Any]:
    """Exécute une commande shell sur la machine maison (zsh ou bash, PowerShell sous Windows). Lecture seule :
    bac à sable sans écriture disque quand le système en a un (macOS, Linux avec bubblewrap) ; toute commande qui
    modifie ou supprime quelque chose passe par une confirmation de l'utilisateur."""
    from backend import oskit

    workdir = expand(cwd)
    if not workdir.is_dir():
        return {"error": f"Dossier introuvable : {cwd}"}
    read_only = _shell_reason({"command": command, "cwd": cwd}) is None
    argv = oskit.shell_argv(command, read_only)
    sandboxed = read_only and oskit.shell_sandbox()[0] is not None
    env = oskit.shell_env(read_only)
    limit = settings.security.shell_max_output
    started = time.perf_counter()
    # Groupe de processus à part : au délai dépassé, tout ce que la commande a lancé s'arrête avec elle
    # (« sleep 9999 & » survivait au shell).
    proc = await asyncio.create_subprocess_exec(*argv, cwd=workdir, env=env, stdin=asyncio.subprocess.DEVNULL,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                                                start_new_session=not oskit.IS_WIN)
    tail = bytearray()
    total = 0

    async def read_all() -> None:
        # Seule la fin est gardée (« cat /dev/urandom » ne remplit pas la mémoire jusqu'au délai).
        nonlocal total
        assert proc.stdout is not None
        while chunk := await proc.stdout.read(65536):
            total += len(chunk)
            tail.extend(chunk)
            del tail[:-limit * 4]
        await proc.wait()

    async def still_running() -> None:
        # Longue commande : le chat montre qu'elle avance, au lieu d'avoir l'air figé.
        while True:
            await asyncio.sleep(30)
            spent = int(time.perf_counter() - started)
            await report_progress({"type": "tool", "name": "run_shell", "state": "progress",
                                   "text": f"Commande en cours depuis {spent // 60} min {spent % 60:02d} s"})

    delay = min(max_seconds or settings.security.shell_timeout_s, settings.security.shell_timeout_s)
    ticker = asyncio.create_task(still_running())
    try:
        await asyncio.wait_for(read_all(), delay)
    except TimeoutError:
        _kill_tree(proc)
        await proc.wait()
        # Ce qu'elle a déjà écrit n'est pas perdu.
        return {"error": f"Arrêtée après {delay} s", "command": command,
                "output": tail.decode("utf-8", errors="replace")[-limit:]}
    except asyncio.CancelledError:
        # Tour arrêté (« Arrêter », conversation supprimée, mise à jour) : la commande s'arrête avec lui, au
        # lieu de continuer seule, sans délai, à écrire où elle voulait.
        _kill_tree(proc)
        raise
    finally:
        ticker.cancel()
    text = tail.decode("utf-8", errors="replace")
    return {"exit_code": proc.returncode, "sandboxed": sandboxed, "output": text[-limit:],
            "truncated": total > len(tail) or len(text) > limit, "seconds": round(time.perf_counter() - started, 2)}


def _kill_tree(proc: asyncio.subprocess.Process) -> None:
    """Arrête la commande et ce qu'elle a lancé (son groupe de processus hors Windows)."""
    import signal

    try:
        if hasattr(os, "killpg"):
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except (ProcessLookupError, PermissionError):
        pass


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
    """Réveille le PC à GPU par Wake-on-LAN, attend qu'Ollama réponde puis préchauffe le modèle (warmup)."""
    # Réveil demandé par l'assistant pour une tâche, même sans préchauffage : Auto peut se servir du PC.
    return await runtime.desktop_power().wake(warmup=warmup, for_task=True)


@tool(group=GROUP, risk="write_local", confirm=True)
async def sleep_desktop_pc(force: Annotated[bool, Field(description="Forcer même si Ollama génère")] = False) -> dict[str, Any]:
    """Met le PC fixe en veille (veille standard compatible Wake-on-LAN)."""
    return await runtime.desktop_power().sleep(force=force)


@tool(group=GROUP)
async def desktop_status() -> dict[str, Any]:
    """État du PC fixe : en ligne (Ollama), allumé ou en veille, modèles en mémoire vidéo, latence Tailscale."""
    power = runtime.desktop_power()
    status = await power.router.check("desktop", force=True)
    state = await power.router.desktop_state(status, force=True)
    return {"online": status.online, "latency_ms": status.latency_ms, "model": power.router.desktop_model,
            "models_installed": status.models, "error": status.error, "state": state["state"],
            "power_on": state["power_on"], "loaded_models": state["loaded_models"]}


if __name__ == "__main__":
    build_fastmcp("nova-macos", {GROUP}).run()
