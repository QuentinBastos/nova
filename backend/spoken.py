"""Phrases-clés reconnues à la voix : confirmation, refus, changement de mode."""

from __future__ import annotations

import re
import unicodedata

from .router import Mode

# Accord : la phrase ENTIÈRE doit être une formule d'accord (politesse facultative). « ok non », « oui non
# attends », « ok ne supprime pas » ou « c'est bon laisse tomber » ne valident donc rien : dans le doute, refus.
_OUI = (r"(?:oui|ouais|yes|ok|okay|d'accord|vas[- ]y|allez[- ]y|go|je confirme|confirme|j'autorise|autorise"
        r"|c'est bon|fais[- ]le|tu peux(?: y aller| le faire)?|bien sur|absolument|parfait)")
_POLI = r"(?:merci|s'il te plait|stp|nova)"
YES = re.compile(rf"^{_OUI}(?:[\s,.!]+{_OUI})*(?:[\s,.!]+{_POLI})*$")
# Refus : en tête de phrase, éventuellement après un mot d'accord ou d'hésitation (« ok non », « ouais stop »).
NO = re.compile(r"^(?:(?:oui|ouais|ok|okay|d'accord|c'est bon|bon|euh|ah|attends)[ ,]+)*"
                r"(?:non|no|nan|annule|refuse|stop|laisse tomber|surtout pas)\b")
# Changement de mode : seulement l'ordre seul (« passe en mode PC fixe »), jamais au milieu d'une phrase
# ordinaire (« le courant passe sur pc portable ? », « passe sur Claude et dis-moi l'heure »).
MODE_SWITCH = re.compile(r"^(?:nova,?\s+)?(?:passe|bascule|mets?[- ]toi)\s+(?:en|sur)\s+(?:(?:le\s+)?mode\s+)?"
                         r"(auto(?:matique)?|mac|pc(?: fixe)?|claude(?: code)?|gemini|codex|antigravity)(?:,?\s+(?:s'il te plait|stp))?$")
MODE_NAMES = {"auto": Mode.AUTO, "automatique": Mode.AUTO, "mac": Mode.MAC_ONLY, "pc": Mode.PC_FIXE,
              "pc fixe": Mode.PC_FIXE, "claude": Mode.CLAUDE, "claude code": Mode.CLAUDE, "gemini": Mode.GEMINI,
              "codex": Mode.CODEX, "antigravity": Mode.ANTIGRAVITY}


def plain(text: str) -> str:
    """Minuscules, sans accents ni ponctuation de bord : la forme comparée aux phrases-clés."""
    text = unicodedata.normalize("NFKD", text.lower().replace("’", "'"))
    return "".join(c for c in text if not unicodedata.combining(c)).strip(" .!?,")


def approves(said: str) -> bool:
    """Accord donné à la voix (`said` passé par plain()) : la phrase entière est une formule d'accord."""
    return YES.match(said) is not None
