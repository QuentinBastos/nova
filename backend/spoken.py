"""Phrases-clés reconnues à la voix : confirmation, refus, changement de mode."""

from __future__ import annotations

import re
import unicodedata

from .router import Mode

YES = re.compile(r"^(oui|ouais|yes|vas[- ]y|go|ok|d'accord|confirme|je confirme|autorise|c'est bon)\b")
NO = re.compile(r"^(non|no|annule|refuse|stop|laisse tomber|surtout pas)\b")
MODE_SWITCH = re.compile(r"\b(?:passe|bascule|mets?[- ]toi)\s+(?:en|sur)\s+(?:mode\s+)?(auto(?:matique)?|mac|pc(?: fixe)?|claude(?: code)?|gemini)\b")
MODE_NAMES = {"auto": Mode.AUTO, "automatique": Mode.AUTO, "mac": Mode.MAC_ONLY, "pc": Mode.PC_FIXE,
              "pc fixe": Mode.PC_FIXE, "claude": Mode.CLAUDE, "claude code": Mode.CLAUDE, "gemini": Mode.GEMINI}


def plain(text: str) -> str:
    """Minuscules, sans accents ni ponctuation de bord : la forme comparée aux phrases-clés."""
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c)).strip(" .!?,")
