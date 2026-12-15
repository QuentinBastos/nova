"""Petits outils de texte partagés."""

from __future__ import annotations

# Caractères invisibles qui font partie d'un emoji ou d'une écriture : liaison (ZWJ, 👩‍💻), non-liaison, sélecteurs
# de variante (❤️), touche de clavier (1️⃣). str.isprintable() les refuse, et un titre « 👩‍💻 » devenait « 👩 💻 ».
_KEEP = {"\u200d", "\u200c", "\ufe0e", "\ufe0f", "\u20e3"}


def printable(c: str) -> bool:
    """Caractère gardé dans un titre ou un nom : visible, ou liant un emoji. Contrôles (NUL, retour à la ligne)
    et autres caractères invisibles (marques de sens d'écriture) exclus."""
    return c.isprintable() or c in _KEEP or "\U000e0020" <= c <= "\U000e007f"   # étiquettes : drapeau d'Écosse
