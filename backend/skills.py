"""Skills du menu « / » : les recettes de l'utilisateur, et les skills de Claude Code.

Une recette est une consigne qu'il a écrite et nommée. « /relis mon texte » reste tel quel dans la conversation ; c'est
l'IA qui répond, quelle qu'elle soit (modèle local, Privé, IA de code), qui reçoit la consigne entière. Les recettes
sont gardées dans la base de Nova, donc sauvegardées avec elle, et hors de portée des IA.

Les skills de Claude Code, elles, ne marchent qu'avec lui. Il en donne la liste au démarrage d'une session, sans appel
au modèle (mcp_servers/claude_delegate.list_skills) ; leurs descriptions sont lues dans leurs fichiers.
"""

from __future__ import annotations

import re
import time
import unicodedata
from pathlib import Path
from typing import Any

import yaml

KEY = "recipes"
CLAUDE_KEY = "claude_skills"
FRESH_S = 24 * 3600.0
MAX_RECIPES = 200
MAX_TEXT = 20_000
# Commandes de Nova (livekit_app/components/studio/commands.ts) : une recette ne prend pas leur nom.
RESERVED = {"clear", "new", "reset", "compact", "context", "model", "permissions", "resume", "continue", "session",
            "status", "worktree", "branch", "fork", "skills", "recettes", "copy", "stop", "help"}
# Skills de Claude Code qui n'ont pas de sens ici : réglages de son terminal, relances que Nova gère elle-même.
HIDDEN = {"loop", "schedule", "keybindings-help", "update-config", "fewer-permission-prompts"}
_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_CALL = re.compile(r"/([^\s/]{1,40})(?:\s+([\s\S]*))?")


class SkillError(ValueError):
    """Refus à montrer tel quel."""


def slug(name: str) -> str:
    plain = unicodedata.normalize("NFKD", name.strip().lstrip("/")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:32].strip("-")


# ---------------------------------------------------------------- recettes
def recipes(memory: Any) -> dict[str, dict[str, str]]:
    found = memory.kv_get(KEY, {})
    return {k: v for k, v in found.items() if isinstance(v, dict) and v.get("text")} if isinstance(found, dict) else {}


def save(memory: Any, name: str, description: str, text: str, was: str = "") -> str:
    """Crée ou modifie une recette (`was` : son nom d'avant, si elle en change). Rend son nom."""
    name, text = slug(name), text.strip()
    if not _NAME.fullmatch(name):
        raise SkillError("Donne-lui un nom, en lettres ou en chiffres")
    if name in RESERVED:
        raise SkillError(f"/{name} est déjà une commande de Nova")
    if not text:
        raise SkillError("Écris ce que l'IA doit faire")
    if len(text) > MAX_TEXT:
        raise SkillError("Cette recette est trop longue")
    found = recipes(memory)
    if name != was and name in found:
        raise SkillError(f"Tu as déjà une recette /{name}")
    if was not in found and len(found) >= MAX_RECIPES:
        raise SkillError("Tu as déjà beaucoup de recettes : supprimes-en une d'abord")
    found.pop(was, None)
    found[name] = {"description": " ".join(description.split())[:200], "text": text}
    memory.kv_set(KEY, found)
    return name


def delete(memory: Any, name: str) -> dict[str, str] | None:
    """Rend la recette effacée, pour « Annuler »."""
    found = recipes(memory)
    gone = found.pop(name, None)
    if gone is not None:
        memory.kv_set(KEY, found)
    return gone


def expand(memory: Any, text: str) -> str:
    """« /nom précisions » devient la consigne de la recette ; tout autre texte reste tel quel."""
    m = _CALL.fullmatch(text.strip())
    recipe = recipes(memory).get(slug(m[1])) if m and ":" not in m[1] and "." not in m[1] else None
    if m is None or recipe is None:
        return text
    more, asked = (m[2] or "").strip(), recipe["text"]
    if "$ARGUMENTS" in asked:
        return asked.replace("$ARGUMENTS", more).strip()
    return f"{asked}\n\n{more}".strip()


# ---------------------------------------------------------------- skills de Claude Code
def _describe(path: Path) -> str:
    """Description d'un SKILL.md ou d'une commande : son en-tête, sinon sa première ligne."""
    try:
        head = path.read_text(encoding="utf-8", errors="replace")[:20_000]
    except OSError:
        return ""
    if head.startswith("---"):
        block = head[3:].split("\n---", 1)[0]
        try:
            data = yaml.safe_load(block)
        except yaml.YAMLError:
            data = None
        if isinstance(data, dict) and data.get("description"):
            return " ".join(str(data["description"]).split())[:300]
        return ""
    return next((x.strip("# ").strip()[:300] for x in head.splitlines() if x.strip()), "")


def describe(names: list[str], plugins: list[dict[str, Any]], profile: Path, project: Path) -> list[dict[str, str]]:
    """Skills annoncées par Claude Code, avec leur description quand leur fichier se trouve."""
    where = {str(p.get("name")): Path(str(p.get("path"))) for p in plugins if p.get("name") and p.get("path")}
    own: dict[str, Path] = {}
    bases = [project / ".claude", profile]
    synced = profile / "skills" / "synced"
    if synced.is_dir():
        for bucket in synced.iterdir():
            if bucket.is_dir() and not bucket.name.startswith("."):
                own |= {d.name: d / "SKILL.md" for d in bucket.iterdir() if d.is_dir()}
    out = []
    for name in dict.fromkeys(str(n) for n in names):
        plugin, _, short = name.rpartition(":")
        if name in HIDDEN or not re.fullmatch(r"[\w.:-]{1,120}", name):
            continue
        folders = [where[plugin]] if plugin in where else bases
        files = [f for b in folders for f in (b / "skills" / short / "SKILL.md", b / "commands" / f"{short}.md")]
        if short in own:
            files.append(own[short])
        out.append({"name": name, "description": next((d for f in files if (d := _describe(f))), "")})
    return sorted(out, key=lambda s: (":" in s["name"], s["name"]))


def known(memory: Any) -> tuple[list[dict[str, str]], bool]:
    """Dernière liste connue, et si elle est à refaire."""
    kept = memory.kv_get(CLAUDE_KEY, {})
    if not isinstance(kept, dict) or not isinstance(kept.get("items"), list):
        return [], True
    return kept["items"], time.time() - float(kept.get("at") or 0) > FRESH_S


def remember(memory: Any, items: list[dict[str, str]]) -> None:
    memory.kv_set(CLAUDE_KEY, {"at": time.time(), "items": items})
