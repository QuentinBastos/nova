"""Contraste du Studio (A-065, A-066) : le texte blanc sur un fond bleu plein et le gris tertiaire des notes
d'explication atteignent 4,5:1 (WCAG AA pour un texte de moins de 18 px), calculés depuis les couleurs de
globals.css."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STUDIO = ROOT / "livekit_app"
CSS = (STUDIO / "styles" / "globals.css").read_text(encoding="utf-8")
CELL = (28, 28, 30)   # fond des cellules sombres d'iOS (#1c1c1e), plus clair que le noir de la page


def _lum(rgb: tuple[float, float, float]) -> float:
    def f(v: float) -> float:
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = rgb
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


def _ratio(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _token(name: str) -> str:
    return re.search(rf"--color-{name}:\s*([^;]+);", CSS).group(1).strip()


def test_blanc_sur_le_bleu_plein():
    fill = _token("sys-blue-fill")
    rgb = tuple(int(fill[i:i + 2], 16) for i in (1, 3, 5))
    assert _ratio(rgb, (255, 255, 255)) >= 4.5, fill


def test_gris_tertiaire_lisible_sur_les_cellules():
    r, g, b, alpha = (float(x) for x in re.findall(r"[\d.]+", _token("label-3")))
    text = tuple(alpha * c + (1 - alpha) * bg for c, bg in zip((r, g, b), CELL, strict=True))
    assert _ratio(text, CELL) >= 4.5, _token("label-3")


# Une icône seule (pas de texte) : WCAG demande 3:1 pour un graphisme, le bleu système (3,65:1) suffit.
ICON_ONLY = {"SettingsSheet.tsx", "FlashPlayer.tsx", "MusicView.tsx"}


def test_aucun_texte_blanc_sur_le_bleu_systeme():
    """Le bleu système (#0a84ff) reste pour les icônes, le texte bleu et les pastilles ; sous du texte blanc, c'est
    bg-sys-blue-fill."""
    bad = []
    for path in (STUDIO / "components").rglob("*.tsx"):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if (re.search(r"\bbg-sys-blue(?![-/\w])", line) and "text-white" in line
                    and path.name not in ICON_ONLY):
                bad.append(f"{path.relative_to(ROOT)}:{n}")
    assert bad == []
