"""Jours fériés de France métropolitaine : « En semaine seulement » (flash, résumé du matin) et les tâches répétées
les jours ouvrés les sautent. Même règle côté Studio : livekit_app/components/studio/work/when.ts (easter,
isWorkingDay)."""

from __future__ import annotations

from datetime import date, timedelta

# Jour et mois des fériés fixes : jour de l'an, 1er et 8 mai, 14 juillet, 15 août, Toussaint, 11 novembre, Noël.
_FIXED = {(1, 1), (5, 1), (5, 8), (7, 14), (8, 15), (11, 1), (11, 11), (12, 25)}


def easter(year: int) -> date:
    """Dimanche de Pâques (calendrier grégorien, algorithme de Meeus)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    g = (b - (b + 8) // 25 + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    lw = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * lw) // 451
    month, day = divmod(h + lw - 7 * m + 114, 31)
    return date(year, month, day + 1)


def is_holiday(d: date) -> bool:
    """Férié : fixe, ou lundi de Pâques, Ascension, lundi de Pentecôte."""
    if (d.month, d.day) in _FIXED:
        return True
    e = easter(d.year)
    return d in (e + timedelta(days=1), e + timedelta(days=39), e + timedelta(days=50))


def is_working_day(d: date) -> bool:
    """Du lundi au vendredi, sauf les jours fériés."""
    return d.weekday() < 5 and not is_holiday(d)
