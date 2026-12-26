"""Agent : pré-filtre (< 50 ms), routage (Mac / PC à GPU / Claude / Gemini / Codex / Antigravity), mode Privé (modèle
sans filtre du PC, sans outils), outils perso, 3 modes de permission (Demander, Auto, Sans limite)."""

from __future__ import annotations

import asyncio
import fnmatch
import glob
import itertools
import json
import logging
import re
import shutil
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from mcp_servers import (  # noqa: F401 - enregistre les outils maison dans REGISTRY
    antigravity_delegate,
    apps_tools,
    claude_delegate,
    codex_delegate,
    files_tools,
    gemini_delegate,
    macos_tools,
    music_tools,
    work_tools,
)
from mcp_servers.claude_delegate import _SHELL_RC_FILES, DATA_RULE
from mcp_servers.registry import _OVERWRITE_TOOLS, REGISTRY, _is_destructive_shell, parse_args
from mcp_servers.registry import call as call_tool

from . import (
    agent_events,
    ai_sessions,
    awaiting,
    compaction,
    explore,
    llm,
    oskit,
    session_info,
    skills,
    work,
    worktrees,
)
from .config import Settings, expand, settings
from .events import Sender, current_conversation, current_permission_mode, progress_sink, waiting_for_user
from .llm import EngineError
from .mcp_hub import _CRITICAL, _READ, INPUT_TIMEOUT_S, McpToolSpec, mcp_hub
from .memory import MemoryStore, conversation_title
from .presence import when
from .router import Mode, Router
from .spoken import plain

log = logging.getLogger("nova.agent")

JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
        "novembre", "décembre"]


# ====================================================================== confirmation humaine
@dataclass
class ConfirmDecision:
    approved: bool
    always_session: bool = False
    values: dict[str, Any] | None = None


class ConfirmBroker:
    """Une demande part vers TOUTES les fenêtres ouvertes ; la première réponse tranche."""

    def __init__(self, broadcast: Sender, timeout_s: int):
        self.broadcast = broadcast
        self.timeout_s = timeout_s
        self._pending: dict[str, asyncio.Future[ConfirmDecision]] = {}
        # Demande d'origine et heure d'émission : renvoyées à un client qui se (re)connecte, sinon
        # le téléphone sorti de veille ne voit jamais la demande, qui expire en refus.
        self._requests: dict[str, tuple[dict[str, Any], float]] = {}
        self.listeners: list[Sender] = []

    async def _emit(self, event: dict[str, Any]) -> None:
        await self.broadcast(event)
        for listener in list(self.listeners):
            try:
                await listener(event)
            except Exception:  # noqa: BLE001
                log.exception("Écouteur de confirmation en échec")

    async def ask(self, tool: str, args: dict[str, Any], reason: str, risk: str = "write_local",
                  fields: list[dict[str, Any]] | None = None, conversation_id: str | None = None,
                  destructive: bool = False, timeout_s: float | None = None) -> ConfirmDecision:
        timeout_s = timeout_s or self.timeout_s
        cid = uuid.uuid4().hex[:10]
        conversation_id = conversation_id or current_conversation.get()
        fut: asyncio.Future[ConfirmDecision] = asyncio.get_running_loop().create_future()
        self._pending[cid] = fut
        request = {
            "type": "confirm_request",
            "id": cid,
            "tool": tool,
            "args": args,
            "reason": reason,
            "risk": risk,
            "timeout_s": timeout_s,
            "conversation_id": conversation_id,
            # Perte de données : à valider dans le Studio, jamais d'un « oui » dit à la voix (openai_api).
            **({"destructive": True} if destructive else {}),
            **({"fields": fields} if fields else {}),
        }
        self._requests[cid] = (request, time.monotonic())
        waiting_for_user[conversation_id] += 1
        try:
            await self._emit(request)
            return await asyncio.wait_for(fut, timeout_s)
        except TimeoutError:
            return ConfirmDecision(False, False)
        finally:
            waiting_for_user[conversation_id] -= 1
            self._pending.pop(cid, None)
            self._requests.pop(cid, None)
            await self._emit({"type": "confirm_resolved", "id": cid})

    async def ask_input(self, server: str, message: str, schema: dict[str, Any]) -> dict[str, Any] | None:
        """Saisie demandée par un serveur MCP (mot de passe maître…) : la valeur va au serveur, jamais au modèle."""
        fields = [
            {"name": name, "label": prop.get("title") or prop.get("description") or name,
             "secret": "password" in name.lower() or prop.get("format") == "password"}
            for name, prop in (schema.get("properties") or {}).items()
        ]
        dec = await self.ask(f"{server} · saisie", {}, message or f"{server} demande une saisie", risk="secret",
                             fields=fields or [{"name": "value", "label": "Valeur", "secret": True}],
                             timeout_s=min(INPUT_TIMEOUT_S, self.timeout_s))
        return dec.values if dec.approved else None

    def resolve(self, cid: str, approved: bool, always_session: bool = False,
                values: dict[str, Any] | None = None) -> bool:
        fut = self._pending.get(cid)
        if fut and not fut.done():
            fut.set_result(ConfirmDecision(approved=approved, always_session=always_session, values=values))
            return True
        return False

    def pending_requests(self) -> list[dict[str, Any]]:
        """Demandes encore ouvertes, avec le temps qui leur reste (état initial d'un client)."""
        now = time.monotonic()
        return [
            {**req, "timeout_s": max(1, round(req["timeout_s"] - (now - at)))}
            for req, at in self._requests.values()
        ]

    def deny_conversation(self, conversation_id: str) -> int:
        """Tour arrêté ou conversation supprimée : ses demandes encore ouvertes sont refusées (sinon elles restaient
        affichées sur tous les appareils, et « Valider » répondait « ok » sans que rien ne se passe)."""
        n = 0
        for cid, (req, _at) in list(self._requests.items()):
            fut = self._pending.get(cid)
            if req.get("conversation_id") == conversation_id and fut and not fut.done():
                fut.set_result(ConfirmDecision(False, False))
                n += 1
        return n

    def deny_all(self) -> None:
        for fut in self._pending.values():
            if not fut.done():
                fut.set_result(ConfirmDecision(False, False))


# ====================================================================== pré-filtre
@dataclass
class RuleHit:
    text: str


# « 1h30 » : l'unité est suivie d'un chiffre (pas de \b entre « h » et « 30 »), les 30 sont des minutes (_H_MIN).
_DURATION = re.compile(r"(\d+(?:[.,]\d+)?)\s*(h|heures?|min(?:utes?)?|mn|s|sec(?:ondes?)?)(?![^\W\d_])", re.I)
_H_MIN = re.compile(r"(\d+)\s*h\s*(\d{1,2})\b(?!\s*(?:min|mn|s\b|sec))", re.I)
_TIMER = re.compile(r"^\s*(?:lance\s+|mets\s+|démarre\s+)?(?:un\s+)?(?:minuteur|timer|chrono)\b|^\s*rappelle[- ]moi\s+dans\b", re.I)
# « note : … », « Note, … », « note que … », « prends note que … », « retiens que … » : le mot seul en tête du
# message suivi d'un séparateur (deux-points, virgule, tiret entre espaces) ou de « que ». Dicté sans
# ponctuation (« note acheter du pain », « retiens le code 1234 ») : le texte qui suit, sauf une question
# (« note la date ? ») ou « note de … » (« note de frais »). Pas « notes de réunion », « Notebook : », ni
# « retiens-tu ce que… » (ceux-là vont au modèle).
_NOTE = re.compile(
    r"^\s*(?:note(?:\s+rapide)?|prends?\s+note|retiens)"
    r"(?:\s*[:,]|\s+[\-–]\s|\s+que\b|\s+qu['’]|\s+(?!(?:de|du|des|d['’])\b)(?!.*\?\s*$)(?=\w))\s*(?P<text>.+)",
    re.I | re.S,
)
_TIME = re.compile(r"^\s*(?:quelle\s+heure(?:\s+est[- ]il)?|il\s+est\s+quelle\s+heure|l'heure)\s*\??\s*$", re.I)
_DATE = re.compile(r"^\s*(?:quel\s+jour(?:\s+sommes[- ]nous|\s+on\s+est)?|quelle\s+(?:est\s+la\s+)?date(?:\s+d'aujourd'hui)?|on\s+est\s+le\s+combien)\s*\??\s*$", re.I)
_PC = r"(?:le\s+|mon\s+|l['’]\s*)?(?:pc|ordi(?:nateur)?)(?:\s+fixe)?"
# La phrase doit s'arrêter là (politesse et ponctuation finale permises) : « éteins le pc du salon », « allume
# l'ordinateur portable de Marie » ou une question vont au modèle, qui sait demander lequel.
_PC_END = r"\s*(?:,?\s*(?:s['’]il\s+te\s+pla[iî]t|stp|svp))?\s*[.!]*\s*$"
_PC_WAKE = re.compile(rf"^\s*(?:r[ée]veille|r[ée]veiller|allume|allumer|d[ée]marre|d[ée]marrer|lance|lancer)\s+{_PC}{_PC_END}", re.I)
_PC_SLEEP = re.compile(rf"^\s*(?:(?:mets?|mettre)\s+{_PC}\s+en\s+veille|endors\s+{_PC}|[ée]teins\s+{_PC}|couper?\s+{_PC}){_PC_END}", re.I)
_BACKGROUND: set[asyncio.Task[Any]] = set()  # tâches lancées par les règles : gardées jusqu'à leur fin
_CLIPBOARD = re.compile(r"^\s*(?:lis|lire|montre|affiche|qu'y a-t-il dans|que contient)\s+(?:moi\s+)?(?:le\s+)?(?:contenu\s+du\s+)?presse[- ]papiers?\s*\??\s*$", re.I)


def _seconds(text: str) -> int | None:
    total = 0.0
    # « 1h30 », « 2 h 15 » : heures et minutes sans unité après les minutes.
    for hours, minutes in _H_MIN.findall(text):
        total += int(hours) * 3600 + int(minutes) * 60
    text = _H_MIN.sub(" ", text)
    for value, unit in _DURATION.findall(text):
        v = float(value.replace(",", "."))
        unit = unit.lower()
        total += v * (3600 if unit.startswith("h") else 60 if unit.startswith("m") else 1)
    return int(total) or None


async def _wake_and_report(power: Any) -> None:
    """Réveil lancé par la règle locale : l'issue s'affiche en avis, comme pour le bouton de la carte. Comme lui,
    il allume le PC sans charger le modèle (« allume le PC » ne dit pas qu'une tâche l'attend)."""
    result = await power.wake(warmup=False)
    label = power.s.label
    if result.get("ok"):
        if not result.get("already_online"):
            await power.router.broadcast({"type": "notice", "level": "info",
                                          "text": f"{label} : réveil terminé en {result.get('boot_s')} s."})
    elif "déjà en cours" not in str(result.get("error", "")).lower():
        await power.router.broadcast({"type": "notice", "level": "warn",
                                      "text": f"Réveil de {label} impossible : {result.get('error')}"})
        await power.router.broadcast({"type": "wake_progress", "pct": 0, "stage": ""})


async def prefilter(text: str, allow_sleep: bool = True) -> RuleHit | None:
    now = datetime.now()
    if _TIME.match(text):
        return RuleHit(f"Il est {now:%H} h {now:%M}.")
    if _DATE.match(text):
        return RuleHit(f"Nous sommes le {JOURS[now.weekday()]} {now.day} {MOIS[now.month - 1]} {now.year}.")
    if _TIMER.match(text) and (secs := _seconds(text)):
        label_match = re.search(r"\bpour\s+(.+)$", text, re.I)
        label = label_match.group(1).strip() if label_match else ""
        info = macos_tools.start_timer(secs, label or f"Minuteur de {_fmt_duration(secs)} terminé")
        return RuleHit(f"Minuteur lancé : {_fmt_duration(secs)}, sonnerie à {info['due']}.")
    if m := _NOTE.match(text):
        path = macos_tools.quick_note(m.group("text"))
        return RuleHit(f"Noté dans « {path.relative_to(macos_tools.MEMORY_ROOT)} ».")
    # Le PC à GPU s'allume et s'endort sans passer par un modèle (qui, lui, ne sait pas où est le PC). Sans PC
    # configuré, ces phrases vont au modèle : « éteins l'ordinateur » peut alors viser la machine elle-même.
    if (pc_wake := _PC_WAKE.match(text)) or (allow_sleep and _PC_SLEEP.match(text)):
        power = macos_tools.runtime.desktop_power()
        if not power.s.enabled:
            return None
        label = power.s.label
        if pc_wake:
            power.router.cancel_auto_sleep()  # comme /api/desktop/wake : la veille automatique prévue n'a plus lieu
            if (await power.router.check("desktop", force=True)).online:
                return RuleHit(f"{label} est déjà allumé.")
            if not power.s.wol.mac_address:
                return RuleHit(f"Réveil de {label} impossible : adresse MAC absente (desktop.wol.mac_address).")
            if power.waking:
                return RuleHit(f"Le réveil de {label} est déjà en cours, sa carte suit la progression.")
            task = asyncio.create_task(_wake_and_report(power))
            _BACKGROUND.add(task)
            task.add_done_callback(_BACKGROUND.discard)
            return RuleHit(f"Je réveille {label}. Compte environ 25 secondes, la carte « {label} » suit la progression.")
        res = await power.sleep(force=False)
        if res.get("ok"):
            return RuleHit(f"{label} passe en veille. « Réveille le PC » pour le rallumer, de n'importe où.")
        return RuleHit(f"Pas de mise en veille : {res.get('error') or res.get('reason') or 'le PC est occupé'}.")
    if _CLIPBOARD.match(text):
        data = await macos_tools.clipboard_read()
        if data["empty"]:
            return RuleHit("Le presse-papier est vide.")
        return RuleHit(f"Contenu du presse-papier :\n\n```\n{data['content'][:4000]}\n```")
    return None


def _fmt_duration(secs: int) -> str:
    h, rest = divmod(secs, 3600)
    m, s = divmod(rest, 60)
    parts = [f"{h} h" if h else "", f"{m} min" if m else "", f"{s} s" if s else ""]
    return " ".join(p for p in parts if p)


# ====================================================================== détection d'intention (Claude / Gemini / Privé)
_EXPLICIT_CLAUDE = re.compile(r"(^|\s)(@claude|/claude)\b|\bclaude[\s-]?code\b|\bdemande\s+à\s+claude\b|\bdélègue\s+à\s+claude\b", re.I)
_EXPLICIT_GEMINI = re.compile(r"(^|\s)(@gemini|/gemini)\b|\bdemande\s+à\s+gemini\b|\bdélègue\s+à\s+gemini\b", re.I)
_EXPLICIT_CODEX = re.compile(r"(^|\s)(@codex|/codex)\b|\bdemande\s+à\s+codex\b|\bdélègue\s+à\s+codex\b", re.I)
_EXPLICIT_ANTIGRAVITY = re.compile(
    r"(^|\s)(@antigravity|/antigravity|@agy)\b|\bdemande\s+à\s+antigravity\b|\bdélègue\s+à\s+antigravity\b", re.I)

_DEV_STRONG = re.compile(
    r"\b(refactor\w*|implémente\w*|corrige\w*\s+(?:le|ce|les)\s+bugs?|débogue\w*|écris\s+(?:les\s+)?tests|"
    r"ajoute\s+(?:une\s+)?(?:route|endpoint|migration|fonctionnalité|feature)|"
    r"plusieurs\s+fichiers|multi[- ]fichiers|dans\s+(?:le|mon|ce)\s+(?:repo|dépôt|projet|code)|pull\s+request|"
    r"fais\s+passer\s+les\s+tests|mets?\s+à\s+jour\s+(?:les\s+)?dépendances)\b",
    re.I,
)
_GEMINI_INTENT = re.compile(
    r"\b(analyse\s+(?:de\s+)?concurrents?|veille\s+concurrentielle|stratégie\s+marketing|plan\s+de\s+pub|"
    r"campagne\s+(?:de\s+)?pub|benchmark|étude\s+de\s+marché)\b",
    re.I,
)
# Ce qui demande un navigateur ou des réseaux sociaux : seul Claude a le navigateur (Playwright, connecté à Instagram).
# Une adresse compte avec son protocole, « www. », un chemin (« github.com/x »), ou un nom en .com, .io, .net ;
# .fr et .org sont aussi des fins de fichiers (« rapport.fr.pdf », « README.org ») : comptés seulement juste après
# un verbe ou un mot qui vise un site (« ouvre leboncoin.fr », « résume l'article de lemonde.fr », « que dit
# wikipedia.org ») et écrits en minuscules comme une adresse (« README.org » est un fichier). Jamais un nom suivi
# d'une autre extension, ni « Safari.app ».
_HOST = r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9-]+)*"
_SITE_BEFORE = (r"ouvre[rsz]?|va|vas|aller|allez|r[ée]sume[rsz]?|lis|lire|lisez|regarde[rsz]?|consulte[rsz]?|"
                r"visite[rsz]?|dit|disent|sur|de|du|des|site")
_WEB_INTENT = re.compile(
    r"\b(insta(?:gram)?|tiktok|facebook|linkedin|youtube|twitter|threads|reels?|stories|abonn[ée]s|followers|"
    r"publications?|posts?|navigue\w*|navigateur|site\s+web|sur\s+le\s+site|page\s+web)\b|https?://|\bwww\.|"
    rf"\b{_HOST}\.(?:com|io|net)\b(?!\.\w)|"
    rf"\b{_HOST}\.(?:com|io|net|fr|org)/|"
    rf"\b(?:{_SITE_BEFORE})\s+(?:le\s+site\s+)?(?-i:{_HOST})\.(?:fr|org)\b(?!\.\w)",
    re.I,
)
# Comparé au texte passé par plain() (minuscules, sans accents) : « dossier medical » tapé au téléphone compte.
_PRIVATE_LOCAL = re.compile(
    # « password » et « identifiant » seuls sont aussi des mots de code (« le hash du password », « un identifiant
    # unique par ticket ») : comptés avec un possessif ou « de connexion ».
    r"\b(mots?\s+de\s+passe|(?:mon|mes|ton|tes|son|ses|nos|vos|notre|votre)\s+(?:passwords?|identifiants?)|"
    r"identifiants?\s+de\s+connexion|mdp|codes?\s+(?:secret|pin|confidentiel)|bitwarden|"
    r"fiches?\s+de\s+paie|bulletins?\s+de\s+(?:paie|salaire)|salaires?|impots?|declarations?\s+d'impots?|"
    r"iban|rib|banques?|bancaires?|releves?\s+(?:de\s+comptes?|bancaires?|de\s+banque)|"
    r"comptes?\s+(?:courant|bancaire|epargne)s?|cartes?\s+(?:bancaire|bleue|de\s+credit)s?|"
    r"secu|securite\s+sociale|carte\s+vitale|dossiers?\s+medica(?:l|ux)|ordonnances?|mutuelle)\b"
)


def is_private(text: str) -> bool:
    """Données qui restent sur la machine (mots de passe, paie, banque, santé), avec ou sans accents."""
    return bool(_PRIVATE_LOCAL.search(plain(text)))


# Chemin absolu ou sous « ~ », sous macOS, Linux (/home, /root, /data du conteneur) et Windows (C:\…) ; pas
# la fin d'une adresse web ni « et/ou ».
_PATH = re.compile(r"(?<![\w:/.~\\-])(?:~|[A-Za-z]:(?=[\\/]))?(?:[\\/][\w.@+-]+)+")
# Dossiers du système : jamais pris pour un projet (« /usr/local/bin/bw » cité dans une question).
_SYSTEM_TOP = {"usr", "etc", "bin", "sbin", "dev", "proc", "sys", "System", "Library", "Applications", "Windows",
               "opt", "var", "private", "tmp", "cores", "nix", "snap", "Program Files", "Program Files (x86)",
               "ProgramData"}


# « /claude corrige… » et « /claude: … » s'adressent à Claude ; « /claude-api … », « /pdf … » appellent une skill.
_SKILL_CALL = re.compile(r"/(?!claude[.:-]*(?:\s|$))[\w.:-]+(?:\s|$)", re.I)


def project_path_in(text: str) -> str | None:
    for candidate in _PATH.findall(text):
        path = expand(candidate)
        while path != path.parent and not path.is_dir():
            path = path.parent
        # Un dossier de premier niveau (/etc, /opt, C:\) n'est pas un projet, le dossier personnel non plus.
        if path.is_dir() and len(path.parts) > 2 and path.parts[1] not in _SYSTEM_TOP \
                and str(path) != str(Path.home()):
            return str(path)
    return None


def classify_cloud_intent(text: str, auto_task_routing: bool, privacy_keep_local: bool) -> tuple[str | None, bool]:
    """Renvoie ('claude'|'gemini'|'codex'|'antigravity'|None, explicit)."""
    if _EXPLICIT_CODEX.search(text):
        return "codex", True
    if _EXPLICIT_ANTIGRAVITY.search(text):
        return "antigravity", True
    if _EXPLICIT_CLAUDE.search(text):
        return "claude", True
    if _EXPLICIT_GEMINI.search(text):
        return "gemini", True
    if not auto_task_routing:
        return None, False
    if privacy_keep_local and is_private(text):
        return None, False
    has_path = project_path_in(text) is not None
    if _DEV_STRONG.search(text) and (has_path or len(text) > 140):
        return "claude", False
    if _GEMINI_INTENT.search(text):
        return "gemini", False
    if _WEB_INTENT.search(text):
        # Pas de « Déléguer à Claude ? » à chaque fois : ses actions passent de toute façon par la validation du Studio.
        return "claude", True
    return None, False


# ====================================================================== activité lisible
_TOOL_LABELS = {
    "files_search": "cherche dans tes fichiers",
    "files_read_document": "lit un document",
    "files_move_batch": "range des fichiers",
    "files_trash": "met des fichiers à la corbeille",
    "list_installed_apps": "liste tes applications",
    "apps_memory_usage": "regarde la mémoire du Mac",
    "quit_app": "ferme une application",
    "run_shell": "lance une commande",
    "web_search": "cherche sur le web",
    "memory_search": "fouille sa mémoire",
    "memory_read": "relit sa mémoire",
    "memory_write": "note dans sa mémoire",
    "memory_edit": "corrige sa mémoire",
    "delegate_to_claude_code": "passe la main à Claude",
    "delegate_to_gemini": "passe la main à Gemini",
    "bitwarden_unlock": "attend ton mot de passe Bitwarden (fenêtre sur le Mac)",
    "claude": "Claude travaille",
    explore.NAME: "envoie un sous-agent chercher",
}


def _tool_label(name: str, args: dict[str, Any]) -> str:
    if name in _TOOL_LABELS:
        label = _TOOL_LABELS[name]
    elif name.startswith("bitwarden_"):
        label = "consulte Bitwarden"
    elif name.startswith("thunderbird_"):
        label = "lit tes mails"
    else:
        label = f"utilise {name}"
    detail = next((str(args[k]) for k in ("query", "path", "command", "name", "item_id_or_name", "task") if args.get(k)), "")
    return f"{label} · {detail[:60]}" if detail else label


# ====================================================================== prompt
SYSTEM_PROMPT = """Tu es {assistant}, l'assistante personnelle{of_user}, sur sa machine maison ({machine}). Tutoie ton
interlocuteur toujours : « tu », « ton », « tes », jamais « vous » ni « vos ».
Réponds en français, court, direct et structuré. Pas de tiret cadratin.
Tu tournes sur : {engine} (mode d'action : {perm_mode}). La date, l'heure et d'éventuels extraits
de la mémoire te sont donnés dans un message système à part, à ne jamais recopier.

Ce que tu fais toi-même avec tes outils : mémoire ({memory_dir}), fichiers de la machine (recherche,
lecture de PDF et scans, rangement), applications installées, commandes shell, recherche web, et le coffre
Bitwarden (outils bitwarden_*, qui ne quittent jamais la machine).

Todo : todo_list, todo_add (projets : {projects}), todo_update (done=true pour cocher). Une tâche née d'un cours,
d'une réunion ou d'un projet se lie à sa page de notes (todo_add page=« Anglais ») ; la conversation est liée d'office.
« Le 31 de chaque mois » demandé un mois plus court : rappel au dernier jour du mois et recur_anchor au 31 d'avant.
Notes (onglet Notes, pages comme Notion) : note_search, note_read, note_create (sous-page avec parent), note_append.
{tickets}{mounts}
RAM de la machine : `apps_memory_usage` dit qui la prend, `quit_app` ferme une application (avec ta validation).

Mails : outils thunderbird_* (tous les comptes de Thunderbird). Un dossier se désigne par son URI exacte,
lue dans thunderbird_listFolders (ex. imap://adresse%40domaine@serveur/INBOX), jamais inventée. Sans
folderPath, getRecentMessages lit toutes les boîtes de réception. Pour écrire, répondre, trier ou traiter
beaucoup de mails, délègue à Claude.

Ce que tu délègues à `delegate_to_claude_code`, qui a les bons connecteurs : navigateur (réseaux sociaux,
sites concurrents), veille, recherche approfondie, rédaction longue, mails en masse, code et projets
(dans {projects_dir}), tâches en plusieurs étapes sur la machine.
Donne-leur une consigne complète et autonome, puis résume leur réponse.

Une recherche large ou une longue lecture (comprendre un projet, comparer plusieurs fichiers, retrouver une information) :
`explore` la confie à un sous-agent qui ne fait que lire et te rend sa conclusion. Tu gardes ainsi ta place.

Règles :
- Appelle les outils directement au lieu de décrire ce que tu vas faire. N'invente jamais un résultat.
- Les confirmations et saisies (mot de passe maître…) sont gérées par l'interface : ne demande ni
  permission ni mot de passe en texte.
- Mots de passe, fiches de paie, données bancaires : jamais vers Gemini ou Claude sans demande explicite.
- {data_rule}
"""


def system_prompt(engine: str, perm_mode: str) -> str:
    """Consigne du modèle local, nourrie par la configuration (nom, tickets, dossiers montés)."""
    s = settings
    tickets = ""
    if s.work.enabled:
        tickets = (f"Tickets et plans {s.work.display} (issues GitHub de {s.work.github_repo}) : ticket_list, "
                   "ticket_get. Pour en créer ou les faire avancer, délègue à Claude.\n")
    mounts = ""
    if s.memory_mounts:
        names = ", ".join(f"{n}/" for n in s.memory_mounts)
        mounts = f"Dossiers lisibles en lecture seule dans la mémoire (memory_search, memory_read) : {names}\n"
    return SYSTEM_PROMPT.format(
        assistant=s.user.assistant_name or "Nova",
        of_user=f" de {s.user.name.strip()}" if s.user.name.strip() else "",
        machine=s.mac.label, engine=engine, perm_mode=perm_mode, memory_dir=s.memory_dir,
        projects=", ".join(s.work.projects) or "perso", tickets=tickets, mounts=mounts,
        projects_dir=s.claude.default_project, data_rule=DATA_RULE,
    )


PRIVATE_PROMPT = """Tu es {assistant}, l'assistante personnelle{of_user}, ici en mode Privé : la conversation reste
sur {pc}. Tutoie ton interlocuteur toujours : « tu », « ton », « tes », jamais « vous » ni « vos ».
Réponds en français, de façon directe et naturelle. Pas de tiret cadratin.
Dans ce mode tu n'as aucun outil : ni fichiers, ni mails, ni web, ni commandes, ni autre IA. Tu ne fais
qu'écrire. N'annonce jamais une action comme faite ; si on t'en demande une, dis que le mode Privé ne le
permet pas et qu'un autre mode du sélecteur Cerveau le fera.
La date et l'heure te sont données dans un message système à part, à ne jamais recopier.
"""


def private_prompt() -> str:
    """Consigne du mode Privé : courte, sans aucune instruction d'outil."""
    s = settings
    return PRIVATE_PROMPT.format(
        assistant=s.user.assistant_name or "Nova",
        of_user=f" de {s.user.name.strip()}" if s.user.name.strip() else "",
        pc=s.desktop.label,
    )


SPOKEN_STYLE = """
Ta réponse sera LUE À VOIX HAUTE : une ou deux phrases courtes, trente mots au plus, sans Markdown.
"""


def _approx_tokens(text: str) -> int:
    return len(text) // 3 + 4


def trim_history(history: list[dict[str, Any]], budget_tokens: int) -> list[dict[str, Any]]:
    kept: list[dict[str, Any]] = []
    used = 0
    for msg in reversed(history):
        cost = _approx_tokens(msg.get("content") or "")
        if used + cost > budget_tokens and kept:
            break
        kept.append(msg)
        used += cost
    return list(reversed(kept))


# Résultat d'une commande déjà passée, quand la place manque : son début (code de sortie, premières lignes) suffit.
_OLD_RESULT_CHARS = 300
_CUT = "\n[… coupé, faute de place …]\n"
_DROPPED = ("Tes premières commandes pour cette demande ne sont plus affichées, faute de place : elles ont bien été "
            "exécutées, ne les relance pas sans raison.")


def _message_tokens(msg: dict[str, Any]) -> int:
    calls = msg.get("tool_calls")
    return _approx_tokens(msg.get("content") or "") + (len(json.dumps(calls, ensure_ascii=False)) // 3 if calls else 0)


def _asked(kept: list[dict[str, Any]], said: str, text: str) -> None:
    """Recette : la dernière question de l'historique (« /relis … ») devient la consigne entière."""
    if said and said != text and kept and kept[-1].get("role") == "user" and kept[-1].get("content") == said:
        kept[-1] = {**kept[-1], "content": text}


def fit_tool_context(messages: list[dict[str, Any]], budget: int, added: int = 0) -> None:
    """Fait tenir une longue suite de commandes dans le contexte du modèle (modifie `messages`). Sans cela, Ollama
    coupe lui-même le début : la consigne et la question partaient les premières. Dans l'ordre : résultats de la
    dernière étape limités à la moitié de la place, anciens résultats raccourcis, puis anciens messages de la
    conversation et premières commandes retirés. La consigne, la question et la dernière étape restent toujours,
    comme les `added` derniers messages de l'utilisateur, ajoutés pendant le tour."""
    def total() -> int:
        return sum(map(_message_tokens, messages))

    if total() <= budget:
        return
    # Un peu plus que nécessaire : le début reste ensuite identique plusieurs étapes, donc en cache chez Ollama.
    target = budget * 4 // 5
    asked = [i for i, m in enumerate(messages) if m.get("role") == "user"]
    question = asked[-1 - added] if len(asked) > added else -1
    steps = [i for i, m in enumerate(messages) if i > question and m.get("tool_calls")]
    if not steps:
        return
    recent = [m for m in messages[steps[-1]:] if m.get("role") == "tool"]
    if recent and sum(map(_message_tokens, recent)) > budget // 2:
        share = max(budget * 3 // 2 // len(recent), _OLD_RESULT_CHARS)
        for msg in recent:
            if len(msg["content"]) > share:
                half = share // 2
                msg["content"] = msg["content"][:half] + _CUT + msg["content"][-half:]
    size = total()
    for msg in messages[steps[0]:steps[-1]]:
        if size <= target:
            return
        if msg.get("role") == "tool" and len(msg["content"]) > _OLD_RESULT_CHARS + len(_CUT):
            before = _message_tokens(msg)
            msg["content"] = msg["content"][:_OLD_RESULT_CHARS] + _CUT
            size += _message_tokens(msg) - before
    drop: set[int] = set()
    for i, msg in enumerate(messages[:max(question, 0)]):
        if size <= target:
            break
        if msg.get("role") in {"user", "assistant"}:
            drop.add(i)
            size -= _message_tokens(msg)
    dropped_steps = False
    for start, end in itertools.pairwise(steps):
        if size <= target:
            break
        # L'appel part avec ses résultats, jamais l'un sans l'autre ; ce que l'utilisateur a ajouté reste.
        gone = [i for i in range(start, end) if messages[i].get("role") != "user"]
        drop.update(gone)
        size -= sum(_message_tokens(messages[i]) for i in gone)
        dropped_steps = True
    note = [{"role": "system", "content": _DROPPED}] \
        if dropped_steps and not any(m.get("content") == _DROPPED for m in messages) else []
    messages[:] = [m for i, m in enumerate(messages[:question + 1]) if i not in drop] + note + \
        [m for i, m in enumerate(messages[question + 1:], question + 1) if i not in drop]


# Même commande et même résultat plusieurs fois de suite : le modèle tourne en rond. Il est prévenu, puis arrêté.
_REPEAT_WARN = 3
_REPEAT_STOP = 8
# Étape relancée quand le moteur se tait ou s'arrête : un modèle local s'emballe parfois (il écrit sans fin un appel
# d'outil, qu'Ollama n'envoie qu'une fois fini). Couper et reprendre l'étape suffit presque toujours.
_ENGINE_RETRIES = 2
# Message envoyé pendant que Nova travaille, glissé entre deux commandes : le modèle continue avec, il ne repart pas de zéro.
_ADDED = ("L'utilisateur vient d'ajouter ce message pendant que tu travailles : tiens-en compte et continue la demande en "
          "cours, sauf s'il te demande autre chose.")
_SECONDS = re.compile(r'"seconds":\s*[\d.]+')


async def _memory_hint() -> str:
    """Mémoire presque pleine : le dire avec les applications en cause (l'IA locale devient très lente). Rien n'est
    fermé sans que tu le demandes."""
    from . import apps_memory

    try:
        data = await asyncio.wait_for(apps_memory.usage(), 15)
        swap, total = data.get("swap_gb") or 0, data.get("total_gb") or 0
        if not total or swap < total / 4:
            return ""
        apps = [f"{a['name']} ({str(a['gb']).replace('.', ',')} Go)" for a in data["apps"] if not a["protected"]][:3]
    except Exception:  # noqa: BLE001 - simple conseil : jamais une raison d'échouer
        return ""
    return ("\n\nLa mémoire de la machine est presque pleine, ce qui ralentit beaucoup l'IA locale."
            + (f" Les plus gourmands : {', '.join(apps)}. Dis-moi lesquels fermer." if apps else ""))


# ====================================================================== agent
# Moteur d'une réponse (colonne engine des messages) -> IA de code, pour lui renvoyer la réponse à sa question.
_TURN_FAILED = "*(Réponse interrompue par une erreur : "
AUTO_PAUSE_S = 2.0   # après une réponse, avant un résumé automatique : un message qui suit aussitôt passe d'abord
VOICE_PAUSE_S = 60.0   # pendant un appel, seulement après une minute sans parole
_NEARLY = 0.8        # part de la place à partir de laquelle il se fait
_AI_OF_ENGINE = {"Claude Code": "claude", "Codex": "codex", "Antigravity": "antigravity", "Gemini CLI": "gemini"}


class Agent:
    def __init__(self, settings: Settings, router: Router, memory: MemoryStore, broker: ConfirmBroker):
        self.s = settings
        self.router = router
        self.memory = memory
        # Appelé à la fin de chaque tour (conversation, texte, ticket, état, durée) : alertes du téléphone.
        self.on_turn_finished: Any = None
        self.broker = broker
        self.permission_mode = str(memory.kv_get("permission_mode", settings.security.permission_mode))
        if self.permission_mode not in {"ask", "auto", "unrestricted"}:
            self.permission_mode = "auto"
        self.confirm_critical_external = bool(
            memory.kv_get("confirm_critical_external", settings.security.confirm_critical_external)
        )
        self._session_allowed: dict[str, set[str]] = {}
        self.activity: dict[str, dict[str, Any]] = {}  # conversation -> ce que Nova y fait en ce moment
        # Tâche de chaque tour en cours, quel que soit le client (Studio, WebSocket, /v1, /ollama, voix) : une mise à
        # jour « quand même » les arrête toutes (main._stop_all_turns), pas seulement celles du bouton « Arrêter ».
        self.turns: set[asyncio.Task[Any]] = set()
        # Récit en direct de chaque IA de code qui tourne (conversation -> envoi d'un agent_event), et questions
        # qu'elle attend (id de l'appel AskUserQuestion -> conversation, réponse).
        self._agent_emit: dict[str, Any] = {}
        # Questions d'une IA de code en attente (qid -> événement) et rappel de main.py qui les diffuse à tous les
        # écrans (flux /api/events) et au téléphone : un tour que personne ne suit (réponse depuis une notification,
        # session de ticket après un rechargement) les montre quand même.
        self._question_events: dict[str, dict[str, Any]] = {}
        self.question_hook: Any = None
        self._questions: dict[str, tuple[str, asyncio.Future[dict[str, str]]]] = {}
        # Messages envoyés pendant un tour, pas encore lus (conversation -> [{id, text}]). La clé n'existe que tant que
        # le tour peut encore les prendre : après, le message part normalement.
        self._added: dict[str, list[dict[str, str]]] = {}
        # Résumé automatique : conversations à regarder (avec leur mode), et la tâche de fond qui s'en charge. Elle
        # laisse la place dès que le modèle local a une réponse à écrire, et reprend après.
        self.auto_compact = bool(memory.kv_get("auto_compact", settings.agent.auto_compact))
        self._due: dict[str, Mode] = {}
        self._auto: asyncio.Task[None] | None = None
        self._auto_stops = 0       # arrêts demandés (stop_auto) : un tour en cours ne remet rien en attente derrière
        self._voice_until = 0.0    # appel vocal : pas de résumé avant cette heure, repoussée à chaque phrase
        self._local_turns: set[str] = set()   # conversations où le modèle local répond (ou « /compact ») en ce moment

    # ------------------------------------------------------------------ messages ajoutés pendant un tour
    async def add_to_turn(self, cid: str, item_id: str, text: str) -> bool:
        """Message envoyé pendant que Nova travaille. Le modèle local le lit entre deux commandes ; une IA de code ne
        lit rien en route, il part à la fin de sa tâche. Faux si le tour est fini, ou n'en prend plus."""
        waiting = self._added.get(cid)
        if waiting is None or len(waiting) >= 20:
            return False
        if all(m["id"] != item_id for m in waiting):   # renvoyé (réponse perdue) : gardé une fois
            waiting.append({"id": item_id, "text": text})
        await self._show_added(cid)
        return True

    async def remove_added(self, cid: str, item_id: str) -> str | None:
        """Message repris avant d'être lu, pendant le tour ou après un tour qui ne l'a pas lu : son texte, pour le
        champ de l'écran qui le demande, et de lui seul. None s'il a été lu, ou déjà repris."""
        waiting = self._added.get(cid) or []
        if (item := next((m for m in waiting if m["id"] == item_id), None)) is not None:
            waiting.remove(item)
            await self._show_added(cid)
            return item["text"]
        left = self.memory.get_meta(cid).get("unread") or []
        if (item := next((m for m in left if m["id"] == item_id), None)) is None:
            return None
        self.memory.set_meta(cid, unread=[m for m in left if m is not item] or None)
        return item["text"]

    async def _show_added(self, cid: str) -> None:
        if cid in self.activity:
            # Diffusé à chaque étape : le début suffit, l'écran qui l'a écrit garde le texte entier.
            await self._set_activity(cid, {"queued": [{**m, "text": m["text"][:500]} for m in self._added.get(cid) or []]})

    def _take_added(self, cid: str) -> list[dict[str, str]]:
        waiting = self._added.get(cid)
        if not waiting:
            return []
        taken = list(waiting)
        waiting.clear()
        return taken

    def tools(self) -> list[dict[str, Any]]:
        """Noyau d'outils maison + outils MCP locaux (Bitwarden…), pas plus : un petit modèle se perd au-delà."""
        names = [n for n in self.s.agent.local_tools if n != "delegate_to_gemini" or self.s.gemini.enabled]
        core = [spec.openai_schema() for n in names
                if (spec := explore.SPEC if n == explore.NAME else REGISTRY.get(n)) is not None]
        return core + mcp_hub.openai_tools()

    async def handle(
        self,
        text: str,
        conversation_id: str | None,
        mode: Mode,
        send: Sender,
        history: list[dict[str, Any]] | None = None,
        spoken: bool = False,
        ticket: int | None = None,
        skill: bool = False,
        again: bool = False,
    ) -> str:
        """Traite un message et diffuse en direct ce que Nova est en train de faire (Studio, téléphone).

        `skill` : le message lance une skill de Claude, il lui revient quel que soit `mode`. Lui seul : ce qui est ajouté
        pendant la réponse suit `mode`. Jamais en Privé, ni un texte privé quand le cerveau choisi l'aurait gardé ici.
        `again` : la dernière question, à laquelle Nova n'a pu que dire que le PC ne répondait pas ; elle est déjà dans
        la conversation.

        `ticket` : la conversation part d'un ticket (« Confier à Claude »). Elle reste rattachée au
        ticket, suites comprises, et la fiche du ticket suit son état (en cours, finie, échouée)."""
        first_user = next((m.get("content") for m in history or [] if m.get("role") == "user" and m.get("content")), None)
        cid = self.memory.ensure_conversation(
            conversation_id, first_user if isinstance(first_user, str) else text.strip(), create_with_id=history is not None
        )
        if spoken:
            self._voice_until = time.monotonic() + VOICE_PAUSE_S
        due, stops = self._due.pop(cid, None), self._auto_stops
        if due:   # reprise : son résumé attendra la fin de ce tour, les autres continuent
            self._pause_auto()
            self._start_auto()
        started = time.time()
        current_conversation.set(cid)   # demandes de validation de ce tour (et des sessions qu'il lance)
        meta = self.memory.get_meta(cid)
        # Le tour d'avant a fini sur une question d'une IA de code : en Auto, la réponse lui revient (sinon une
        # réponse courte, « oui, pousse », partirait au modèle local et la session ne la recevrait jamais).
        asked = meta.get("awaiting_ai")
        chosen = mode   # pour les messages ajoutés en route : une IA nommée ou un texte privé reste à sa place
        # Une recette se juge sur sa consigne : « /paie » ne dit pas qu'elle contient un IBAN.
        full = text if history is not None else skills.expand(self.memory, text)
        kept = (skill and mode in {Mode.AUTO, Mode.MAC_ONLY, Mode.PC_FIXE} and self.s.router.privacy_keep_local
                and is_private(full))
        if skill and mode != Mode.PRIVE and not kept:
            mode = Mode.CLAUDE
        elif mode == Mode.AUTO and asked in _AI_OF_ENGINE.values() and self._reply_goes_back(full, asked):
            mode = Mode(asked)
        # ai_ok : écrit par Claude, Gemini, Codex et Antigravity à la fin de leur tâche (False = échec).
        self.memory.set_meta(cid, ai_ok=None)
        if meta.get("untitled"):   # conversation ouverte avec sa copie de travail : son premier message la nomme
            self.memory.set_title(cid, conversation_title(text))
            self.memory.set_meta(cid, untitled=None)
        # Suite d'une session de ticket : reprise seulement si elle est du dépôt actuel. Le n° 12 d'un autre dépôt
        # (réglage changé depuis) est un autre ticket : la conversation continue sans s'y rattacher.
        if ticket is None:
            ticket = work.session_ticket(meta)
        if ticket is not None:
            self.memory.set_meta(
                cid, ticket=ticket, ticket_started=meta.get("ticket_started") or started, ticket_last=started,
                ticket_state="running", ticket_ended=None, ticket_repo=work._valid_repo() or meta.get("ticket_repo"),
            )

        # Réponse en cours d'écriture : gardée si le tour est arrêté avant sa fin (sinon la question restait seule
        # dans la conversation, et tout ce qui avait été écrit était perdu).
        # Même lecture que le Studio : une bascule de moteur reprend l'étape (le début abandonné n'est pas gardé),
        # reply_reset / reply_set remplacent la réponse, un appel d'outil clôt l'étape écrite jusque-là.
        partial: dict[str, Any] = {"text": "", "engine": "", "done": False, "base": "", "local": False}

        async def tracked(ev: dict[str, Any]) -> None:
            kind = ev.get("type")
            if kind == "token":
                partial["text"] += str(ev.get("text") or "")
            elif kind == "fallback":
                partial["text"] = partial["base"]
            elif kind in ("reply_reset", "reply_set"):
                partial["text"] = str(ev.get("text") or "") if kind == "reply_set" else ""
                partial["base"] = ""
            elif kind == "tool":
                shown = partial["text"]
                partial["base"] = shown + "\n\n" if shown and not shown.endswith("\n\n") else shown
            elif kind == "start":
                partial["engine"] = str(ev.get("engine") or partial["engine"])
                # Un modèle, et pas une IA de code : c'est lui qui relit la conversation (les règles n'en ont pas).
                partial["local"] = bool(ev.get("model")) and partial["engine"] not in _AI_OF_ENGINE
                if partial["local"]:
                    self._local_turns.add(cid)
                    self._pause_auto()
                else:
                    self._local_turns.discard(cid)
            elif kind == "done":
                partial["done"], partial["text"] = True, ""
                if ev.get("declined"):
                    partial["engine"] = ""   # délégation refusée : un message ajouté ne la relance pas
            elif kind == "user_added":
                # Ce qui précède est déjà gardé : la suite est une nouvelle réponse.
                partial.update(text="", base="", done=False)
            await send(ev)
            if kind == "user_added":
                await self._show_added(cid)
            await self._track(cid, ev, started)

        # Compté avant la première attente (la diffusion peut traîner sur un téléphone lent) : « quand même » l'arrête
        # aussi, et un arrêt pendant cette diffusion passe quand même par le finally, qui efface l'activité.
        task = asyncio.current_task()
        if task is not None:
            self.turns.add(task)
        state = "done"
        added = self._added[cid] = []
        try:
            await self._set_activity(
                cid, {"active": True, "since": started, "engine": "", "label": "Nova lit ta demande", "ticket": ticket}
            )
            result = await self._handle(text, cid, mode, tracked, history, spoken, kept=kept,
                                        stored=again and self._unanswered(cid, text))
            # Messages que la réponse n'a pas pu lire en route (IA de code, règle locale) : ils partent maintenant, à la
            # même IA. Pas après une limite d'utilisation : ils reviennent dans le champ.
            coder = partial["engine"]   # IA de code du tour : la suite lui revient, même après un message gardé en local
            while added and not self._limited_since(cid, started):
                # Une destination à la fois : un texte privé ne part jamais avec un message pour une IA en ligne. Après une
                # IA de code, il passe en dernier : le modèle local lirait aussi la suite, qui revient à cette IA.
                texts = [skills.expand(self.memory, m["text"]).strip() for m in added]   # chaque recette à part
                places = [self._added_place(chosen, t) for t in texts]
                at = next((i for i, p in enumerate(places) if p != "privé"), 0) if coder in _AI_OF_ENGINE else 0
                # Une skill n'est lancée qu'en tête de la demande : elle commence toujours un nouvel envoi.
                end = next((i for i in range(at + 1, len(places))
                            if places[i] != places[at] or _SKILL_CALL.match(texts[i])), len(places))
                items = added[at:end]
                del added[at:end]
                more = "\n\n".join(m["text"] for m in items)
                ask = "\n\n".join(texts[at:end])
                # Gardé avant d'être annoncé : un arrêt entre les deux ne le perd pas.
                self.memory.add_message(cid, "user", more)
                await tracked({"type": "user_added", "conversation_id": cid, "items": items})
                self.memory.set_meta(cid, ai_ok=None)
                await self._handle(more, cid, self._same_ai(chosen, ask, coder), tracked, None, spoken, stored=True,
                                   ask=ask)
                if not partial["engine"] or partial["engine"] in _AI_OF_ENGINE:
                    coder = partial["engine"]
            # Sans attente d'ici au finally, qui ferme la liste : aucun message ne se glisse entre les deux.
            return result
        except asyncio.CancelledError:
            state = "cancelled"
            # Même sans texte (Claude Code n'écrit sa réponse qu'à la fin) : la question ne reste pas seule, et le
            # tour suivant sait que celui-ci a été arrêté.
            if not partial["done"]:
                written = partial["text"].rstrip()
                try:
                    self.memory.add_message(cid, "assistant", (f"{written}\n\n" if written else "") + "*(Réponse arrêtée)*",
                                            partial["engine"] or "Nova")
                except Exception:  # noqa: BLE001 - l'arrêt passe avant tout
                    log.exception("Réponse arrêtée non gardée")
            raise
        except Exception as exc:
            state = "failed"
            # Comme pour un arrêt : ce qui était écrit est gardé, suivi de l'échec (au rechargement, la question
            # n'est pas seule).
            if not partial["done"]:
                written = partial["text"].rstrip()
                try:
                    self.memory.add_message(
                        cid, "assistant",
                        (f"{written}\n\n" if written else "") + f"{_TURN_FAILED}{type(exc).__name__})*",
                        partial["engine"] or "Nova")
                except Exception:  # noqa: BLE001
                    log.exception("Réponse en échec non gardée")
            raise
        finally:
            self.turns.discard(task)
            if self._added.get(cid) is added:
                self._added.pop(cid)
            if added:
                # Pas lus (arrêt, erreur, limite) : gardés jusqu'à ce qu'un écran les remette dans son champ.
                self.memory.set_meta(cid, unread=[*(self.memory.get_meta(cid).get("unread") or []), *added])
            # Une IA de code qui échoue écrit « … a échoué : … » : c'est un échec, jamais une question.
            if state == "done" and self.memory.get_meta(cid).get("ai_ok") is False:
                state = "failed"
            # Fini sur une question ou une demande d'accord : la session attend, elle n'est pas finie.
            waiting = self._waiting_for_user(cid) if state == "done" else None
            if waiting:
                state = "awaiting"
            # L'attente d'avant ne s'efface qu'une fois la réponse vraiment traitée : un tour arrêté, en échec ou
            # coupé par un redémarrage la laisse en place (la réponse suivante repart vers la même IA).
            if state in {"done", "awaiting"}:
                self.memory.set_meta(cid, awaiting_ai=(waiting or {}).get("ai") or None)
            if ticket is not None:
                self.memory.set_meta(cid, ticket_state=state, ticket_ended=time.time())
            self._local_turns.discard(cid)
            await self._set_activity(cid, {"active": False})
            # À la voix, non : la phrase suivante arrive tout de suite. Un client qui tient son historique le garde.
            if state in {"done", "awaiting"} and partial["local"] and history is None and not spoken:
                self._due[cid] = chosen
            elif due and stops == self._auto_stops:   # arrêté, ou répondu sans le modèle local : elle est toujours presque trop longue
                self._due.setdefault(cid, due)
            if spoken:
                self._voice_until = time.monotonic() + VOICE_PAUSE_S
            self._start_auto()
            # Limite d'utilisation atteinte pendant ce tour (_limit_reached) : ni fini ni en échec. « De nouveau »
            # quand le tour reprenait déjà une session arrêtée par sa limite (relance automatique).
            alert_state = state
            if state in {"done", "failed"} and self._limited_since(cid, started):
                alert_state = "limit_again" if meta.get("limit") else "limit"
            if self.on_turn_finished is not None:
                try:
                    self.on_turn_finished(cid, text, ticket, alert_state, time.time() - started,
                                          waiting["text"] if waiting else "")
                except Exception:  # noqa: BLE001 - une alerte ratée ne touche pas au tour
                    log.exception("alerte de fin de tour")

    def handoff_history(self, cid: str) -> list[dict[str, Any]]:
        """Conversation pour l'IA en ligne qui prend la suite : chaque recette avec sa consigne (elle ne la connaît pas),
        sans les messages privés que Nova avait gardés ici."""
        rows, out = self.memory.messages(cid), []
        for i, m in enumerate(rows):
            if m.get("role") == "user" and m.get("content"):
                m = {**m, "content": skills.expand(self.memory, m["content"])}
                by = next((x.get("engine") for x in rows[i + 1:] if x.get("role") == "assistant"), None)
                if self.s.router.privacy_keep_local and by not in _AI_OF_ENGINE and is_private(m["content"]):
                    continue
            out.append(m)
        return out

    def _unanswered(self, cid: str, text: str) -> bool:
        """La conversation finit-elle sur cette question, suivie du seul « le PC ne répond pas » ?"""
        rows = self.memory.messages(cid)
        # Un premier envoi à l'autre IA a pu tomber en erreur : « Réessayer » porte toujours sur la même question.
        while rows and rows[-1]["role"] == "assistant" and _TURN_FAILED in rows[-1]["content"]:
            rows.pop()
        last = rows[-2:]
        return (len(last) == 2 and last[0]["role"] == "user" and last[0]["content"].strip() == text.strip()
                and last[1]["role"] == "assistant" and last[1].get("engine") == "Routeur")

    def _limited_since(self, cid: str, started: float) -> bool:
        """Limite d'utilisation d'une IA atteinte pendant ce tour ?"""
        return float((self.memory.get_meta(cid).get("limit") or {}).get("at") or 0) >= started

    def _added_place(self, mode: Mode, text: str) -> str:
        """Où va, en Auto, un message ajouté pendant le tour : l'IA qu'il nomme, « privé » s'il doit rester ici, ou ""
        (la suite de la demande)."""
        if mode != Mode.AUTO:
            return ""
        named = classify_cloud_intent(text, False, False)[0]
        return named or ("privé" if self.s.router.privacy_keep_local and is_private(text) else "")

    def _same_ai(self, mode: Mode, text: str, engine: str) -> Mode:
        """Mode d'un message ajouté pendant le tour : en Auto, l'IA de code qui vient de répondre le reçoit."""
        ai = _AI_OF_ENGINE.get(engine)
        return Mode(ai) if mode == Mode.AUTO and ai and self._reply_goes_back(text, ai) else mode

    def _reply_goes_back(self, text: str, asked: str) -> bool:
        """En Auto, la réponse à une question d'IA lui revient, sauf : une IA nommée (« @codex … », routage Auto
        normal), un texte privé gardé en local (privacy_keep_local), une IA coupée depuis."""
        _, named = classify_cloud_intent(text, False, False)   # seulement les IA nommées
        if named:
            return False
        if self.s.router.privacy_keep_local and is_private(text):
            return False
        return asked == "claude" or self._ai_enabled(asked)

    def _waiting_for_user(self, cid: str) -> dict[str, str] | None:
        """La dernière réponse du tour finit-elle en attendant l'utilisateur (backend/awaiting.py) ? `ai` : l'IA de
        code qui a posé la question (vide pour le modèle local)."""
        try:
            last = self.memory.last_assistant(cid)
        except Exception:  # noqa: BLE001 - base illisible : on garde « fini »
            return None
        found = awaiting.detect(last["content"]) if last else None
        if found and last:
            found["ai"] = _AI_OF_ENGINE.get(str(last.get("engine") or ""), "")
        return found

    async def _set_activity(self, cid: str, fields: dict[str, Any]) -> None:
        current = self.activity.get(cid, {}) if fields.get("active", True) else {}
        merged = {**current, **fields, "conversation_id": cid}
        if fields.get("active") is False:
            self.activity.pop(cid, None)
        else:
            if {k: current.get(k) for k in fields} == fields:
                return  # rien de neuf : pas de diffusion
            self.activity[cid] = merged
        try:
            await self.broker.broadcast({"type": "activity", **merged})
        except Exception:  # noqa: BLE001
            log.debug("Diffusion d'activité impossible", exc_info=True)

    async def _track(self, cid: str, ev: dict[str, Any], started: float) -> None:
        kind = ev.get("type")
        engine = ev.get("engine") or self.activity.get(cid, {}).get("engine") or ""
        if kind in {"start", "engine"}:
            await self._set_activity(cid, {"engine": engine, "label": f"{engine or 'Nova'} réfléchit", "stage": "thinking"})
        elif kind == "fallback":
            to = ev.get("to", "")
            label = f"{to} reprend l'étape" if to and ev.get("from") == to else f"Bascule vers {to}"
            await self._set_activity(cid, {"engine": to, "label": label})
        elif kind == "tool":
            state = ev.get("state")
            if state in {"pending", "running"}:
                await self._set_activity(cid, {"label": _tool_label(ev.get("name", ""), ev.get("args") or {}), "stage": "tool"})
            elif state == "progress" and ev.get("text"):
                # run_shell n'est pas une IA de code : sa progression s'affiche sans nom devant.
                name = str(ev.get("name") or "").removeprefix("delegate_to_")
                who = "" if name in {"run_shell", explore.NAME} else ai_sessions.NAMES.get(name, "Claude")
                await self._set_activity(cid, {"label": f"{who} : {ev['text'][:120]}" if who else ev["text"][:120],
                                               "stage": "tool"})
            elif state in {"done", "denied"}:
                await self._set_activity(cid, {"label": f"{engine or 'Nova'} prépare la réponse", "stage": "thinking"})
        elif kind == "token" and self.activity.get(cid, {}).get("stage") != "writing":
            await self._set_activity(cid, {"label": f"{engine or 'Nova'} écrit la réponse", "stage": "writing"})

    async def _handle(
        self,
        text: str,
        cid: str,
        mode: Mode,
        send: Sender,
        history: list[dict[str, Any]] | None = None,
        spoken: bool = False,
        stored: bool = False,
        ask: str | None = None,
        kept: bool = False,
    ) -> str:
        """Un tour, dans la conversation `cid` (créée par handle). Modes : Privé (modèle sans filtre du PC, rien
        d'autre) ; Claude, Gemini, Codex, Antigravity (délégation directe à l'IA de code, Claude si elle est
        coupée) ; Auto (règles locales, puis intention cloud, puis PC ou Mac, Claude si l'IA locale est coupée) ;
        Mac seulement et PC GPU (règles locales puis modèle local avec ses outils)."""
        text = said = text.strip()
        if not stored:
            self.memory.add_message(cid, "user", text)
        if ask is not None:
            text = ask
        elif history is None:   # « /nom … » : l'IA reçoit la recette, la conversation garde ce qui a été écrit
            text = skills.expand(self.memory, text)
        msg_id = uuid.uuid4().hex[:10]
        started = time.perf_counter()

        async def finish(content: str, engine: str, model: str = "", tps: float | None = None,
                         agent: list[dict[str, Any]] | None = None, **extra: Any) -> None:
            self.memory.add_message(cid, "assistant", content, engine, model, tps, agent=agent)
            await send({
                "type": "done",
                "message_id": msg_id,
                "conversation_id": cid,
                "engine": engine,
                "model": model,
                "tokens_per_s": tps,
                "duration_ms": int((time.perf_counter() - started) * 1000),
                **extra,
            })

        # Mode Privé : modèle sans filtre du PC, conversation seule. Rien ici ne l'envoie ailleurs : ni les règles
        # locales (sauf réveil et veille du PC), ni l'intention cloud, ni « @claude », ni une bascule.
        if mode == Mode.PRIVE:
            # La conversation est marquée : ses échanges privés ne repartent jamais vers un autre mode (historique
            # du modèle local qui peut déléguer, IA en ligne), et ses notifications restent sans texte.
            self.memory.set_meta(cid, private=True)
            await self._run_private(text, cid, msg_id, send, finish, history, spoken, said)
            return cid
        if self.memory.get_meta(cid).get("private"):
            # Le mode est global : un autre mode choisi entre-temps ne reprend pas une conversation privée.
            reply = (f"Cette conversation a des échanges en mode Privé : elle reste sur {self.s.desktop.label}. "
                     "Repasse en mode Privé pour la continuer, ou ouvre une nouvelle conversation pour un autre "
                     "mode. Rien n'a été envoyé.")
            await send({"type": "start", "message_id": msg_id, "conversation_id": cid, "engine": "Privé"})
            await send({"type": "token", "message_id": msg_id, "text": reply})
            await finish(reply, "Privé")
            return cid

        if kept:   # skill de Claude avec un texte privé : aucune autre IA ne la connaît, et il ne part pas en ligne
            reply = ("Ce message touche des données privées : il reste ici, rien n'a été envoyé. Cette skill n'existe que "
                     "chez Claude. Pour la lancer quand même, choisis le cerveau Claude et renvoie ton message.")
            await send({"type": "start", "message_id": msg_id, "conversation_id": cid, "engine": "Routeur"})
            await send({"type": "token", "message_id": msg_id, "text": reply})
            await finish(reply, "Routeur")
            return cid

        wt = self.memory.get_meta(cid).get("worktree")
        if isinstance(wt, dict) and wt.get("state") == "open" and not worktrees.is_open(wt):
            # Jamais dans le projet d'origine à sa place : il ne doit pas changer.
            reply = ("La copie de travail de cette conversation n'existe plus sur la machine. Rien n'a été fait : "
                     "jette-la dans le panneau Session pour continuer dans le projet lui-même.")
            await send({"type": "start", "message_id": msg_id, "conversation_id": cid, "engine": "Nova"})
            await send({"type": "token", "message_id": msg_id, "text": reply})
            await finish(reply, "Nova")
            return cid

        # Étape A : règles locales rapides.
        if mode not in {Mode.CLAUDE, Mode.GEMINI, Mode.CODEX, Mode.ANTIGRAVITY}:
            # Mode Demander : la mise en veille passe par l'outil du modèle, qui demande la validation.
            hit = await prefilter(text, allow_sleep=self.permission_mode != "ask")
            if hit:
                await send({"type": "start", "message_id": msg_id, "conversation_id": cid, "engine": "Règles locales"})
                await send({"type": "token", "message_id": msg_id, "text": hit.text})
                await finish(hit.text, "Règles locales")
                return cid

        # Étape B : délégation directe Claude / Gemini selon mode ou intention.
        if mode == Mode.CLAUDE:
            await self._run_claude(text, cid, msg_id, explicit=True, send=send, finish=finish)
            return cid
        if mode == Mode.GEMINI and not self.s.gemini.enabled:
            await self._run_claude(text, cid, msg_id, explicit=True, send=send, finish=finish)
            return cid
        if mode == Mode.GEMINI:
            await self._run_gemini(text, cid, msg_id, explicit=True, send=send, finish=finish)
            return cid
        if mode in {Mode.CODEX, Mode.ANTIGRAVITY}:
            if self._ai_enabled(mode.value):
                await self._run_cli_ai(mode.value, text, cid, msg_id, explicit=True, send=send, finish=finish)
            else:   # coupée dans la config : Claude prend la tâche
                await self._run_claude(text, cid, msg_id, explicit=True, send=send, finish=finish)
            return cid
        if mode == Mode.AUTO:
            target, explicit = classify_cloud_intent(
                text, self.s.router.auto_task_routing, self.s.router.privacy_keep_local
            )
            if (target == "gemini" and not self.s.gemini.enabled) or (
                    target in {"codex", "antigravity"} and not self._ai_enabled(target)):
                target = "claude"
            if target in {"codex", "antigravity"}:
                await self._run_cli_ai(target, text, cid, msg_id, explicit=explicit, send=send, finish=finish)
                return cid
            if target == "claude":
                await self._run_claude(text, cid, msg_id, explicit=explicit, send=send, finish=finish)
                return cid
            if target == "gemini":
                await self._run_gemini(text, cid, msg_id, explicit=explicit, send=send, finish=finish)
                return cid

        # Mode Locale choisi alors que l'IA de la machine maison est coupée : on l'allume plutôt que d'échouer.
        if mode == Mode.MAC_ONLY and not await self._ollama_up():
            problem = await self._start_local_ai()
            if problem:
                reply = (f"L'IA locale ({self.s.mac.label}) est coupée {problem}. Allume-la dans le panneau "
                         "Machines, ou passe en mode Auto pour que Claude Code prenne le relais "
                         "s'il est installé et connecté (Réglages > IA locale).")
                await send({"type": "start", "message_id": msg_id, "conversation_id": cid, "engine": "Routeur"})
                await send({"type": "token", "message_id": msg_id, "text": reply})
                await finish(reply, "Routeur")
                return cid

        # Étapes C/D : PC fixe puis Mac local.
        route = await self.router.route(mode)
        if route.local_offline and mode == Mode.AUTO and not await self._ollama_up():
            # IA Mac coupée (souvent pour laisser la RAM à Docker) : Claude prend le relais, sauf
            # pour les données privées, qui ne quittent jamais le Mac.
            if self.s.router.privacy_keep_local and is_private(text):
                reply = ("Cette demande touche des données privées : elle reste sur le Mac. "
                         "Allume l'IA Mac (interrupteur du Studio) et redemande-moi.")
                await send({"type": "start", "message_id": msg_id, "conversation_id": cid, "engine": "Routeur"})
                await send({"type": "token", "message_id": msg_id, "text": reply})
                await finish(reply, "Routeur")
                return cid
            # Bascule implicite : en Demander, « Déléguer à Claude Code ? » est posé comme pour toute délégation
            # que l'utilisateur n'a pas demandée ; en Auto et Sans limite, Claude prend le relais directement.
            await self._run_claude(text, cid, msg_id, explicit=self.permission_mode != "ask", send=send,
                                   finish=finish)
            return cid

        if route.desktop_offline:
            label = self.s.desktop.label
            private = self.s.router.privacy_keep_local and is_private(text)
            # Proposé, jamais fait d'office ; pas pour un texte privé, qui demande de choisir Claude soi-même.
            claude = not private and self.router._cli_available(self.s.claude.binary)
            presence = self.router.presence
            asleep = await self._desktop_asleep() and not presence.elsewhere and not presence.here
            retry = asleep and presence.wake_failed
            if presence.here:
                fix = "Rallume-le" if "arrêté" in presence.here else "Vérifie sa connexion"
                reply = f"{presence.describe(label)} {fix}, puis renvoie ton message"
            elif presence.elsewhere:
                reply = (f"{label} est allumé mais absent de Tailscale : ouvre une session Windows dessus, puis renvoie "
                         "ton message")
            elif not asleep:   # allumé (souvent en jeu) mais son IA ne répond pas : le réveiller ne servirait à rien
                reply = f"{label} est allumé mais son IA ne répond pas pour l'instant. Renvoie ton message dans un moment"
            elif retry:
                reply = f"{presence.describe(label)} Tu peux retenter un réveil"
            else:
                reply = (f"{presence.describe(label)} Réveille-le (bouton ci-dessous, interrupteur du Studio ou "
                         "« réveille le PC ») puis renvoie ton message")
            if claude:
                reply += f", ou {'demander' if retry else 'demande'} à Claude (bouton ci-dessous, ou cerveau Claude)."
            elif private:
                reply += ". Ton message touche des données privées : Nova ne propose pas de l'envoyer ailleurs."
            else:
                reply += f", ou {'passer' if retry else 'passe'} en mode Auto."
            await send({"type": "start", "message_id": msg_id, "conversation_id": cid, "engine": "Routeur"})
            await send({"type": "token", "message_id": msg_id, "text": reply})
            await send({"type": "desktop_offline"})
            await finish(reply, "Routeur", offer_wake=asleep, offer_claude=claude)
            return cid

        await self._run_llm(text, cid, msg_id, route, send, finish, history, spoken, auto=mode == Mode.AUTO, said=said)
        return cid

    # ------------------------------------------------------------------ mode Privé
    async def _run_private(
        self,
        text: str,
        cid: str,
        msg_id: str,
        send: Sender,
        finish: Any,
        history: list[dict[str, Any]] | None = None,
        spoken: bool = False,
        said: str = "",
    ) -> None:
        """Tour du mode Privé : le modèle sans filtre du PC (desktop.private_model), SANS AUCUN OUTIL. Un modèle
        sans refus obéit trop facilement à une consigne glissée dans un texte : il ne doit jamais rien pouvoir
        faire d'autre qu'écrire. Un seul moteur : PC injoignable = on le dit, rien ne part ailleurs."""
        label = self.s.desktop.label

        async def say(reply: str, engine: str = "Privé", **extra: Any) -> None:
            await send({"type": "start", "message_id": msg_id, "conversation_id": cid, "engine": engine})
            await send({"type": "token", "message_id": msg_id, "text": reply})
            await finish(reply, engine, **extra)

        if not self.router.private_model:
            await say("Le mode Privé n'est pas configuré : il faut un PC à GPU et un modèle Privé, à choisir dans "
                      "Machines du Studio (ou desktop.private_model dans config.local.yaml). "
                      "Rien n'a été envoyé à un autre moteur.")
            return
        # Seules règles locales gardées : réveiller ou endormir le PC (la phrase de l'utilisateur, jamais le modèle).
        if _PC_WAKE.match(text) or _PC_SLEEP.match(text):
            hit = await prefilter(text, allow_sleep=self.permission_mode != "ask")
            if hit:
                await say(hit.text, "Règles locales")
                return

        route = await self.router.route(Mode.PRIVE)
        if not route.engines and (await self.router.check("desktop", force=True)).online:
            # Hors ligne en cache seulement (un premier jeton trop lent marque le PC hors ligne) : il répond.
            route = await self.router.route(Mode.PRIVE)
        if not route.engines:
            if not await self._desktop_asleep():
                await say(f"{label} est allumé mais son IA ne répond pas pour l'instant. Le mode Privé ne passe que "
                          "par lui : rien n'a été envoyé à un autre moteur. Renvoie ton message dans un moment.")
                return
            await send({"type": "desktop_offline", "private": True})
            seen = self.router.presence.seen
            await say(f"{label} est en veille ou injoignable{f' (vu {when(seen)})' if seen else ''}. Le mode Privé ne passe que par lui : rien n'a été "
                      "envoyé à un autre moteur. Réveille-le (bouton ci-dessous, interrupteur du PC ou "
                      "« réveille le PC »), puis renvoie ton message.", offer_wake=True)
            return

        engine = route.engines[0]
        messages = await self._private_context(text, cid, engine.num_ctx, history, spoken, said)
        await send({"type": "start", "message_id": msg_id, "conversation_id": cid, "engine": engine.label,
                    "model": engine.model})
        content, tps = "", None
        try:
            # tools=None : la requête Ollama ne porte aucun outil, la réponse ne peut donc rien déclencher.
            async for ev in self.router.stream(route, messages, None):
                if ev.kind == "chunk" and ev.chunk:
                    if ev.chunk.content:
                        content += ev.chunk.content
                        await send({"type": "token", "message_id": msg_id, "text": ev.chunk.content})
                    if ev.chunk.done:
                        tps = ev.chunk.tokens_per_s
        except EngineError as exc:
            # Un premier jeton trop lent marque le PC hors ligne : « Réveille-le » seulement s'il dort vraiment.
            offline = await self._desktop_asleep()
            note = (f"{label} n'a pas pu répondre en mode Privé ({exc}). Rien n'a été envoyé à un autre moteur."
                    + (" Réveille-le puis renvoie ton message." if offline else ""))
            sep = "\n\n" if content else ""
            await send({"type": "token", "message_id": msg_id, "text": sep + note})
            await finish(content + sep + note, engine.label, engine.model, offer_wake=offline)
            return
        await finish(content, engine.label, engine.model, tps)

    async def _desktop_asleep(self) -> bool:
        """Le PC dort-il vraiment ? Sondages forcés (le cache peut le dire hors ligne après un premier jeton trop
        lent) : ni Ollama ni l'agent d'alimentation ne répondent."""
        if (await self.router.check("desktop", force=True)).online:
            return False
        return not await self.router.power_agent_alive(force=True)

    async def _private_context(
        self,
        text: str,
        cid: str,
        num_ctx: int,
        history: list[dict[str, Any]] | None = None,
        spoken: bool = False,
        said: str = "",
    ) -> list[dict[str, Any]]:
        """Messages du mode Privé : consigne courte sans outils, historique de la conversation comme pour les
        autres tours locaux, date et heure. Pas d'extraits de la mémoire."""
        system = private_prompt() + (SPOKEN_STYLE if spoken else "")
        if history is None:
            summary, history = self._past(cid)
            system += summary
        else:
            history = [m for m in history if m.get("role") in {"user", "assistant"}][-self.s.agent.history_messages:]
        now = datetime.now()
        context = f"{JOURS[now.weekday()]} {now.day} {MOIS[now.month - 1]} {now.year}, {now:%H:%M}"
        budget = int(num_ctx * 0.7) - _approx_tokens(system) - 2048 - (_approx_tokens(text) if said and text != said else 0)
        # Rôle et texte seulement : rien d'un appel d'outil d'un tour précédent ne repasse au modèle.
        kept = [{"role": m["role"], "content": m.get("content") or ""}
                for m in trim_history(history, max(budget, 1024))]
        _asked(kept, said, text)
        last_user = max((i for i, m in enumerate(kept) if m.get("role") == "user"), default=len(kept))
        kept.insert(last_user, {"role": "system", "content": f"Contexte : {context}"})
        return [{"role": "system", "content": system}, *kept]

    async def _ollama_up(self) -> bool:
        """Sonde directe : le statut du routeur peut dater de quelques secondes."""
        online, *_ = await llm.ping(self.s.mac.base_url, 0.5)
        return online

    async def _start_local_ai(self, wait_s: float = 45) -> str:
        """Allume le service Ollama de la machine maison (interrupteur « IA locale ») et attend qu'il réponde.
        Rend "" quand il répond, sinon la raison, à la suite de « L'IA locale est coupée … »."""
        host = (urlparse(self.s.mac.base_url).hostname or "").lower()
        if host != "localhost" and not host.startswith("127.") and host != "::1":
            return "et elle tourne sur une autre machine, que Nova ne peut pas allumer"
        from . import services  # import tardif, comme ailleurs dans Nova pour les interrupteurs
        await self.router.broadcast({"type": "notice", "level": "info",
                                     "text": f"J'allume l'IA locale ({self.s.mac.label})…"})
        try:
            res = await services.set_group("ollama", True)
        except Exception as exc:  # noqa: BLE001
            log.warning("Allumage de l'IA locale : %s", exc)
            return "et je n'ai pas pu l'allumer"
        if not res.get("ok"):
            return f"et je n'ai pas pu l'allumer ({res.get('error') or 'service absent'})"
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            if await self._ollama_up():
                await self.router.broadcast(await self.router.status_payload(force=True))
                return ""
            await asyncio.sleep(1)
        return f"et elle ne répond toujours pas {int(wait_s)} s après son démarrage"

    # ------------------------------------------------------------------ Claude Code
    async def _run_claude(self, text: str, cid: str, msg_id: str, explicit: bool, send: Sender, finish: Any) -> None:
        meta = self.memory.get_meta(cid)
        # Session rattachée à un ticket : le projet de la première session tient ; un chemin cité dans une suite
        # (« regarde ~/Desktop/x ») ne la fait plus repartir ailleurs sans son historique.
        wt = self._copy_of(meta)
        if wt:
            project, text = str(worktrees.workdir(wt)), worktrees.localize(wt, text)
        elif isinstance(meta.get("ticket"), int) and meta.get("claude_project"):
            project = meta["claude_project"]
        else:
            project = _pick_project(project_path_in(text), meta.get("claude_project"),
                                    _after_copy(meta) or self.s.claude.default_project)
        await send({"type": "start", "message_id": msg_id, "conversation_id": cid, "engine": "Claude Code", "model": self.s.claude.model or "claude"})
        if not explicit and self.permission_mode != "unrestricted":
            dec = await self.broker.ask(
                "delegate_to_claude_code", {"project_path": project, "task": text},
                f"Déléguer à Claude Code dans {project}", risk="write_local",
            )
            if not dec.approved:
                reply = "Délégation à Claude Code annulée."
                await send({"type": "token", "message_id": msg_id, "text": reply})
                await finish(reply, "Claude Code", declined=True)
                return

        # Récit de la session (tâches, outils, sous-agents, questions) : envoyé en direct, gardé avec la réponse.
        trace = agent_events.AgentTrace()

        async def emit(event: dict[str, Any]) -> None:
            await send({"type": "agent_event", "message_id": msg_id, "event": trace.apply(event)})

        async def on_event(event: dict[str, Any]) -> None:
            if event.get("kind") == "session":
                # Gardée dès le départ : une session coupée (mise à jour, Arrêter, délai) reprend avec --resume.
                self.memory.set_meta(cid, claude_session=event["session_id"], claude_project=project)
                return
            if event.get("kind") == "agent":
                await emit(event["event"])
                return
            await send({"type": "tool", "message_id": msg_id, "name": "claude", "state": "progress", "text": event["text"]})

        task = text if _SKILL_CALL.match(text) else re.sub(_EXPLICIT_CLAUDE, " ", text).strip() or text
        same_project = meta.get("claude_project") == project
        resume_id = meta.get("claude_session") if same_project else None
        if resume_id and meta.get("imported_from"):
            # Session de la machine reprise par Nova : si elle a continué à la main dans le terminal, la copie de
            # Nova est remise à jour avant --resume (sauf si Nova y a écrit aussi : sa copie est gardée).
            state = await asyncio.to_thread(ai_sessions.sync_claude_copy, resume_id)
            if state == "diverged":
                await send({"type": "tool", "message_id": msg_id, "name": "claude", "state": "progress",
                            "text": ai_sessions.DIVERGED_NOTICE})
        self._agent_emit[cid] = emit
        try:
            result = await claude_delegate.run_claude(
                project, task, session_id=resume_id, on_event=on_event,
                studio_mode=self.permission_mode, **({"hint": worktrees.note(wt)} if wt else {}),
            )
        finally:
            if self._agent_emit.get(cid) is emit:
                self._agent_emit.pop(cid, None)
            self._drop_questions(cid)
        self.memory.set_meta(cid, ai_ok=bool(result.get("ok")))
        if result.get("session_id"):
            self.memory.set_meta(cid, claude_session=result["session_id"], claude_project=project)
        for event in trace.finalize(bool(result.get("ok"))):
            await send({"type": "agent_event", "message_id": msg_id, "event": event})
        if (limit := result.get("limit")):
            body = self._limit_reached(cid, limit, task, project)
            await emit({"kind": "usage_limit", "id": "usage_limit", "provider": limit.get("provider", "claude"),
                        "message": str(limit.get("message") or ""), "resets_at": limit.get("resets_at"),
                        "actions": ["resume_later", "handoff"]})
            await send({"type": "token", "message_id": msg_id, "text": body})
            await finish(body, "Claude Code", project, None, agent=trace.snapshot(), project=project,
                         limit=self.memory.get_meta(cid)["limit"])
            return
        self.memory.set_meta(cid, limit=None)
        body = result.get("result") or "Terminé." if result.get("ok") else f"Claude Code a échoué : {result.get('error') or result.get('result')}"
        await send({"type": "token", "message_id": msg_id, "text": body})
        await finish(body, "Claude Code", project, None, agent=trace.snapshot(body), cost_usd=result.get("cost_usd"),
                     project=project)

    # ------------------------------------------------------------------ questions d'une IA de code
    async def ask_agent_question(self, cid: str, qid: str, args: dict[str, Any]) -> dict[str, str] | None:
        """Question posée par une IA de code (AskUserQuestion, via nova-permission) : montrée dans le chat de sa
        conversation, sa réponse revient en direct. None si personne ne peut répondre (pas de chat qui suit cette
        session, question illisible, délai dépassé) : l'IA pose alors la question dans sa réponse, et la carte du
        Studio envoie la réponse comme message suivant de la même session."""
        emit = self._agent_emit.get(cid)
        questions = agent_events.parse_questions(args)
        if not questions or (emit is None and self.question_hook is None):
            return None
        if emit is None and not self.memory.has_conversation(cid):
            return None   # conversation inconnue : personne ne pourra jamais y répondre
        if qid in self._questions:
            return None   # même identifiant déjà en attente : jamais remplacée (la réponse irait à l'autre appel)
        future: asyncio.Future[dict[str, str]] = asyncio.get_running_loop().create_future()
        self._questions[qid] = (cid, future)
        if emit is not None:
            await emit({"kind": "question", "id": qid, "questions": questions, "state": "waiting"})
        event = {"type": "agent_question", "conversation_id": cid, "id": qid, "questions": questions,
                 "title": self._conversation_title(cid)}
        self._question_events[qid] = event
        await self._question_signal(event)
        await self._set_activity(cid, {"label": "Claude Code attend ta réponse", "stage": "tool"})
        try:
            answers = await asyncio.wait_for(future, self.s.security.question_timeout_s)
        except TimeoutError:
            answers = None
        finally:
            self._questions.pop(qid, None)
            self._question_events.pop(qid, None)
            await self._question_signal({"type": "agent_question_resolved", "conversation_id": cid, "id": qid})
        if emit is not None and self._agent_emit.get(cid) is emit:
            await emit({"kind": "question", "id": qid, "state": "answered" if answers else "expired",
                        **({"answers": answers} if answers else {})})
        return answers or None

    def pending_questions(self) -> list[dict[str, Any]]:
        """Questions encore en attente : renvoyées à un écran qui (re)se connecte au flux /api/events."""
        return list(self._question_events.values())

    def _conversation_title(self, cid: str) -> str:
        try:
            return str(self.memory.conversation_titles([cid]).get(cid) or "")
        except Exception:  # noqa: BLE001 - le titre n'est qu'un repère
            return ""

    async def _question_signal(self, event: dict[str, Any]) -> None:
        if self.question_hook is None:
            return
        try:
            await self.question_hook(event)
        except Exception:  # noqa: BLE001 - la diffusion ne doit jamais faire échouer la question
            log.exception("question d'une IA de code non diffusée")

    def answer_agent_question(self, cid: str, qid: str, answers: dict[str, str]) -> bool:
        """Réponse du Studio à une question en attente. Faux si elle n'attend plus (délai, session finie)."""
        pending = self._questions.get(qid)
        if pending is None or pending[0] != cid or pending[1].done():
            return False
        pending[1].set_result({str(k)[:600]: str(v)[:2000] for k, v in answers.items()})
        return True

    def _drop_questions(self, cid: str) -> None:
        for _qid, (owner, future) in list(self._questions.items()):
            if owner == cid and not future.done():
                future.set_result({})   # session finie : plus de réponse attendue

    def _available_ais(self) -> list[str]:
        """IA de code qui peuvent prendre le relais : Claude, puis Codex, Antigravity et Gemini s'ils sont actifs."""
        return ["claude", *(p for p in ("codex", "antigravity", "gemini") if self._ai_enabled(p))]

    def _limit_reached(self, cid: str, limit: dict[str, Any], task: str, project: str) -> str:
        """Limite d'utilisation de Claude ou de Gemini : gardée dans la conversation (le Studio propose de reprendre
        à l'heure dite ou de passer la main à l'autre IA) et dite en clair."""
        if (wt := self._copy_in(cid)):   # l'explication de la copie sera redite si elle existe encore
            task = task.removeprefix(worktrees.note(wt)).lstrip()
        if ai_sessions.generated(task):   # relance de Nova : la vraie demande reste celle d'avant
            task = (self.memory.get_meta(cid).get("limit") or {}).get("task") or task
        info = {**limit, "task": task[:4000], "project": project, "at": time.time()}
        self.memory.set_meta(cid, limit=info)
        name = ai_sessions.NAMES.get(str(limit.get("provider")), "L'IA")
        others = [ai_sessions.NAMES[p] for p in self._available_ais() if p != limit.get("provider")]
        other = " ou ".join(others) if others else "une autre IA"
        when = ""
        if isinstance(limit.get("resets_at"), (int, float)):
            at = datetime.fromtimestamp(limit["resets_at"])
            day = "" if at.date() == datetime.now().date() else f"le {at.day} {MOIS[at.month - 1]} "
            when = f" Retour prévu {day}vers {at:%H} h {at:%M}."
        return (f"{name} a atteint sa limite d'utilisation.{when} Tu peux reprendre la session à ce moment-là "
                f"(Nova la relance toute seule) ou continuer tout de suite avec {other}.")

    # ------------------------------------------------------------------ Gemini CLI
    async def _run_gemini(self, text: str, cid: str, msg_id: str, explicit: bool, send: Sender, finish: Any) -> None:
        meta = self.memory.get_meta(cid)
        wt = self._copy_of(meta)
        if wt:
            workdir, text = str(worktrees.workdir(wt)), self._told(wt, text, meta.get("gemini_session") and meta.get("gemini_dir"))
        else:
            workdir = _pick_project(project_path_in(text), meta.get("gemini_dir"),
                                    _after_copy(meta) or self.s.gemini.default_project)
        await send({"type": "start", "message_id": msg_id, "conversation_id": cid, "engine": "Gemini CLI", "model": self.s.gemini.model or "gemini"})
        # Demander : Gemini CLI garde son mode configuré (gemini.approval_mode ; en headless, « default » ne le
        # laisserait rien modifier) et ses actions ne passent pas une à une par le Studio : c'est la délégation
        # elle-même qui est validée, même demandée (mode Gemini, @gemini).
        if self.permission_mode == "ask":
            dec = await self.broker.ask(
                "delegate_to_gemini", {"working_dir": workdir, "task": text},
                gemini_delegate.delegation_reason(workdir), risk="write_local",
            )
            if not dec.approved:
                reply = "Délégation à Gemini annulée."
                await send({"type": "token", "message_id": msg_id, "text": reply})
                await finish(reply, "Gemini CLI", declined=True)
                return

        # Récit de la session (notes, outils, sous-agents, fichiers) : envoyé en direct, gardé avec la réponse.
        trace = agent_events.AgentTrace()

        async def emit(event: dict[str, Any]) -> None:
            await send({"type": "agent_event", "message_id": msg_id, "event": trace.apply(event)})

        # Réponse écrite mot à mot : `live` est le texte envoyé en jetons depuis le dernier appel d'outil, `closed`
        # les textes devenus des notes (un appel d'outil les a suivis).
        live = ""
        closed: list[str] = []

        async def on_event(event: dict[str, Any]) -> None:
            nonlocal live
            if event.get("kind") == "session":
                # Gardée dès le départ : une session coupée (mise à jour, Arrêter, délai) reprend avec --resume.
                self.memory.set_meta(cid, gemini_session=event["session_id"], gemini_dir=workdir)
            elif event.get("kind") == "delta" and event.get("text"):
                live += event["text"]
                await send({"type": "token", "message_id": msg_id, "text": event["text"]})
            elif event.get("kind") == "segment_end":
                # Un appel d'outil suit : ce texte est maintenant une note du récit, la réponse repart de zéro.
                if live:
                    if live.strip():
                        closed.append(live.strip())
                    live = ""
                    await send({"type": "reply_reset", "message_id": msg_id})
            elif event.get("kind") == "agent":
                await emit(event["event"])
            elif event.get("kind") == "tool":
                await send({"type": "tool", "message_id": msg_id, "name": "gemini", "state": "progress", "text": event["text"]})

        task = re.sub(_EXPLICIT_GEMINI, " ", text).strip() or text
        # Sans limite passe en yolo ; sinon le mode configuré (en Demander, la délégation a été validée plus haut).
        approval = gemini_delegate.approval_for(self.permission_mode)
        # Comme pour Claude : la session ne reprend que dans son dossier (une session reprise ailleurs échoue).
        same_dir = meta.get("gemini_dir") == workdir
        result = await gemini_delegate.run_gemini(
            workdir, task, session_id=meta.get("gemini_session") if same_dir else None, approval_mode=approval,
            on_event=on_event,
        )
        # Un échec garde la session d'avant et son dossier : l'ancienne session notée avec le nouveau dossier
        # ferait échouer chaque suite. (Une session neuve, elle, est notée dès son départ par on_event.)
        if result.get("ok") and result.get("session_id"):
            self.memory.set_meta(cid, gemini_session=result["session_id"], gemini_dir=workdir)
        for event in trace.finalize(bool(result.get("ok"))):
            await send({"type": "agent_event", "message_id": msg_id, "event": event})
        if (limit := result.get("limit")):
            self.memory.set_meta(cid, ai_ok=False)   # comme pour Claude : une limite atteinte n'est pas une fin
            body = self._limit_reached(cid, limit, task, workdir)
            await emit({"kind": "usage_limit", "id": "usage_limit", "provider": limit.get("provider", "gemini"),
                        "message": str(limit.get("message") or ""), "resets_at": limit.get("resets_at"),
                        "actions": ["resume_later", "handoff"]})
            await send({"type": "token", "message_id": msg_id, "text": f"\n\n{body}" if live.strip() else body})
            await finish(body, "Gemini CLI", result.get("model", "gemini"), None, agent=trace.snapshot(),
                         working_dir=workdir, limit=self.memory.get_meta(cid)["limit"])
            return
        self.memory.set_meta(cid, limit=None)
        self.memory.set_meta(cid, ai_ok=bool(result.get("ok")))
        body = result.get("result") or "Terminé." if result.get("ok") else f"Gemini a échoué : {result.get('error')}"
        if result.get("ok") and live.strip() and live.strip() == body.strip():
            pass   # la réponse est déjà écrite, mot à mot
        elif result.get("ok") and not live.strip() and closed and closed[-1] == body.strip():
            # Rien d'écrit après le dernier appel : la réponse est le dernier texte, passé en note. Le Studio
            # le remet en réponse (la note, identique, n'est plus montrée) ; les API l'ont déjà dit.
            await send({"type": "reply_set", "message_id": msg_id, "text": body})
        else:
            await send({"type": "token", "message_id": msg_id, "text": f"\n\n{body}" if live.strip() else body})
        await finish(body, "Gemini CLI", result.get("model", "gemini"), None, agent=trace.snapshot(body),
                     working_dir=workdir)

    # ------------------------------------------------------------------ Codex, Antigravity
    def _ai_enabled(self, provider: str) -> bool:
        cfg = getattr(self.s, provider)
        return bool(cfg.enabled and shutil.which(cfg.binary, path=oskit.tool_path()))

    @staticmethod
    def _copy_of(meta: dict[str, Any]) -> dict[str, Any] | None:
        """Copie de travail de la conversation (worktrees.py), si elle en a une encore ouverte."""
        wt = meta.get("worktree")
        return wt if worktrees.is_open(wt) else None

    def _copy_in(self, cid: str) -> dict[str, Any] | None:
        return self._copy_of(self.memory.get_meta(cid))

    @staticmethod
    def _told(wt: dict[str, Any], text: str, known: str | None) -> str:
        """Consigne d'une IA sans consigne à part : le dossier est expliqué au premier message de sa session (`known` :
        dossier de la session reprise, s'il y en a une)."""
        text = worktrees.localize(wt, text)
        return text if known == str(worktrees.workdir(wt)) else f"{worktrees.note(wt)}\n\n{text}"

    async def _run_cli_ai(self, provider: str, text: str, cid: str, msg_id: str, explicit: bool, send: Sender,
                          finish: Any) -> None:
        """Tâche confiée à Codex ou à Antigravity : même déroulé que pour Claude (session gardée et reprise,
        limite d'utilisation), sans pont de validation (leurs permissions suivent le mode de Nova)."""
        cfg = getattr(self.s, provider)
        name = ai_sessions.NAMES[provider]
        run = codex_delegate.run_codex if provider == "codex" else antigravity_delegate.run_antigravity
        explicit_re = _EXPLICIT_CODEX if provider == "codex" else _EXPLICIT_ANTIGRAVITY
        skey, dkey = f"{provider}_session", f"{provider}_dir"
        meta = self.memory.get_meta(cid)
        wt = self._copy_of(meta)
        if wt:
            workdir, text = str(worktrees.workdir(wt)), self._told(wt, text, meta.get(skey) and meta.get(dkey))
        else:
            workdir = project_path_in(text) or meta.get(dkey) or _after_copy(meta) or cfg.default_project
        await send({"type": "start", "message_id": msg_id, "conversation_id": cid, "engine": name,
                    "model": cfg.model or provider})
        if not explicit and self.permission_mode == "ask":
            dec = await self.broker.ask(f"delegate_to_{provider}", {"working_dir": workdir, "task": text},
                                        f"Déléguer à {name} ({workdir})", risk="write_local")
            if not dec.approved:
                reply = f"Délégation à {name} annulée."
                await send({"type": "token", "message_id": msg_id, "text": reply})
                await finish(reply, name, declined=True)
                return

        async def on_event(event: dict[str, Any]) -> None:
            if event.get("kind") == "session":
                # Gardée dès le départ : une session coupée reprend là où elle en était.
                self.memory.set_meta(cid, **{skey: event["session_id"], dkey: workdir})
                return
            await send({"type": "tool", "message_id": msg_id, "name": provider, "state": "progress",
                        "text": event["text"]})

        task = re.sub(explicit_re, " ", text).strip() or text
        same_dir = meta.get(dkey) == workdir
        result = await run(workdir, task, session_id=meta.get(skey) if same_dir else None,
                           studio_mode=self.permission_mode, on_event=on_event)
        if result.get("session_id"):
            self.memory.set_meta(cid, **{skey: result["session_id"], dkey: workdir})
        if (limit := result.get("limit")):
            self.memory.set_meta(cid, ai_ok=False)   # comme pour Claude : une limite atteinte n'est pas une fin
            body = self._limit_reached(cid, limit, task, workdir)
            await send({"type": "token", "message_id": msg_id, "text": body})
            await finish(body, name, workdir, None, working_dir=workdir, limit=self.memory.get_meta(cid)["limit"])
            return
        self.memory.set_meta(cid, limit=None)
        self.memory.set_meta(cid, ai_ok=bool(result.get("ok")))
        body = result.get("result") or "Terminé." if result.get("ok") else f"{name} a échoué : {result.get('error')}"
        await send({"type": "token", "message_id": msg_id, "text": body})
        await finish(body, name, workdir, None, working_dir=workdir)

    # ------------------------------------------------------------------ contexte : /context et /compact
    def _past(self, cid: str) -> tuple[str, list[dict[str, Any]]]:
        """Ce que le modèle local relit : le dernier résumé (à la suite de la consigne), et les messages d'après."""
        summary, after = self.memory.last_summary(cid)
        return (f"\n{compaction.LEAD}{summary}\n" if summary else "",
                self.memory.history(cid, self.s.agent.history_messages, after))

    async def _context_ai(self, cid: str, mode: Mode) -> str:
        """IA de code qui recevra le prochain message, et tient donc son propre contexte ; "" : le modèle local. En
        Auto, comme dans handle : celle qui attend une réponse, ou Claude quand l'IA locale est coupée."""
        if mode.value in session_info.SESSION_KEY:
            return mode.value if mode == Mode.CLAUDE or self._ai_enabled(mode.value) else "claude"
        if mode != Mode.AUTO:
            return ""
        asked = self.memory.get_meta(cid).get("awaiting_ai")
        if asked in _AI_OF_ENGINE.values() and (asked == "claude" or self._ai_enabled(asked)):
            return str(asked)
        if (await self.router.route(mode)).local_offline and not await self._ollama_up():
            return "claude"
        return ""

    async def context_usage(self, cid: str, mode: Mode) -> dict[str, Any]:
        """Contexte du prochain message de cette conversation : de quoi il est fait et la place qui reste. Pour le
        modèle local, une estimation ; pour une IA de code, sa dernière mesure à elle."""
        ai = await self._context_ai(cid, mode)
        if ai:
            name = ai_sessions.NAMES[ai]
            used = size = None
            for m in reversed(self.memory.messages(cid)):
                if m.get("engine") == compaction.CLAUDE_SUMMARY and ai == "claude":
                    break   # la mesure d'avant le résumé ne vaut plus
                if _AI_OF_ENGINE.get(str(m.get("engine") or "")) != ai:
                    continue
                for ev in m.get("agent") or []:
                    if ev.get("kind") == "context":
                        used, size = used or ev.get("used"), size or ev.get("window")
                if used and size:
                    break
            return {"target": ai, "engine": name, "used": used, "window": size, "parts": [], "forgotten": 0,
                    "can_compact": ai == "claude" and bool(self.memory.get_meta(cid).get("claude_session"))}
        private = mode == Mode.PRIVE
        engines = (await self.router.route(mode)).engines
        if not engines:   # PC en veille : sa taille de contexte est connue quand même
            engines = [self.router.private_engine() if private else self.router.desktop_engine()]
        size = min(e.num_ctx for e in engines)
        system = private_prompt() if private else system_prompt(engines[0].label, self.permission_mode)
        summary, history = self._past(cid)
        fixed = _approx_tokens(system + summary)
        room = max(int(size * 0.7) - fixed - 2048, 1024)
        kept = trim_history(history, room)
        _, after = self.memory.last_summary(cid)
        total = len(self.memory.history(cid, 100_000, after))
        parts = [("system", _approx_tokens(system)),
                 ("tools", 0 if private else len(json.dumps(self.tools(), ensure_ascii=False)) // 3),
                 ("summary", _approx_tokens(summary) if summary else 0),
                 ("messages", sum(_approx_tokens(m.get("content") or "") for m in kept))]
        return {"target": "local", "engine": engines[0].label, "used": sum(n for _, n in parts), "window": size,
                "parts": [{"id": k, "tokens": n} for k, n in parts if n],
                "forgotten": total - len(kept), "can_compact": bool(history), "auto": self.auto_compact, "room": room,
                # Bientôt, le modèle ne relira plus les premiers messages (trop de texte, ou trop de messages).
                "full": total > len(kept) or parts[-1][1] > room * _NEARLY
                or total > self.s.agent.history_messages * _NEARLY}

    async def compact(self, cid: str, mode: Mode, focus: str = "") -> dict[str, Any]:
        """Résume la conversation pour la suite. Les messages restent à l'écran ; un repère les suit. Rien n'est
        changé en cas d'échec ou d'arrêt. Le résultat est aussi diffusé (« compacted »), pour l'écran qui l'a
        demandé."""
        task = asyncio.current_task()
        if task is not None:
            self.turns.add(task)
        busy = f"/compact {cid}"   # autre clé que la conversation : la fin d'un tour ne l'enlève pas
        self._local_turns.add(busy)
        self._due.pop(cid, None)   # demandé à la main : l'automatique ne le refait pas derrière, même arrêté
        self._pause_auto()
        focus = " ".join(focus.split())
        out: dict[str, Any] = {"ok": False, "error": "Le résumé a échoué (détail dans le journal de Nova)"}
        try:
            await self._set_activity(cid, {"active": True, "since": time.time(), "engine": "",
                                           "label": "Nova résume la conversation", "stage": "compact"})
            before = await self.context_usage(cid, mode)
            ai = before["target"]
            if self.memory.get_meta(cid).get("private") and mode != Mode.PRIVE:
                out["error"] = "Cette conversation est privée : repasse en mode Privé pour la résumer"
            elif ai == "claude" and mode == Mode.AUTO and self.s.router.privacy_keep_local and is_private(focus):
                out["error"] = ("Ta consigne touche des données privées : elle ne part pas à Claude Code. Relance "
                                "/compact sans elle, ou choisis Claude")
            elif ai == "claude":
                out = await self._compact_claude(cid, focus)
            elif ai != "local":
                out["error"] = f"{before['engine']} gère son contexte tout seul : rien à résumer ici"
            else:
                out = await self._compact_local(cid, mode, focus)
                if out["ok"]:
                    out |= {"before": before["used"], "after": (await self.context_usage(cid, mode))["used"]}
        except asyncio.CancelledError:
            out["error"] = "Résumé arrêté : la conversation n'a pas changé"
            raise
        except EngineError as exc:
            out["error"] = f"Le résumé a échoué : {exc}"
        except Exception:  # noqa: BLE001 - dit à l'écran, le détail au journal
            log.exception("Résumé de la conversation %s", cid)
        finally:
            self.turns.discard(task)
            self._local_turns.discard(busy)
            await self._set_activity(cid, {"active": False})
            await self.broker.broadcast({"type": "compacted", "conversation_id": cid, **out})
            self._start_auto()
        return out

    # Résumé automatique : sans rien montrer d'autre que le repère, et sans jamais faire attendre une réponse.
    def set_auto_compact(self, on: bool) -> None:
        self.auto_compact = on
        self.memory.kv_set("auto_compact", on)
        if not on:
            self._due.clear()
            self._pause_auto()

    def _pause_auto(self) -> None:
        """Le modèle local est demandé ailleurs : le résumé en cours s'arrête sans rien changer, et reprendra."""
        if self._auto is not None and not self._auto.done():
            self._auto.cancel()

    async def stop_auto(self) -> None:
        """Le PC va dormir ou libérer sa mémoire : le résumé en cours s'arrête, et la carte est rendue au retour. Il se
        fera après la prochaine réponse."""
        self._due.clear()
        self._auto_stops += 1
        if self._auto is not None and not self._auto.done():
            self._auto.cancel()
            await asyncio.wait({self._auto}, timeout=2)

    def _start_auto(self) -> None:
        if not self._due or not self.auto_compact or self._local_turns:
            return
        if self._auto is not None and not self._auto.done() and not self._auto.cancelling():
            return   # il lira la liste à jour
        self._auto = asyncio.create_task(self._auto_compact())
        self.turns.add(self._auto)
        self._auto.add_done_callback(self.turns.discard)

    async def _auto_compact(self) -> None:
        await asyncio.sleep(AUTO_PAUSE_S)
        while self._due:
            if (wait := self._voice_until - time.monotonic()) > 0:
                await asyncio.sleep(wait)
                continue   # une phrase a pu repousser l'heure, ou une conversation partir
            cid, mode = next(iter(self._due.items()))
            try:
                if await self._compact_if_full(cid, mode):
                    await self.broker.broadcast({"type": "compacted", "conversation_id": cid, "ok": True, "auto": True})
            except EngineError as exc:
                log.info("Résumé automatique remis à la prochaine réponse : %s", exc)
            except Exception:  # noqa: BLE001 - la conversation n'a pas changé
                log.exception("Résumé automatique de la conversation %s", cid)
            self._due.pop(cid, None)

    async def _compact_if_full(self, cid: str, mode: Mode) -> bool:
        if not self.memory.has_conversation(cid):
            return False
        if self.memory.get_meta(cid).get("private") and mode != Mode.PRIVE:
            return False
        usage = await self.context_usage(cid, mode)
        if usage["target"] != "local" or not usage["full"]:
            return False
        return bool((await self._compact_local(cid, mode, "", keep=int(usage["room"] * 0.4)))["ok"])

    async def _compact_claude(self, cid: str, focus: str) -> dict[str, Any]:
        meta = self.memory.get_meta(cid)
        session = meta.get("claude_session")
        if not session:
            return {"ok": False, "error": "Claude Code n'a encore rien lu dans cette conversation"}
        if meta.get("imported_from"):   # continuée dans le terminal entre-temps : la copie de Nova suit
            await asyncio.to_thread(ai_sessions.sync_claude_copy, session)
        project = meta.get("claude_project") or self.s.claude.default_project

        async def on_event(event: dict[str, Any]) -> None:
            if event.get("kind") == "session":
                self.memory.set_meta(cid, claude_session=event["session_id"], claude_project=project)

        out = await claude_delegate.compact_session(project, session, focus, on_event=on_event,
                                                    studio_mode=self.permission_mode)
        if out["ok"]:
            self.memory.add_message(cid, "assistant", "Claude Code a résumé sa session : il garde l'essentiel et "
                                    "retrouve de la place.", compaction.CLAUDE_SUMMARY)
        return out

    async def _compact_local(self, cid: str, mode: Mode, focus: str, keep: int | None = None) -> dict[str, Any]:
        """Résumé par le modèle local du mode choisi, jamais par une IA en ligne (conversation privée ou non). `keep` :
        résumé automatique, qui laisse les derniers échanges tels quels (en jetons) et ne s'annonce pas."""
        summary, after = self.memory.last_summary(cid)
        upto = self.memory.last_id(cid)
        history = self.memory.history(cid, 100_000, after)
        if keep is not None:
            start = compaction.tail_start(history, [_approx_tokens(m["content"]) for m in history], keep)
            upto = self.memory.history_ids(cid, after)[start - 1] if start else after
            history = history[:start]
        text = compaction.transcript(history)
        if len(text) < compaction.MIN_CHARS:
            return {"ok": False, "error": "Rien à résumer : ce qui s'est dit " +
                    ("depuis le dernier résumé " if summary else "") + "tient en quelques lignes"}
        route = await self.router.route(mode)
        if not route.engines:
            return {"ok": False, "error": f"{self.s.desktop.label} ne répond pas : le résumé attendra son réveil"}
        if route.engines[0].key == "mac" and not await self._ollama_up():
            return {"ok": False, "error": f"L'IA locale ({self.s.mac.label}) est coupée : allume-la dans Machines"}
        # Place d'un morceau : le contexte, moins la réponse, la consigne et le résumé en cours.
        room = max(int(min(e.num_ctx for e in route.engines) * 0.7) - 2048 - 1800 - _approx_tokens(focus), 1024)
        parts = compaction.split(text, room * 3)
        engine = route.engines[0]
        for i, part in enumerate(parts):
            if len(parts) > 1 and keep is None:
                await self._set_activity(cid, {"label": f"Nova résume la conversation ({i + 1} sur {len(parts)})"})
            written = ""
            async for ev in self.router.stream(route, compaction.request(part, summary, focus), None):
                if ev.kind == "engine" and ev.engine:
                    written, engine = "", ev.engine   # premier moteur, ou bascule : on repart de zéro
                elif ev.kind == "chunk" and ev.chunk:
                    written += ev.chunk.content
            if not written.strip():
                return {"ok": False, "error": f"{engine.label} n'a rien écrit : la conversation n'a pas changé"}
            summary = written.strip()
        self.memory.add_message(cid, "assistant", summary, compaction.SUMMARY, engine.model, touch=keep is None)
        self.memory.set_meta(cid, summary_upto=upto)
        return {"ok": True}

    # ------------------------------------------------------------------ boucle LLM + outils
    async def _context(
        self,
        text: str,
        cid: str,
        engine_label: str,
        num_ctx: int,
        history: list[dict[str, Any]] | None = None,
        spoken: bool = False,
        said: str = "",
    ) -> list[dict[str, Any]]:
        system = system_prompt(engine_label, self.permission_mode) + (SPOKEN_STYLE if spoken else "")
        if (wt := self._copy_of(self.memory.get_meta(cid))):
            system += f"\n{worktrees.note(wt)}\n"
        if history is None:
            summary, history = self._past(cid)
            system += summary
        else:
            history = [m for m in history if m.get("role") in {"user", "assistant"}][-self.s.agent.history_messages:]
        now = datetime.now()
        context = f"{JOURS[now.weekday()]} {now.day} {MOIS[now.month - 1]} {now.year}, {now:%H:%M}"
        if self.s.agent.rag_auto_inject and text:
            hits = await self.memory.search(text, top_k=self.s.agent.rag_top_k, min_score=self.s.agent.rag_min_score)
            if hits:
                snippets = "\n\n".join(f"[{h['path']}]\n{h['text']}" for h in hits)
                context += f". Extraits pertinents de la mémoire (cite le fichier si tu t'en sers) :\n{snippets}\n"
        budget = int(num_ctx * 0.7) - _approx_tokens(system) - _approx_tokens(context) - 2048 \
            - (_approx_tokens(text) if said and text != said else 0)
        kept = [dict(m) for m in trim_history(history, max(budget, 1024))]
        _asked(kept, said, text)
        # Contexte (date, mémoire) dans un message système juste avant la dernière question : collé à la
        # question, le modèle local le recopiait en fin de réponse.
        last_user = max((i for i, m in enumerate(kept) if m.get("role") == "user"), default=len(kept))
        kept.insert(last_user, {"role": "system", "content": f"Contexte : {context}"})
        return [{"role": "system", "content": system}, *kept]

    async def prime(self, mode: Mode, spoken: bool = True, greeting: str | None = None) -> float | None:
        self._pause_auto()   # quelqu'un va parler : la carte graphique est pour lui
        self._voice_until = time.monotonic() + VOICE_PAUSE_S
        self._start_auto()
        # Mode Privé : pas de préchauffage avec la consigne et les outils de Nova (le modèle sans filtre n'en voit
        # jamais).
        if mode in {Mode.CLAUDE, Mode.GEMINI, Mode.CODEX, Mode.ANTIGRAVITY, Mode.PRIVE}:
            return None
        route = await self.router.route(mode)
        if not route.engines:
            return None
        engine = route.engines[0]
        if self.s.agent.rag_auto_inject:
            try:
                await self.memory.search("Bonjour", top_k=1, min_score=1.0)
            except Exception as exc:  # noqa: BLE001
                log.warning("Préchauffage de la mémoire impossible : %s", exc)
        lead = [{"role": "assistant", "content": greeting}] if greeting else []
        seconds = 0.0
        for hello in ("Bonjour", "Salut"):
            messages = await self._context("", "", engine.label, engine.num_ctx, [*lead, {"role": "user", "content": hello}], spoken)
            seconds += await llm.prime(engine, messages, self.tools())
        return round(seconds, 2)

    async def _run_llm(
        self,
        text: str,
        cid: str,
        msg_id: str,
        route: Any,
        send: Sender,
        finish: Any,
        history: list[dict[str, Any]] | None = None,
        spoken: bool = False,
        auto: bool = False,
        said: str = "",
    ) -> None:
        first = route.engines[0]
        smallest_ctx = min(e.num_ctx for e in route.engines)
        messages = await self._context(text, cid, first.label, smallest_ctx, history, spoken, said)
        tools = self.tools()
        tool_ctx = {
            "permission_mode": self.permission_mode,
            "confirm_critical_external": self.confirm_critical_external,
            "session_allowed_tools": self._session_allowed.setdefault(cid, set()),
            "worktree": self._copy_in(cid),
        }
        engine = None
        content, tps = "", None
        full = ""  # texte affiché aux étapes précédentes (avant les appels d'outils) : enregistré avec la réponse
        await send({"type": "start", "message_id": msg_id, "conversation_id": cid, "engine": first.label, "model": first.model})
        # Place des messages : le contexte du plus petit moteur, moins les outils et 2048 tokens pour la réponse.
        budget = max(smallest_ctx - len(json.dumps(tools, ensure_ascii=False)) // 3 - 2048, smallest_ctx // 3)
        step, limit = 0, self.s.agent.max_steps
        last_step, repeats, ran = "", 0, 0
        added = 0   # messages de l'utilisateur arrivés pendant ce tour

        def for_other_ai() -> bool:
            """En Auto, un message ajouté qui nomme une IA (« @codex … ») lui est laissé : il part à la fin du tour."""
            return auto and any(classify_cloud_intent(skills.expand(self.memory, m["text"]), False, False)[0]
                                for m in self._added.get(cid) or [])

        async def read_added(note: bool) -> bool:
            """Messages envoyés pendant le tour, donnés au modèle à la suite de ce qu'il a fait. Ce qu'il a écrit
            jusque-là est gardé avant eux : la conversation se relit dans l'ordre."""
            nonlocal full, added, step, last_step, repeats
            items = [] if for_other_ai() else self._take_added(cid)
            if not items:
                return False
            if full.strip():
                self.memory.add_message(cid, "assistant", full.rstrip(), engine.label if engine else first.label,
                                        engine.model if engine else first.model)
            full, step, last_step, repeats = "", 0, "", 0
            if note:
                messages.append({"role": "system", "content": _ADDED})
            for item in items:
                messages.append({"role": "user", "content": skills.expand(self.memory, item["text"])})
                self.memory.add_message(cid, "user", item["text"])
            added += len(items)
            await send({"type": "user_added", "conversation_id": cid, "items": items})
            return True

        closing = ""  # raison de l'arrêt : la dernière étape se fait alors sans outils, pour un vrai bilan

        token = progress_sink.set(lambda ev: send({**ev, "message_id": msg_id}))
        try:
            while True:
                step += 1
                if not closing and limit > 0 and step > limit:
                    closing = f"(Pause après {limit} étapes d'outils : écris « continue » pour que je reprenne.)"
                if closing:
                    messages.append({"role": "system", "content": (
                        "Tu n'as plus d'outils pour cette demande. Réponds maintenant : ce qui est fait, ce que tu as "
                        "trouvé, et ce qui reste à faire.")})
                attempt = 0
                failure: EngineError | None = None
                while True:
                    content, tool_calls, tps = "", [], None
                    try:
                        # Nouvel essai : deux fois plus de patience, pour une étape vraiment longue.
                        async for ev in self.router.stream(route, messages, [] if closing else tools,
                                                           **({"patience": 2.0} if attempt else {})):
                            if ev.kind == "fallback":
                                await send({
                                    "type": "fallback", "message_id": msg_id,
                                    "from": ev.previous.label if ev.previous else "",
                                    "to": ev.engine.label if ev.engine else "", "reason": ev.reason,
                                })
                                # Le moteur suivant reprend l'étape de zéro : les appels d'outils du moteur tombé
                                # en route ne sont ni exécutés ni gardés (ils s'ajouteraient aux siens).
                                content, tool_calls, tps = "", [], None
                            elif ev.kind == "waiting" and ev.engine:
                                await self._set_activity(cid, {"label": f"Attend que {ev.engine.label} ait fini ailleurs",
                                                               "stage": "waiting"})
                            elif ev.kind == "engine":
                                engine = ev.engine
                                await send({"type": "engine", "message_id": msg_id, "engine": engine.label, "model": engine.model})
                            elif ev.kind == "chunk" and ev.chunk:
                                if ev.chunk.content:
                                    content += ev.chunk.content
                                    await send({"type": "token", "message_id": msg_id, "text": ev.chunk.content})
                                tool_calls.extend(ev.chunk.tool_calls)
                                if ev.chunk.done:
                                    tps = ev.chunk.tokens_per_s
                    except EngineError as exc:
                        attempt += 1
                        # Moteur injoignable avant toute commande : dit tout de suite, il est sans doute éteint.
                        if attempt > _ENGINE_RETRIES or not (exc.stalled or ran):
                            failure = exc
                            break
                        if not exc.stalled:
                            await asyncio.sleep(5 * attempt)   # Ollama planté : le temps qu'il redémarre
                        label = engine.label if engine else first.label
                        await send({"type": "fallback", "message_id": msg_id, "from": label, "to": label,
                                    "reason": f"{exc} : étape relancée ({attempt}/{_ENGINE_RETRIES})"})
                        continue
                    break
                if failure is not None:
                    msg = f"Aucun moteur n'a pu répondre : {failure}"
                    if ran:
                        msg += (f"\n\nCe qui est déjà fait ({ran} commande{'s' if ran > 1 else ''}) reste fait : écris "
                                "« continue » pour que je reprenne.")
                    if failure.stalled and any(e.key == "mac" for e in route.engines):
                        msg += await _memory_hint()
                    await send({"type": "token", "message_id": msg_id, "text": ("\n\n" if content else "") + msg})
                    await finish(full + content + ("\n\n" if content else "") + msg, "Erreur")
                    return

                if engine is not None:
                    route.engines = [engine, *[e for e in route.engines if e.key != engine.key]]

                if closing:
                    note = ("\n\n" if content.strip() else "") + closing
                    await send({"type": "token", "message_id": msg_id, "text": note})
                    content += note
                if not closing and not tool_calls and self._added.get(cid) and not for_other_ai():
                    # Réponse finie, un message l'attendait : elle est gardée, et Nova continue avec lui.
                    messages.append({"role": "assistant", "content": content})
                    full += content
                    await read_added(note=False)
                    fit_tool_context(messages, budget, added)
                    continue
                if closing or not tool_calls:
                    await finish(full + content, engine.label if engine else "?", engine.model if engine else "", tps)
                    return

                messages.append({"role": "assistant", "content": content, "tool_calls": tool_calls})
                results: list[str] = []
                for call in tool_calls:
                    fn = call.get("function") or {}
                    if fn.get("name") == explore.NAME and explore.NAME in self.s.agent.local_tools:
                        result = await self._explore(
                            fn.get("arguments") or {}, route, tool_ctx, msg_id, send,
                            lambda: bool(self._added.get(cid)) and not for_other_ai())
                    else:
                        result = await self._execute_tool(fn.get("name", ""), fn.get("arguments") or {}, tool_ctx, msg_id,
                                                          send)
                    messages.append({"role": "tool", "tool_name": fn.get("name", ""), "content": result})
                    ran += 1
                    results.append(_SECONDS.sub("", result))   # la durée change à chaque fois
                this_step = json.dumps([[c.get("function") for c in tool_calls], results], ensure_ascii=False)
                repeats = repeats + 1 if this_step == last_step else 1
                last_step = this_step
                if repeats >= _REPEAT_STOP:
                    closing = "(Arrêt : la même commande donnait toujours le même résultat.)"
                elif repeats == _REPEAT_WARN:
                    messages.append({"role": "system", "content": (
                        f"Tu viens de lancer {repeats} fois la même commande, avec le même résultat : change "
                        "d'approche, ou réponds avec ce que tu sais.")})
                if content:
                    full += content + "\n\n"
                    await send({"type": "token", "message_id": msg_id, "text": "\n\n"})
                if await read_added(note=True):
                    closing = ""
                fit_tool_context(messages, budget, added)
        finally:
            progress_sink.reset(token)

    async def _explore(self, raw_args: Any, route: Any, ctx: dict[str, Any], msg_id: str, send: Sender,
                       added: Callable[[], bool] = lambda: False) -> str:
        """Sous-agent en lecture seule : même modèle, son propre contexte. Ses étapes s'affichent sur une seule ligne, et
        seule sa conclusion revient dans la conversation. `added` : l'utilisateur a écrit entre-temps, il conclut avec
        ce qu'il a et l'assistante lit le message."""
        try:
            task = parse_args(explore.SPEC, raw_args)["task"].strip()
        except Exception as exc:  # noqa: BLE001 - rendu au modèle, qui corrige son appel
            return json.dumps({"error": f"Arguments invalides : {exc}"}, ensure_ascii=False)
        card = {"type": "tool", "message_id": msg_id, "name": explore.NAME}
        started = time.perf_counter()
        await send({**card, "state": "running", "args": {"task": task}, "risk": "read"})
        reads = 0

        async def say(text: str) -> None:
            await send({**card, "state": "progress", "text": text})

        async def show(name: str, args: Any) -> None:
            label = _tool_label(name, args if isinstance(args, dict) else {})
            await say(f"{label} ({reads + 1})" if reads else label)

        async def quiet(_ev: dict[str, Any]) -> None:
            return None   # ni carte ni progression par lecture : la ligne du sous-agent suffit

        token = progress_sink.set(quiet)
        try:
            system = explore.prompt() + (f"\n{worktrees.note(ctx['worktree'])}\n" if ctx.get("worktree") else "")
            messages: list[dict[str, Any]] = [{"role": "system", "content": system}, {"role": "user", "content": task}]
            names = explore.allowed(self.s.agent.local_tools)
            tools = [REGISTRY[n].openai_schema() for n in names]
            smallest = min(e.num_ctx for e in route.engines)
            budget = max(smallest - len(json.dumps(tools, ensure_ascii=False)) // 3 - 2048, smallest // 3)
            step, repeats, last = 0, 0, ""
            while True:
                step += 1
                closing = step > explore.MAX_STEPS or repeats >= _REPEAT_WARN or (step > 1 and added())
                if closing:
                    messages.append({"role": "system", "content": explore.CLOSE})
                content, calls = await self._explore_step(route, messages, [] if closing else tools, say)
                if closing or not calls:
                    break
                messages.append({"role": "assistant", "content": content, "tool_calls": calls})
                results = []
                for call in calls:
                    fn = call.get("function") or {}
                    name, args = str(fn.get("name") or ""), fn.get("arguments") or {}
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except ValueError:
                            args = {}
                    await show(name, args)
                    if (wt := ctx.get("worktree")) and isinstance(args, dict):
                        args = _in_copy(wt, name, args)
                    why = explore.refusal(name, args, names)
                    # La politique du Studio s'applique ensuite comme pour l'assistante (en Demander, elle demande).
                    result = json.dumps({"error": why}, ensure_ascii=False) if why else \
                        await self._execute_tool(name, args, {**ctx, "worktree": None}, msg_id, quiet)
                    messages.append({"role": "tool", "tool_name": name, "content": result})
                    reads += not why
                    results.append(_SECONDS.sub("", result))
                this = json.dumps([[c.get("function") for c in calls], results], ensure_ascii=False)
                repeats, last = repeats + 1 if this == last else 1, this
                fit_tool_context(messages, budget)
            conclusion = content.strip()
            result = (f"Conclusion du sous-agent ({reads} lecture{'s' if reads > 1 else ''}) :\n"
                      f"{conclusion[:explore.MAX_CONCLUSION]}" if conclusion
                      else json.dumps({"error": "Le sous-agent n'a rien conclu : fais la recherche toi-même."},
                                      ensure_ascii=False))
        except EngineError as exc:
            result = json.dumps({"error": f"Le sous-agent s'est arrêté ({exc}) : fais la recherche toi-même."},
                                ensure_ascii=False)
        finally:
            progress_sink.reset(token)
        await send({**card, "state": "done", "ms": int((time.perf_counter() - started) * 1000), "preview": result[:2000]})
        return result

    async def _explore_step(self, route: Any, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                            say: Callable[[str], Awaitable[None]]) -> tuple[str, list[dict[str, Any]]]:
        """Une étape du sous-agent, relancée comme celles de l'assistante quand le moteur se tait ou s'arrête."""
        attempt = 0
        while True:
            content, calls, engine, waited = "", [], None, False
            try:
                async for ev in self.router.stream(route, messages, tools, **({"patience": 2.0} if attempt else {})):
                    if ev.kind == "waiting" and ev.engine:
                        waited = True
                        await say(f"attend que {ev.engine.label} ait fini ailleurs")
                    elif ev.kind == "fallback" and ev.engine:
                        content, calls = "", []   # un autre moteur reprend l'étape de zéro
                        await say(f"continue avec {ev.engine.label}")
                    elif ev.kind == "engine":
                        engine, content, calls = ev.engine, "", []
                        if waited:
                            await say("reprend sa recherche")
                    elif ev.kind == "chunk" and ev.chunk:
                        content += ev.chunk.content
                        calls.extend(ev.chunk.tool_calls)
                if engine is not None:   # celui qui répond passe devant, pour la suite et pour l'assistante
                    route.engines = [engine, *[e for e in route.engines if e.key != engine.key]]
                return content, calls
            except EngineError as exc:
                attempt += 1
                if attempt > _ENGINE_RETRIES:
                    raise
                await say(f"étape relancée ({attempt} sur {_ENGINE_RETRIES})")
                if not exc.stalled:
                    await asyncio.sleep(5 * attempt)

    async def _execute_tool(self, name: str, raw_args: Any, ctx: dict[str, Any], msg_id: str, send: Sender) -> str:
        spec = REGISTRY.get(name) or mcp_hub.specs.get(name)
        if spec is None:
            return json.dumps({"error": f"Outil inconnu : {name}"})
        if (wt := ctx.get("worktree")) and isinstance(raw_args, dict):
            raw_args = _in_copy(wt, name, raw_args)
        try:
            args = parse_args(spec, raw_args)
        except Exception as exc:  # noqa: BLE001
            return json.dumps({"error": f"Arguments invalides : {exc}"}, ensure_ascii=False)
        await send({"type": "tool", "message_id": msg_id, "name": name, "state": "pending", "args": args, "risk": spec.risk})
        # Actualise la politique courante au cas où l'utilisateur l'a changée en direct
        ctx["permission_mode"] = self.permission_mode
        ctx["confirm_critical_external"] = self.confirm_critical_external
        reason = spec.confirmation_reason(args, ctx)
        if reason:
            dec = await self.broker.ask(name, args, reason, risk=spec.risk, destructive=spec.destructive(args, reason))
            if not dec.approved:
                await send({"type": "tool", "message_id": msg_id, "name": name, "state": "denied"})
                return json.dumps({"error": "L'utilisateur a refusé cette action."}, ensure_ascii=False)
            # Un secret (coffre de mots de passe) ou une action externe critique se valide à chaque fois.
            if dec.always_session and spec.risk not in ("external_critical", "secret"):
                ctx["session_allowed_tools"].add(spec.session_key(reason))
            if isinstance(spec, McpToolSpec) and mcp_hub.specs.get(name) is not spec:
                # Connecteur coupé ou relancé pendant la validation : l'appel n'est pas envoyé.
                await send({"type": "tool", "message_id": msg_id, "name": name, "state": "denied"})
                return json.dumps({"error": "Ce connecteur a été coupé ou relancé entre-temps : réessaie."},
                                  ensure_ascii=False)
        await send({"type": "tool", "message_id": msg_id, "name": name, "state": "running"})
        started = time.perf_counter()
        if isinstance(spec, McpToolSpec):
            try:
                result = await spec.func(**args)
            except Exception as exc:  # noqa: BLE001
                result = json.dumps({"error": f"{type(exc).__name__} : {exc}"}, ensure_ascii=False)
        else:
            # delegate_to_claude_code et delegate_to_gemini suivent le mode du Studio (Demander : leurs éditions
            # passent aussi par la validation).
            mode_token = current_permission_mode.set(self.permission_mode)
            try:
                result = await call_tool(name, args)
            finally:
                current_permission_mode.reset(mode_token)
        await send({
            "type": "tool", "message_id": msg_id, "name": name, "state": "done",
            "ms": int((time.perf_counter() - started) * 1000), "preview": result[:400],
        })
        return result[:24000]

    # ------------------------------------------------------------------ actions de Claude Code
    async def decide_external(self, tool_name: str, args: dict[str, Any], origin: str = "Claude",
                              conversation_id: str | None = None, cwd: str | None = None) -> tuple[bool, str]:
        """Politique du Studio appliquée aux outils de Claude Code (via nova-permission). `cwd` : dossier de
        travail de Claude (~ par défaut) ; un chemin relatif ou une recherche sans dossier (« cat .ssh/config »,
        « rg KEY ») part de là."""
        short = tool_name.split("__")[-1]
        reason: str | None = None
        overwrite: str | None = None
        command = str(args.get("command", "")) if tool_name == "Bash" else ""
        url = args.get("url")
        base = _claude_dir(cwd)
        doubt: tuple[str, bool] | None = None
        protected = False
        if (tool_name in _CLAUDE_READ and (secret := _secret_path_in(args, tool_name, base))) or (
                tool_name == "Bash" and (secret := _secret_word_in(command, base) or _secret_cd(command, base))):
            # Une clé lue sans validation pourrait partir ensuite dans une adresse web (« cat ~/.ssh/id_ed25519 »).
            risk, reason = "secret", f"{origin} veut lire un fichier sensible : {secret}"
        elif tool_name == "WebFetch" or (tool_name.startswith("mcp__") and isinstance(url, str) and url.strip()
                                          and not _CRITICAL.search(short)):
            # L'adresse demandée peut emporter des données lues plus tôt (clé, mail) : jamais une lecture libre, ni
            # par WebFetch ni par le navigateur (mcp__playwright__browser_navigate).
            risk, reason = "write_local", f"{origin} veut ouvrir {str(url or '')[:200]}"
        elif tool_name in _CLAUDE_READ or (tool_name.startswith("mcp__") and _READ.search(short)):
            risk = "read"
        elif tool_name.startswith("mcp__") and _CRITICAL.search(short):
            risk = "external_critical"
        elif (overwrite := _nova_overwrite(tool_name, short, args)):
            # Note de la mémoire écrasée par Claude (mcp__nova-memory__memory_write en mode overwrite) : perte
            # définitive, comme pour l'assistant de Nova.
            risk, reason = "write_local", f"{origin} : {overwrite}"
        elif tool_name.startswith("mcp__playwright__") and not _playwright_read(short, args):
            # Code lancé dans la page, clic, saisie, nouvel onglet : peut changer de page et emporter des données
            # sans argument url (« location.href = … » dans browser_evaluate).
            risk, reason = "write_local", f"{origin} veut agir dans le navigateur : {short}"
        elif tool_name == "Bash":
            # Le Bash de Claude Code ne passe pas par le bac à sable de Nova : sort -o, sed w, tree -o écrivent.
            # Sûr par défaut : une commande que Nova ne comprend pas entièrement (variable, `…`, « \ », cd, variable
            # posée devant, redirection autre que vers /dev/null) est validée aussi (_bash_doubt).
            why = macos_tools.classify_shell(command, sandboxed=False, cd_followed=True)
            doubt = _bash_doubt(command, base)
            risk = "write_local"
            if why and (_is_destructive_shell(why, command) or doubt is None or doubt[1]):
                reason = why
            else:
                reason = doubt[0] if doubt else why
        elif tool_name in _CLAUDE_WRITE and (target := _write_target(args, base)) is not None and \
                (why_write := _write_reason(target, base)):
            # acceptEdits laisse Claude écrire sans rien demander dans son dossier : ce qui sort de ce dossier, ou
            # vise un fichier qui lance du code ou règle Nova (~/.zshrc, LaunchAgents, .git/hooks…), est validé.
            risk, reason = "write_local", f"{origin} veut modifier {target} ({why_write})"
            protected = why_write != _OUTSIDE
        else:
            risk = "write_local"

        # Seules une commande Bash et l'écrasement d'une note se relisent comme destructifs : une adresse
        # (« …/permissions ») ou un chemin dans la raison ne dit rien de ce qui est effacé.
        destructive = (tool_name == "Bash" and bool(reason) and _is_destructive_shell(str(reason), command)) \
            or bool(overwrite)
        # « Toujours » vaut pour cet outil de Claude jusqu'à la fin de la conversation, comme pour run_shell : ni
        # pour un secret, ni pour une action externe critique, ni pour une commande destructive, ni pour une commande
        # dont Nova ne peut pas vérifier les chemins (« cat $HOME/.ssh/config », « cd $X && cat config »).
        key = f"{origin}·{tool_name}"
        # Un fichier protégé (rc du shell, LaunchAgents, hooks de git…) est validé à chaque fois.
        lasting = risk not in {"secret", "external_critical"} and not (doubt and not doubt[1]) and not protected
        allowed = self._session_allowed.setdefault(conversation_id, set()) if conversation_id else set()
        if lasting and not destructive and key in allowed:
            return True, ""
        if self.permission_mode == "unrestricted":
            needed = self.confirm_critical_external and (risk == "external_critical" or destructive)
        elif self.permission_mode == "auto":
            # Comme run_shell en Auto : toute commande qui n'est pas une lecture seule (réseau compris) est validée.
            # (npm test, npm run et make de claude.allowed_tools sont passés à --allowedTools par run_claude hors
            # mode Demander : Claude Code les lance sans passer par ici.)
            needed = risk == "external_critical" or bool(reason)
        else:
            needed = risk != "read"
        if not needed:
            return True, ""
        dec = await self.broker.ask(f"{origin} · {tool_name}", args, reason or f"{origin} veut lancer {tool_name}", risk=risk,
                                    conversation_id=conversation_id, destructive=destructive)
        if dec.approved and getattr(dec, "always_session", False) and lasting and conversation_id:
            allowed.add(key)
        return dec.approved, "" if dec.approved else "Refusé depuis Nova."


def _after_copy(meta: dict[str, Any]) -> str | None:
    """Projet d'une copie fusionnée ou jetée : la suite de la conversation y travaille, avec n'importe quelle IA."""
    wt = meta.get("worktree")
    if not isinstance(wt, dict) or wt.get("state") == "open":
        return None
    here = Path(wt["repo"]) / wt.get("sub", "")
    return str(here) if here.is_dir() else None


_PATH_ARG = re.compile(r"path|dir|file|folder|root|cwd|^(?:src|dst|source|destination)$", re.IGNORECASE)


def _in_copy(wt: dict[str, Any], name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Commande du modèle local dans une conversation qui a sa copie de travail : elle part de la copie, et un chemin
    du projet d'origine y est traduit."""
    here = str(worktrees.workdir(wt))
    if name == "run_shell":
        cwd = str(args.get("cwd") or "").strip()
        return {**args, "cwd": here if cwd in {"", "~", "."} else worktrees.translate(wt, cwd),
                "command": worktrees.localize(wt, str(args.get("command") or ""))}
    if name in {"delegate_to_claude_code", "delegate_to_gemini"}:
        key = "project_path" if name == "delegate_to_claude_code" else "working_dir"
        return {**args, key: here, "task": worktrees.localize(wt, str(args.get("task") or ""))}
    def moved(v: Any, key: str) -> Any:
        if isinstance(v, str):   # un texte libre qui commence par un chemin n'en est pas un
            return worktrees.translate(wt, v) if _PATH_ARG.search(key) and worktrees.is_path(v) else v
        if isinstance(v, list):
            return [moved(x, key) for x in v]
        return {k: moved(x, k) for k, x in v.items()} if isinstance(v, dict) else v

    return {k: moved(v, k) for k, v in args.items()}


def _pick_project(cited: str | None, saved: str | None, default: str) -> str:
    """Dossier où travaille l'IA de code. Un chemin cité dans le projet de la session en cours (« corrige
    …/projet/src/app.py ») ne la fait pas repartir dans ce sous-dossier sans son historique."""
    if cited and saved:
        try:
            if Path(cited).expanduser().resolve().is_relative_to(Path(saved).expanduser().resolve()):
                return saved
        except (OSError, ValueError):
            pass
    return cited or saved or default


_CLAUDE_READ = {"Read", "Glob", "Grep", "LS", "WebSearch", "TodoWrite", "Task", "NotebookRead"}
# Outils d'édition de fichiers de Claude Code (acceptEdits les laisse écrire sans demander dans son dossier).
_CLAUDE_WRITE = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
_OUTSIDE = "hors de son dossier de travail"
# Fichiers lus par le shell à chaque ouverture : y écrire lance du code plus tard, hors de toute validation.
_SHELL_RC = set(_SHELL_RC_FILES)


def _write_target(args: dict[str, Any], base: Path | None) -> Path | None:
    """Fichier visé par Write, Edit, MultiEdit ou NotebookEdit, liens symboliques suivis (None s'il manque)."""
    raw = args.get("file_path") or args.get("notebook_path") or args.get("path")
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return _path(raw, base).resolve()
    except (OSError, RuntimeError, ValueError):
        return _path(raw, base)


def _write_reason(target: Path, base: Path | None) -> str | None:
    """Pourquoi une écriture de Claude doit être validée même en Auto (None : écriture libre dans son dossier)."""
    key = _key(target)
    home = _key(Path.home().resolve())
    parts = list(key)
    name = parts[-1] if parts else ""
    if (name in _SHELL_RC and key[:-1] == home) or key[:len(home) + 2] == (*home, ".config", "fish"):
        return "fichier de démarrage du shell"
    if any(key[:len(d)] == d for d in (_key(Path(p).expanduser().resolve()) for p in
                                       ("~/Library/LaunchAgents", "/Library/LaunchAgents", "/Library/LaunchDaemons"))):
        return "lancement automatique"
    if any(parts[i] == ".git" and parts[i + 1] in {"hooks", "config"} for i in range(len(parts) - 1)):
        return "hooks et réglages de git"
    if ".claude" in parts[:-1]:
        return "réglages de Claude"
    if name == "config.local.yaml":
        return "réglages de Nova"
    try:
        data = _key(Path(settings.data_path).expanduser().resolve())
    except (OSError, RuntimeError):
        data = None
    if data and key[:len(data)] == data:
        return "données de Nova"
    if base is None:
        return None   # dossier inconnu (jamais par /api/agent-permission, qui prend sinon claude.default_project)
    try:
        root = _key(base.resolve())
    except (OSError, RuntimeError):
        root = _key(base)
    return None if key[:len(root)] == root and len(key) > len(root) else _OUTSIDE
# Outils du navigateur Playwright qui ne font que lire la page ouverte : libres en Auto.
_PLAYWRIGHT_READ = {"browser_snapshot", "browser_take_screenshot", "browser_console_messages",
                    "browser_network_requests", "browser_wait_for", "browser_resize", "browser_close"}


def _nova_overwrite(tool_name: str, short: str, args: dict[str, Any]) -> str | None:
    """Raison « Écraser … » d'un outil de Nova servi à Claude par MCP (nova-memory) qui écrase un fichier."""
    spec = REGISTRY.get(short)
    if not tool_name.startswith("mcp__nova-") or short not in _OVERWRITE_TOOLS or spec is None \
            or not callable(spec.confirm):
        return None
    try:
        why = spec.confirm(args, {})
    except Exception:  # noqa: BLE001 - arguments mal formés : refusés à l'exécution
        return None
    return why if why and str(why).startswith("Écraser") else None


def _playwright_read(short: str, args: dict[str, Any]) -> bool:
    return short in _PLAYWRIGHT_READ or (short == "browser_tabs" and args.get("action") == "list")


# Git Bash (le Bash de Claude Code sous Windows) et Cygwin écrivent « /c/Users/_test » pour « C:/Users/_test ».
_POSIX_DRIVE = re.compile(r"^/(?:cygdrive/)?([A-Za-z])(?=[\\/]|$)")


def _native(raw: str) -> str:
    """Sous Windows, « /c/Users/_test » ou « /cygdrive/c/Users/_test » devient « C:/Users/_test »."""
    if oskit.IS_WIN and (m := _POSIX_DRIVE.match(raw)):
        return f"{m.group(1).upper()}:/" + raw[m.end():].lstrip("\\/")
    return raw


def _claude_dir(cwd: str | None) -> Path | None:
    """Dossier de travail de Claude donné par nova-permission (None s'il est inconnu)."""
    if not cwd or not cwd.strip():
        return None
    base = expand(_native(cwd.strip()))
    return base if base.is_absolute() else None


def _path(raw: str, base: Path | None) -> Path:
    """Chemin désigné par un mot de Claude : un chemin relatif part de `base`, son dossier de travail."""
    path = expand(_native(raw.strip()))
    return path if path.is_absolute() or base is None else base / path


# Fichiers de secrets : leur lecture par Claude passe par une validation, même en mode Auto.
_SECRET_NAME = re.compile(
    r"(?:^|[\\/])(?:\.env(?!\.(?:example|sample|template|dist)$)(?:\.[\w.-]+)?|[\w.-]+\.env|"
    r"id_(?:rsa|dsa|ecdsa|ed25519)(?:\.pub)?|[\w.-]+\.(?:pem|key|p12|pfx)|"
    r"\.netrc|\.npmrc|\.pypirc|credentials(?:\.json)?|config\.local\.yaml|power_token|app_token)$",
    re.I,
)


def _secret_dirs() -> list[Path]:
    home = Path.home()
    return [settings.data_path, home / ".ssh", home / ".gnupg", home / ".aws", home / ".config" / "gh",
            home / "Library" / "Keychains", home / ".password-store"]


# Noms types que pourrait viser un motif de fichiers (« *.env », « **/*.pem », « id_* ») passé à Grep.
_SECRET_SAMPLES = (".env", ".env.local", "cloud.env", "id_rsa", "id_ed25519", "cle.pem", "cle.key", "cert.p12",
                   ".netrc", ".npmrc", ".pypirc", "credentials", "credentials.json", "config.local.yaml",
                   "power_token", "app_token")


# Variables d'environnement d'un processus sous Linux (« cat /proc/self/environ ») : les clés passées à Claude.
_PROC_ENVIRON = re.compile(r"(?:^|/)proc/[^/]+/(?:task/[^/]+/)?environ$")


def _key(path: Path) -> tuple[str, ...]:
    """Morceaux d'un chemin pour le comparer à un dossier de secrets : sans la casse (« ~/.SSH » est ~/.ssh sur
    macOS et Windows) ni le préfixe /System/Volumes/Data de macOS (le même dossier sous un autre nom)."""
    text = path.as_posix()
    if text.startswith("/System/Volumes/Data/"):
        text = text[len("/System/Volumes/Data"):]
    return tuple(part.casefold() for part in Path(text).parts)


def _is_secret_path(raw: str, base: Path | None = None) -> bool:
    raw = raw.strip()
    if not raw:
        return False
    if _SECRET_NAME.search(raw.rstrip("/\\")) or _PROC_ENVIRON.search(raw.replace("\\", "/")):
        return True
    try:
        path = _path(raw, base)
        if _PROC_ENVIRON.search(path.as_posix()):
            return True
        path = path.resolve()
        if _PROC_ENVIRON.search(path.as_posix()):
            return True
    except (OSError, RuntimeError, ValueError):
        return False
    key = _key(path)
    for folder in _secret_dirs():
        try:
            dirs = _key(folder.resolve())
        except (OSError, RuntimeError):
            continue
        if key[:len(dirs)] == dirs:
            return True
    return False


_BRACE_LIMIT = 256


def _brace_variants(raw: str) -> list[str] | None:
    """Variantes d'un mot après l'expansion d'accolades du shell (« .{ssh,aws} », « {a..c} »), ou None s'il y en
    a trop. Des accolades sans virgule ni « .. » (« {} ») restent telles quelles."""
    done: list[str] = []
    todo = [raw]
    while todo:
        o = todo.pop()
        m = re.search(r"\{([^{}]*)\}", o)
        if not m:
            done.append(o.replace("\0", "{").replace("\1", "}"))
            continue
        body = m.group(1)
        seq = re.fullmatch(r"(-?\d+|[A-Za-z])\.\.(-?\d+|[A-Za-z])(?:\.\.-?\d+)?", body)
        if "," in body:
            parts = body.split(",")
        elif seq and seq.group(1).lstrip("-").isdigit() == seq.group(2).lstrip("-").isdigit():
            a, b = seq.group(1), seq.group(2)
            if a.lstrip("-").isdigit():
                lo, hi = sorted((int(a), int(b)))
                if hi - lo >= _BRACE_LIMIT:
                    return None
                parts = [str(n) for n in range(lo, hi + 1)]
            else:
                lo, hi = sorted((ord(a), ord(b)))
                parts = [chr(n) for n in range(lo, hi + 1)]
        else:
            parts = ["\0" + body + "\1"]  # accolades littérales
        todo += [o[:m.start()] + part + o[m.end():] for part in parts]
        if len(todo) + len(done) > _BRACE_LIMIT:
            return None
    return done


def _secret_glob(raw: str) -> bool:
    """Motif de fichiers qui vise des secrets : « *.env » oui, « * » ou « *.py » non."""
    last = re.split(r"[\\/]", raw.strip())[-1]
    if not re.sub(r"[*?\[\]{},]", "", last):
        return False
    options = _brace_variants(last) or [last]  # {env,pem} : chaque variante
    return any(fnmatch.fnmatchcase(name, o) for o in options for name in _SECRET_SAMPLES)


def _secret_path_in(args: dict[str, Any], tool_name: str = "", base: Path | None = None) -> str | None:
    """Premier chemin des arguments d'un outil de lecture de Claude qui vise un secret, sinon None. Le « pattern »
    de Grep est une expression cherchée dans le contenu, pas un chemin : seul celui de Glob est lu comme tel.
    `base` : dossier de travail de Claude, d'où partent les chemins relatifs et Grep sans « path »."""
    keys = ("file_path", "path", "notebook_path", "glob") + (("pattern",) if tool_name != "Grep" else ())
    for key in keys:
        raw = args.get(key)
        if not isinstance(raw, str) or not raw.strip():
            continue
        if _is_secret_path(raw, base) or (key in {"glob", "pattern"} and _secret_glob_path(raw, base=base)):
            return raw
        if tool_name == "Grep" and key == "path" and _holds_secret(raw, base):
            # Grep sur ~ ou / : la recherche descend dans ~/.ssh ou le dossier de données.
            return raw
    path = args.get("path")
    if tool_name == "Grep" and base is not None and not (isinstance(path, str) and path.strip()) \
            and _holds_secret(str(base)):
        return str(base)   # Grep sans dossier parcourt le dossier de travail de Claude (~ par défaut)
    return None


_GLOB_CHARS = re.compile(r"[*?\[]")


def _holds_secret(raw: str, base: Path | None = None) -> bool:
    """Chemin d'un dossier qui contient un dossier de secrets, ou ce dossier lui-même : une recherche récursive
    qui part de là les lit. Un chemin relatif part de `base` (dossier de Claude) ; sans `base`, il est ignoré."""
    try:
        path = _path(raw, base)
        if not path.is_absolute():
            return False
        path = path.resolve()
    except (OSError, RuntimeError, ValueError):
        return False
    key = _key(path)
    for folder in _secret_dirs():
        try:
            dirs = _key(folder.resolve())
        except (OSError, RuntimeError):
            continue
        if dirs[:len(key)] == key:
            return True
    return False


def _secret_glob_path(raw: str, recursive: bool = False, base: Path | None = None) -> bool:
    """Motif de chemin qui peut désigner un secret : nom de secret (« *.pem », « id_* »), dossier caché désigné par
    un motif (« ~/.s?h/… », « .*/… »), ou motif absolu dont les dossiers peuvent mener dans un dossier de secrets
    (« ~/Library/*/login.keychain-db »). `recursive` : le motif est la racine d'une recherche récursive, un
    dossier parent d'un dossier de secrets suffit (« grep -r x ~/* »). Les accolades du shell sont développées
    d'abord : « ~/.{ssh,aws}/* » vaut « ~/.ssh/* » et « ~/.aws/* ». Un motif relatif part de `base`."""
    raw = _native(raw.strip())
    if "{" in raw:
        variants = _brace_variants(raw)
        if variants is None:   # trop de variantes pour les lire : un chemin compte comme un secret possible
            return bool(re.search(r"[\\/~]", raw))
        if variants != [raw]:
            return any(_is_secret_path(v, base) or (recursive and _holds_secret(v, base))
                       or _secret_glob_path(v, recursive, base) for v in variants)
    if not _GLOB_CHARS.search(raw):
        return False
    if not recursive and _secret_glob(raw):
        return True
    parts = [p for p in re.split(r"[\\/]", raw) if p]
    if any(p.startswith(".") and _GLOB_CHARS.search(p) for p in (parts if recursive else parts[:-1])):
        return True
    try:
        pattern = expand(raw)
        if not pattern.is_absolute() and base is not None:
            pattern = Path(glob.escape(str(base))) / pattern   # le nom du dossier de Claude n'est pas un motif
    except (OSError, RuntimeError, ValueError):
        return False
    if not pattern.is_absolute():
        return False
    pat = _key(pattern)
    for folder in _secret_dirs():
        try:
            dirs = _key(folder.resolve())
        except (OSError, RuntimeError):
            continue
        if (recursive or len(pat) >= len(dirs)) and all(
                fnmatch.fnmatchcase(d, p) and (p.startswith(".") or not d.startswith("."))
                for d, p in zip(dirs, pat, strict=False)):
            return True
    return False


# Recherches dans le contenu des fichiers : le premier argument est le motif cherché (pas un fichier lu), sauf
# avec -e / -f. Options suivies d'une valeur, et options longues sans valeur connues : une autre option longue
# sans « = » rend la lecture incertaine, et le motif est alors vérifié comme les autres mots. Une option longue
# n'est comptée comme suivie d'une valeur que si la valeur est obligatoire dans toutes les variantes du
# programme : « --context » est facultatif pour le grep de macOS, « --sort » pour ugrep (le grep du Bash de
# Claude Code), le motif serait sinon pris pour leur valeur.
_SEARCH_VALUE_SHORT = {"grep": "efABCmdD", "rg": "efgtTmABCMjEr"}
_GREP_VALUE_LONG = {"--regexp", "--file", "--after-context", "--before-context", "--max-count", "--directories",
                    "--devices", "--include", "--exclude", "--exclude-dir", "--exclude-from", "--label",
                    "--binary-files", "--encoding"}
_SEARCH_VALUE_LONG = {"grep": _GREP_VALUE_LONG,
                      "rg": _GREP_VALUE_LONG | {"--context", "--glob", "--iglob", "--type", "--type-not",
                                                "--max-depth", "--ignore-file", "--replace", "--threads",
                                                "--max-columns", "--sort", "--sortr", "--engine", "--max-filesize",
                                                "--type-add", "--type-clear", "--colors", "--dfa-size-limit",
                                                "--regex-size-limit", "--path-separator", "--context-separator",
                                                "--field-match-separator", "--field-context-separator"}}
_SEARCH_FLAG_LONG = {"--recursive", "--dereference-recursive", "--line-number", "--ignore-case", "--word-regexp",
                     "--line-regexp", "--count", "--files-with-matches", "--files-without-match", "--only-matching",
                     "--no-filename", "--with-filename", "--invert-match", "--fixed-strings", "--extended-regexp",
                     "--perl-regexp", "--basic-regexp", "--quiet", "--silent", "--no-messages", "--null", "--text",
                     "--hidden", "--no-ignore", "--follow", "--smart-case", "--case-sensitive", "--multiline",
                     "--no-heading", "--heading", "--vimgrep", "--json", "--no-line-number", "--search-zip",
                     "--unrestricted", "--color", "--colour"}


# ---------------------------------------------------------------- Bash de Claude : découpage comme le shell
# Les commandes Bash de Claude sont lues mot à mot, comme le shell les découpe : guillemets retirés, opérateurs
# (« && », « | », « ; ») notés à part, redirections (« 2>/dev/null », « < .env ») sorties des mots de la commande.
# Un opérateur est rangé dans la liste des mots sous la forme « \0&& » : un mot entre guillemets (« grep -r '|' ~ »)
# n'est jamais pris pour un opérateur.
_REDIRECT_OPS = ("&>>", "<<<", "<<-", "<<", ">>", "<>", ">|", ">&", "<&", "&>", ">", "<")
_CONTROL_OPS = ("&&", "||", ";;", "|&", ";", "|", "&", "(", ")")
_OPS = tuple(sorted(_REDIRECT_OPS + _CONTROL_OPS, key=len, reverse=True))


@dataclass
class _Word:
    text: str = ""            # mot sans ses guillemets
    op: str = ""              # opérateur (« && », « > », retour à la ligne) ; vide pour un mot
    fd: str = ""              # descripteur devant une redirection (« 2 » de « 2> »)
    quoted: bool = False
    dollar: bool = False      # « $ » ou « ` » hors guillemets simples : le shell développe le mot
    backslash: bool = False   # barre oblique inverse, même entre guillemets simples
    tilde: bool = False       # « ~nom », « ~+ », « ~- » en tête du mot


@dataclass
class _Parsed:
    words: list[str]                                  # mots et opérateurs (« \0&& »), sans les redirections
    tokens: list[_Word]                               # le _Word de chaque entrée de `words`
    redirects: list[tuple[int, _Word, _Word | None]]  # (index du mot de la commande, opérateur, cible)
    texts: list[tuple[str, bool]]                     # textes en ligne (<<) : (contenu, délimiteur entre guillemets)
    comment: bool = False


_QUOTED_TEXT = re.compile(r"\$\(cat[ \t]+<<(-?)[ \t]*(['\"])(\w+)\2[ \t]*\n")


def _quoted_text_at(command: str, i: int) -> tuple[str, int] | None:
    """Message de commit écrit par Claude Code (« "$(cat <<'EOF' … EOF)" »), reconnu là où le shell le lit (entre
    guillemets doubles, hors du corps d'un autre texte en ligne, hors guillemets simples et commentaire) : un texte
    en ligne au délimiteur entre guillemets n'est pas développé, la substitution vaut son contenu. (contenu, index
    après la parenthèse), ou None. Le texte s'arrête à la première ligne égale au délimiteur, comme pour le shell :
    une commande placée après n'est pas un texte (« $ » reste alors une substitution, validée)."""
    m = _QUOTED_TEXT.match(command, i)
    if m is None:
        return None
    body: list[str] = []
    pos = m.end()
    while True:
        nl = command.find("\n", pos)
        stop = len(command) if nl < 0 else nl
        line = command[pos:stop].lstrip("\t") if m.group(1) else command[pos:stop]
        if line == m.group(3):
            break
        if nl < 0:
            return None
        body.append(line)
        pos = nl + 1
    close = re.compile(r"\s*\)").match(command, stop)
    if close is None:
        return None
    return "\n".join(body).rstrip("\n"), close.end()


def _bash_tokens(command: str) -> tuple[list[_Word], list[tuple[str, bool]], bool] | None:
    """Mots et opérateurs d'une commande, textes en ligne (<<) à part, présence d'un commentaire. None si la
    commande est mal formée (guillemet non fermé, texte en ligne sans fin)."""
    words: list[_Word] = []
    texts: list[tuple[str, bool]] = []
    pending: list[tuple[str, bool, bool]] = []
    comment = False
    cur: _Word | None = None
    c, i, n = command, 0, len(command)
    while i < n:
        ch = c[i]
        if ch == "\\" and c[i + 1:i + 2] == "\n":
            i += 2   # suite de la ligne
            continue
        if ch in " \t":
            if cur is not None:
                words.append(cur)
                cur = None
            i += 1
            continue
        if ch == "\n":
            if cur is not None:
                words.append(cur)
                cur = None
            words.append(_Word("\n", op="\n"))
            i += 1
            for delim, quoted, strip in pending:   # corps des textes en ligne ouverts sur cette ligne
                body: list[str] = []
                while True:
                    if i >= n:
                        return None
                    nl = c.find("\n", i)
                    stop = n if nl < 0 else nl
                    line, i = c[i:stop], stop + 1
                    if (line.lstrip("\t") if strip else line) == delim:
                        break
                    body.append(line)
                texts.append(("\n".join(body), quoted))
            pending = []
            continue
        if cur is None and ch == "#":
            comment = True
            nl = c.find("\n", i)
            i = n if nl < 0 else nl
            continue
        if ch in "|&;()<>":
            fd = ""
            if cur is not None:
                if ch in "<>" and cur.text.isdigit() and not cur.quoted and not cur.backslash:
                    fd = cur.text   # « 2>/dev/null » : 2 est le descripteur, pas un argument
                else:
                    words.append(cur)
                cur = None
            op = next(o for o in _OPS if c.startswith(o, i))
            i += len(op)
            words.append(_Word(op, op=op, fd=fd))
            if op in {"<<", "<<-"}:
                m = re.match(r"[ \t]*(?:'([^'\n]*)'|\"([^\"\n]*)\"|([^\s|&;()<>'\"]+))", c[i:])
                if not m:
                    return None
                delim = next(g for g in m.groups() if g is not None)
                quoted = m.group(3) is None or "\\" in delim
                delim = delim.replace("\\", "")
                pending.append((delim, quoted, op == "<<-"))
                words.append(_Word(delim, quoted=True))
                i += m.end()
            continue
        if cur is None:
            cur = _Word()
            if ch == "~" and re.match(r"~[^/\s|&;()<>]", c[i:]):
                cur.tilde = True   # ~nom, ~+, ~- : un autre dossier que le dossier personnel
        if ch == "'":
            j = c.find("'", i + 1)
            if j < 0:
                return None
            cur.text += c[i + 1:j]
            cur.quoted = True
            cur.backslash = cur.backslash or "\\" in c[i + 1:j]   # « 'C:\Users\…' » : chemin Windows
            i = j + 1
            continue
        if ch == '"':
            cur.quoted = True
            i += 1
            while i < n and c[i] != '"':
                if c[i] == "$" and (text := _quoted_text_at(c, i)) is not None:
                    cur.text += text[0]
                    i = text[1]
                    continue
                if c[i] == "\\" and i + 1 < n:
                    cur.backslash = True
                    nxt = c[i + 1]
                    cur.text += nxt if nxt in '$`"\\' else "" if nxt == "\n" else "\\" + nxt
                    i += 2
                    continue
                if c[i] in "$`":
                    cur.dollar = True
                cur.text += c[i]
                i += 1
            if i >= n:
                return None
            i += 1
            continue
        if ch == "\\":
            cur.backslash = True
            cur.text += c[i + 1:i + 2]
            i += 2
            continue
        if ch in "$`":
            cur.dollar = True
        cur.text += ch
        i += 1
    if cur is not None:
        words.append(cur)
    if pending:
        return None
    return words, texts, comment


def _bash_parse(command: str) -> _Parsed | None:
    """Commande découpée (voir _bash_tokens), redirections sorties des mots. None si elle est mal formée."""
    got = _bash_tokens(command)
    if got is None:
        return None
    toks, texts, comment = got
    words: list[str] = []
    tokens: list[_Word] = []
    redirects: list[tuple[int, _Word, _Word | None]] = []
    last: int | None = None   # dernier mot de la commande en cours
    i = 0
    while i < len(toks):
        t = toks[i]
        if t.op in _REDIRECT_OPS:
            target = toks[i + 1] if i + 1 < len(toks) and not toks[i + 1].op else None
            redirects.append((last if last is not None else len(words), t, target))
            i += 2 if target is not None else 1
            continue
        words.append("\0" + t.op if t.op else t.text)
        tokens.append(t)
        last = None if t.op else len(words) - 1
        i += 1
    return _Parsed(words, tokens, redirects, texts, comment)


def _loose_parse(command: str) -> _Parsed:
    """Découpage de secours d'une commande mal formée (repérage des secrets seulement)."""
    words = ["\0" + w if set(w) <= set("|&;()<>") else w for w in command.split()]
    return _Parsed(words, [_Word(w) for w in words], [], [])


def _is_operator(word: str) -> bool:
    """Opérateur du shell (« \0| », « \0&& », « \0; ») : la commande suivante commence après."""
    return word.startswith("\0")


def _prog_name(word: str) -> str:
    return word.replace("\\", "/").rsplit("/", 1)[-1]


def _programs(words: list[str]) -> tuple[list[str], set[int]]:
    """Programme de la commande de chaque mot (vide pour un opérateur ou une variable posée devant), et index des
    mots qui sont ce programme."""
    progs: list[str] = []
    at: set[int] = set()
    prog, start = "", True
    for i, word in enumerate(words):
        if _is_operator(word):
            progs.append("")
            start = True
            continue
        if start and re.match(r"^\w+=", word):
            progs.append("")
            continue
        if start:
            prog, start = _prog_name(word), False
            at.add(i)
        progs.append(prog)
    return progs, at


# Recherches dans le contenu, et programmes qui en lancent un autre (« timeout 5 grep -r … », « xargs rg … »).
_SEARCH_PROGS = {"grep": "grep", "egrep": "grep", "fgrep": "grep", "ugrep": "grep", "rg": "rg", "ag": "rg",
                 "ack": "rg"}
_WRAPPERS = {"timeout", "gtimeout", "nice", "nohup", "env", "command", "builtin", "exec", "time", "stdbuf", "xargs",
             "sudo", "doas", "caffeinate", "ionice", "taskset", "unbuffer", "watch", "chronic"}


_FIND_RUNS = {"-exec", "-execdir", "-ok", "-okdir"}
# Programmes qui, derrière « find … | », ne font que filtrer ou compter les noms reçus (« find ~ -name x | head »).
_NAME_FILTERS = {"head", "tail", "wc", "sort", "uniq", "grep", "egrep", "fgrep", "rg", "cut", "tr", "cat", "nl",
                 "column", "less", "more"}


def _find_lists_names(words: list[str], at: int) -> bool:
    """Le find du mot `at` ne fait que lister des noms, comme « ls -R » : ni -exec, -execdir, -ok ou -okdir, et sa
    sortie ne va qu'à des filtres de texte (« | head », « | wc -l »), pas à « | xargs cat » ou « | tar -T - »."""
    i = at + 1
    while i < len(words) and not _is_operator(words[i]):
        if words[i] in _FIND_RUNS:
            return False
        i += 1
    while i < len(words) and words[i] in {"\0|", "\0|&"}:
        i += 1
        if i >= len(words) or _is_operator(words[i]) or _prog_name(words[i]) not in _NAME_FILTERS:
            return False
        while i < len(words) and not _is_operator(words[i]):
            i += 1
    return True


_JQ_VALUE_OPTS = {"--arg": 2, "--argjson": 2, "--slurpfile": 2, "--rawfile": 2, "--indent": 1, "-L": 1}
_SED_SUBST = re.compile(r"s([^\w\s\\])(?:(?!\1).)*\1(?:(?!\1).)*\1[gIip0-9]*")


def _inert_scripts(words: list[str]) -> set[int]:
    """Index des programmes passés en texte qui ne lisent aucun fichier : filtre de jq (ou « gh … --jq ») sans
    include ni import, script de sed fait d'une seule substitution sans les drapeaux w et e. « .[0].id » ou
    « s/^.*Z // » ne sont pas des chemins : ni secret possible, ni « \\(…) » de jq à faire valider."""
    inert: set[int] = set()
    _progs, at = _programs(words)
    for i in sorted(at):
        name = _prog_name(words[i])
        j = i + 1
        if name == "gh":
            while j < len(words) and not _is_operator(words[j]):
                w = words[j]
                if w in {"--jq", "-q"} and j + 1 < len(words) and not _is_operator(words[j + 1]):
                    if not re.search(r"\b(include|import)\b", words[j + 1]):
                        inert.add(j + 1)
                    j += 2
                    continue
                if w.startswith("--jq=") and not re.search(r"\b(include|import)\b", w):
                    inert.add(j)
                j += 1
        elif name == "jq":
            while j < len(words) and not _is_operator(words[j]):
                w = words[j]
                if w in {"-f", "--from-file"} or w.startswith("--from-file="):
                    break   # le programme est un fichier, lu comme tel
                if w in _JQ_VALUE_OPTS:
                    j += 1 + _JQ_VALUE_OPTS[w]
                    continue
                if not w.startswith("-"):
                    if not re.search(r"\b(include|import)\b", w):
                        inert.add(j)
                    break
                j += 1
        elif name == "sed":
            options: list[str] = []
            while j < len(words) and not _is_operator(words[j]) and words[j].startswith("-"):
                options.append(words[j])
                j += 1
            if j < len(words) and not _is_operator(words[j]) and set(options) <= {"-n", "-E", "-r"} \
                    and _SED_SUBST.fullmatch(words[j]):
                inert.add(j)
    return inert


def _search_words(words: list[str]) -> tuple[set[int], list[tuple[int, str]], set[int]]:
    """(index des motifs de grep / rg, à ne pas lire comme des chemins ; dossiers parcourus récursivement, avec
    l'index du mot qui les donne, ou du programme pour le dossier courant « . » ; index des mots d'un find qui ne
    lit que des noms). find compte comme une recherche récursive s'il lance un programme sur ce qu'il trouve
    (« find ~ -exec cat {} + ») ou passe sa liste à un autre (« find ~ -name id_rsa | xargs cat ») ; sinon il ne
    lit que des noms, comme « ls -R ~ »."""
    patterns: set[int] = set()
    roots: list[tuple[int, str]] = []
    listing: set[int] = set()
    start, wrapper, piped = True, False, False
    i = 0
    while i < len(words):
        word = words[i]
        if _is_operator(word):
            start, wrapper = True, False
            piped = word in {"\0|", "\0|&"}
            i += 1
            continue
        if start and re.match(r"^\w+=", word):
            i += 1
            continue
        if not (start or wrapper):
            i += 1
            continue
        name = _prog_name(word)
        wrapped = not start
        start = False
        if name in _WRAPPERS:
            wrapper = True
            i += 1
            continue
        if name == "find":
            at, found = i, []
            i += 1
            while i < len(words) and not _is_operator(words[i]):
                w = words[i]
                if w in {"-H", "-L", "-P", "-E", "-X", "-s", "-x", "-d"} or re.fullmatch(r"-O\d", w):
                    i += 1
                elif w == "-f":   # find -f dossier (macOS)
                    found += [i + 1] if i + 1 < len(words) else []
                    i += 2
                elif w.startswith("-") or w in {"!", "("}:
                    break
                else:
                    found.append(i)
                    i += 1
            while i < len(words) and not _is_operator(words[i]):
                i += 1
            if _find_lists_names(words, at):
                listing.update(range(at, i))
            else:
                roots += [(k, words[k]) for k in found if not _is_operator(words[k])] or [(at, ".")]
            wrapper = False
            continue
        forced = False
        if name == "git":   # « git grep --no-index KEY » parcourt le dossier courant
            j = i + 1
            while j < len(words) and not _is_operator(words[j]) and words[j].startswith("-"):
                j += 2 if words[j] in {"-C", "-c", "--git-dir", "--work-tree"} else 1
            if j < len(words) and words[j] == "grep":
                i, name, forced = j, "grep", True
        kind = _SEARCH_PROGS.get(name)
        if kind is None:
            i += 1
            continue
        wrapper = False
        at = i
        recursive = kind == "rg" or forced
        given, certain = False, True
        positionals: list[int] = []
        ended = False
        i += 1
        while i < len(words) and not _is_operator(words[i]):
            w = words[i]
            if ended or not w.startswith("-") or w == "-":
                positionals.append(i)
            elif w == "--":
                ended = True
            elif w.startswith("--"):
                lname = w.split("=", 1)[0]
                if kind == "grep" and (macos_tools._long_opt(lname, "--recursive", "--dereference-recursive")
                                       or w == "--directories=recurse"):
                    recursive = True
                if macos_tools._long_opt(lname, "--regexp", "--file"):
                    given = True
                if "=" not in w:
                    if lname in _SEARCH_VALUE_LONG[kind]:
                        i += 1
                    elif lname not in _SEARCH_FLAG_LONG:
                        certain = False
            else:
                letters = w[1:]
                for k, c in enumerate(letters):
                    if kind == "grep" and c in "rR":
                        recursive = True
                    if c in "ef":
                        given = True
                    if c in _SEARCH_VALUE_SHORT[kind]:
                        if c == "d" and (letters[k + 1:] == "recurse"
                                         or (k == len(letters) - 1 and words[i + 1:i + 2] == ["recurse"])):
                            recursive = True
                        if k == len(letters) - 1:
                            i += 1   # valeur dans le mot suivant
                        break
            i += 1
        if positionals and not given and certain:
            if not wrapped:   # lancé par un autre programme : le motif reste vérifié comme un mot ordinaire
                patterns.add(positionals[0])
            positionals = positionals[1:]
        if recursive:
            roots += [(k, words[k]) for k in positionals]
            # Sans dossier, grep -r parcourt le dossier courant ; rg aussi, sauf derrière un « | » (il lit alors
            # l'entrée). Une option inconnue peut avoir pris un mot pour sa valeur (« rg --engine auto KEY ») : les
            # mots restants ne sont peut-être pas des dossiers, le dossier courant compte aussi.
            if (not positionals or not certain) and not (kind == "rg" and piped):
                roots.append((at, "."))
        start = True
    return patterns, roots, listing


_CD = {"cd", "pushd", "popd", "chdir"}


def _cd_bases(words: list[str], base: Path | None) -> list[Path | None]:
    """Dossier courant en vigueur à chaque mot, puis à la fin de la commande (une entrée de plus que de mots) : un
    « cd » ou « pushd » de la même commande le change pour la suite (« cd ~ && rg KEY » parcourt ~). Une cible
    inconnue (« cd - », « cd $(…) ») garde le dossier d'avant ; _bash_doubt la fait valider."""
    bases: list[Path | None] = []
    current, start, i = base, True, 0
    while i < len(words):
        word = words[i]
        bases.append(current)
        i += 1
        if _is_operator(word):
            start = True
            continue
        if start and re.match(r"^\w+=", word):
            continue
        prog, start = (_prog_name(word) if start else ""), False
        if prog not in _CD - {"popd"}:
            continue
        args: list[str] = []
        while i < len(words) and not _is_operator(words[i]):
            bases.append(current)
            args.append(words[i])
            i += 1
        targets = [a for a in args if a == "-" or not a.startswith("-")]
        target = targets[0] if targets else "~"
        if target == "-" or "$(" in target or "`" in target:
            continue
        try:
            path = _path(_claude_vars(target, current), current)
        except (OSError, RuntimeError, ValueError):
            continue
        current = path if path.is_absolute() else current
    bases.append(current)
    return bases


_HOME_VAR = re.compile(r"\$\{HOME\}|\$HOME(?!\w)")
_PWD_VAR = re.compile(r"\$\{PWD\}|\$PWD(?!\w)")


def _claude_vars(word: str, base: Path | None) -> str:
    """$HOME et $PWD tels que les voit le Bash de Claude : son dossier personnel (Git Bash le pose sous Windows, où
    le backend ne l'a pas) et son dossier courant (pas celui du backend)."""
    if "$" not in word:
        return word
    word = _HOME_VAR.sub(lambda _m: Path.home().as_posix(), word)
    if base is not None:
        word = _PWD_VAR.sub(lambda _m: base.as_posix(), word)
    return word


# Programmes qui, d'un dossier donné, ne lisent que les noms ou les tailles (ou rien) : « ls ~ », « du -sh ~ » ne
# lisent pas ~/.ssh. Un autre programme (« tar cz ~ », « cp -r ~ /tmp/x », « zip -r x ~/.config ») peut lire tout
# ce que contient le dossier : s'il contient un dossier de secrets, c'est une lecture de secret.
_NAME_ONLY = {"ls", "cd", "pushd", "popd", "chdir", "du", "df", "stat", "file", "tree", "echo", "printf", "pwd",
              "realpath", "basename", "dirname", "test", "[", "which", "type", "mdls", "wc", "head", "tail", "cat",
              "less", "more", "mkdir", "touch"}
# Mot qui ressemble à du code (« python3 -c "print(open('/x/.ssh/id_rsa').read())" ») : ses morceaux sont lus aussi.
_CODE_LIKE = re.compile(r"[\s()'\"`;,]")
_CODE_SPLIT = re.compile(r"[\s()'\"`;,=:<>|&{}\[\]+]+")


def _secret_arg(word: str, base: Path | None, deep: bool) -> bool:
    """Le mot désigne-t-il un secret ? `deep` : le programme peut lire tout ce que contient un dossier, un dossier
    qui contient un dossier de secrets (« ~ », « / ») compte alors aussi."""
    word = _claude_vars(word, base)
    parts = {word, word.split("=", 1)[-1]}   # « --key-file=~/.ssh/id_rsa » : la valeur après le signe égal
    if word.startswith("-") and not word.startswith("--"):
        parts |= {word[k:] for k in range(2, len(word))}   # valeur collée à une option courte (« -f~/.ssh/x »)
    for part in parts:
        if not part.strip():
            continue
        if _is_secret_path(part, base) or _secret_glob_path(part, base=base):
            return True   # « cat ~/.s?h/id_ed2551* », « cat hosts.yml » depuis ~/.config/gh
        if deep and not part.startswith("-") and (
                _holds_secret(part, base) or _secret_glob_path(part, recursive=True, base=base)):
            return True
    if _CODE_LIKE.search(word):
        for piece in _CODE_SPLIT.split(word):
            if not piece or piece == word:
                continue
            if (piece[:1] in {"~", "/", "."} or "/" in piece or _SECRET_NAME.search(piece)) \
                    and _is_secret_path(piece, base):
                return True
            if (piece[:1] == "~" or (piece[:1] == "/" and len(piece) > 1)) and _holds_secret(piece, base):
                return True
    return False


_GLOB_MATCH_LIMIT = 2000
# Filtres de noms des recherches récursives (« grep -r X --include=*.yaml src ») : ils ne lisent rien de plus que la
# recherche sans eux ; c'est la racine de la recherche qui est vérifiée (_holds_secret).
_SEARCH_FILTER = re.compile(r"--(?:include|exclude|exclude-dir|glob|iglob)=")
_FILTER_PROGS = {"grep", "egrep", "fgrep", "rg", "ugrep"}


def _glob_matches(token: _Word, base: Path | None) -> list[str] | None:
    """Fichiers que le shell mettra à la place d'un motif hors guillemets (« ls config/*.yaml ») : Nova les lit
    sur le disque, comme le shell le fera. None quand il faut juger le motif lui-même : mot entre guillemets (le
    programme reçoit le motif tel quel), accolades, dossier caché désigné par un motif (« .* » vaut aussi « .. »
    pour bash), aucun fichier trouvé (bash passe alors le motif tel quel), trop de fichiers, ou Windows."""
    raw = token.text
    if token.quoted or token.dollar or token.backslash or token.tilde or oskit.IS_WIN \
            or not _GLOB_CHARS.search(raw) or "{" in raw or "=" in raw or raw.startswith("-"):
        return None
    if any(part.startswith(".") and _GLOB_CHARS.search(part) for part in raw.split("/")):
        return None
    try:
        if raw.startswith("~"):
            pattern, root = str(expand(raw)), None
        elif raw.startswith("/"):
            pattern, root = raw, None
        elif base is not None:
            pattern, root = raw, str(base)
        else:
            return None
        found: list[str] = []
        for match in glob.iglob(pattern, root_dir=root, recursive=True):
            found.append(match if root is None else str(Path(root) / match))
            if len(found) > _GLOB_MATCH_LIMIT:
                return None
    except (OSError, RuntimeError, ValueError):
        return None
    return found or None


def _secret_word_in(command: str, base: Path | None = None) -> str | None:
    """Premier mot d'une commande Bash qui désigne un secret (« cat ~/.nova/cloud.env », « base64 < .env »).
    `base` : dossier de travail de Claude, d'où partent les chemins relatifs (« cat .ssh/config » depuis ~) ; un
    « cd » placé plus tôt dans la même commande le change (« cd ~ && rg KEY »). Chaque mot est vérifié, même un
    nom nu (« cd ~/.config && cd gh && cat hosts.yml »), ainsi que les cibles des redirections."""
    if not command.strip():
        return None
    strict = _bash_parse(command)
    parsed = strict or _loose_parse(command)
    words = parsed.words
    patterns, roots, listing = _search_words(words)
    inert = _inert_scripts(words)
    bases = _cd_bases(words, base)
    progs, at = _programs(words)
    for index, word in enumerate(words):
        if _is_operator(word):
            continue
        if index in patterns and "/" not in word and word[:1] not in {"~", "$"}:
            continue   # « grep -rn power_token backend » cherche un mot, ne lit pas le fichier power_token
        if index in inert:
            continue   # filtre de jq, substitution de sed : du texte, pas un chemin
        if progs[index] in _FILTER_PROGS and index not in at and _SEARCH_FILTER.match(word) \
                and not _is_secret_path(word.split("=", 1)[1], bases[index]):
            continue
        deep = index not in at and progs[index] not in _NAME_ONLY and index not in patterns and index not in listing
        matches = _glob_matches(parsed.tokens[index], bases[index]) if strict is not None else None
        if matches is not None:
            if any(_secret_arg(glob.escape(m), bases[index], deep) for m in matches):
                return word
            continue
        if _secret_arg(word, bases[index], deep):
            return word
    for anchor, _op, target in parsed.redirects:
        if target is not None and _secret_arg(target.text, bases[anchor], False):
            return target.text   # « base64 < .env »
    for text, _quoted in parsed.texts:
        if _secret_arg(text, base, False):
            return text[:80]
    for index, root in roots:
        where = bases[index]
        root = _claude_vars(root, where)
        if _holds_secret(root, where) or _secret_glob_path(root, recursive=True, base=where):
            # « grep -r 'PRIVATE KEY' ~/ » parcourt ~/.ssh, « rg KEY » aussi quand Claude travaille dans ~.
            return str(where) if root == "." and where is not None else root
    return None


def _secret_cd(command: str, base: Path | None) -> str | None:
    """Cible d'un « cd » qui est ou contient un dossier de secrets, hors dossier de travail de Claude lui-même :
    si Claude Code y restait d'une commande à l'autre, un chemin relatif (« cat gh/hosts.yml » après
    « cd ~/.config ») ne serait plus jugé depuis le bon dossier."""
    parsed = _bash_parse(command)
    if parsed is None:
        return None
    words = parsed.words
    bases = _cd_bases(words, base)
    _progs, at = _programs(words)
    for i in sorted(at):
        if _prog_name(words[i]) not in _CD - {"popd"}:
            continue
        j = i + 1
        while j < len(words) and not _is_operator(words[j]) and words[j].startswith("-") and words[j] != "-":
            j += 1
        target = words[j] if j < len(words) and not _is_operator(words[j]) else "~"
        where = bases[i]
        target = _claude_vars(target, where)
        try:
            path = _path(target, where)
            if not path.is_absolute():
                continue
            if base is not None and path.resolve() == base.resolve():
                continue
        except (OSError, RuntimeError, ValueError):
            continue
        if _is_secret_path(target, where) or _holds_secret(target, where):
            return target
    return None


def _bash_doubt(command: str, base: Path | None) -> tuple[str, bool] | None:
    """Ce que Nova ne comprend pas entièrement dans une commande Bash de Claude : (raison, « Toujours » peut la
    couvrir). None : chaque mot est un texte littéral, sans cd, sans variable posée devant, sans autre redirection
    que « 2>/dev/null », « 2>&1 » ou « >/dev/null », et chaque chemin a été vérifié (_secret_word_in), cd vers
    un dossier existant compris (la suite est jugée depuis lui).
    Une raison qui ne vaut pas pour « Toujours » cache peut-être un chemin ($HOME, `…`, « \\ », cd sans cible
    connue) : elle est validée chaque fois en Auto."""
    parsed = _bash_parse(command)
    if parsed is None:
        return "Commande que Nova ne sait pas découper (guillemet ou texte en ligne non fermé)", False
    if parsed.comment:
        return "Commentaire (#) dans la commande : Nova ne la lit pas entièrement", False
    words, tokens = parsed.words, parsed.tokens
    patterns, _roots, _listing = _search_words(words)
    patterns = patterns | _inert_scripts(words)
    progs, at = _programs(words)
    targets = [t for _a, _op, t in parsed.redirects if t is not None]
    literal = [t for t in tokens if not t.op] + targets
    if any(t.dollar for t in literal) \
            or any(not quoted and re.search(r"[$`\\]", body) for body, quoted in parsed.texts):
        return "Variable ou commande développée par le shell ($…, `…`) : Nova ne peut pas vérifier ce qui est lu", False
    if any(t.backslash for k, t in enumerate(tokens) if not t.op and k not in patterns) \
            or any(t.backslash for t in targets):
        return "Barre oblique inverse dans la commande : Nova ne peut pas vérifier les chemins", False
    if any(t.tilde for t in literal):
        return "Forme « ~nom » dans la commande : Nova ne peut pas vérifier le dossier visé", False
    if any(w in {"\0(", "\0)"} for w in words):
        return "Sous-shell entre parenthèses : Nova ne suit pas son dossier courant", False
    if any(t is None for _a, _op, t in parsed.redirects):
        return "Redirection sans cible : Nova ne comprend pas la commande", False
    bases = _cd_bases(words, base)
    lasting: tuple[str, bool] | None = None
    for i, word in enumerate(words):
        if _is_operator(word) or i in patterns:
            continue
        name = _prog_name(word)
        if i in at and name in {"source", ".", "eval", "exec"}:
            return f"« {name} » lance des commandes que Nova ne lit pas", False
        if name not in _CD:
            continue
        if i not in at or name == "popd":
            return f"« {name} » placé où Nova ne suit pas le dossier courant", False
        args: list[str] = []
        j = i + 1
        while j < len(words) and not _is_operator(words[j]):
            args.append(words[j])
            j += 1
        cible = [a for a in args if a == "-" or not a.startswith(("-", "+"))]
        if "-" in cible or len(cible) > 1 or any(re.fullmatch(r"[+-]\d+", a) for a in args) \
                or (name == "pushd" and not cible):
            return f"« {name} » vers un dossier que Nova ne suit pas", False
        target = cible[0] if cible else "~"
        where = bases[i]
        try:
            found = (where is not None or target.startswith(("/", "~"))) and _path(target, where).is_dir()
        except (OSError, RuntimeError, ValueError):
            found = False
        if not found:
            return f"« {name} {target} » : dossier introuvable, Nova ne sait pas où la suite s'exécute", False
        # Dossier connu : la suite de la commande est jugée depuis lui (_cd_bases), et le Bash de Claude repart
        # de son dossier à la commande suivante (CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR) : rien à valider.
    if any(progs[i] == "" and not _is_operator(w) for i, w in enumerate(words)):
        lasting = lasting or ("Variable d'environnement posée devant la commande", True)
    for _anchor, op, target in parsed.redirects:
        kind, aim = op.op, target.text if target is not None else ""
        if (kind in {">", ">>", "&>", "&>>", ">|", "<"} and aim == "/dev/null") \
                or (kind in {">&", "<&"} and re.fullmatch(r"\d|-", aim)):
            continue   # 2>/dev/null, 2>&1, >/dev/null : rien de lu ni d'écrit
        if kind in {"<<", "<<-", "<<<"}:
            lasting = lasting or ("Texte passé en entrée (<<)", True)
        elif kind in {"<", "<&"}:
            lasting = lasting or (f"Lecture d'un fichier par « < » ({aim})", True)
        else:
            lasting = lasting or (f"Écriture dans un fichier par « {op.fd}{kind} » ({aim})", True)
    return lasting
