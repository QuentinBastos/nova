"""Le PC à GPU vu de Nova : quand il a répondu pour la dernière fois, et ce qu'on sait de son silence. Un PC muet n'est pas
forcément « en veille » : Nova ne le dit que si elle l'a endormi elle-même. Gardé en mémoire, un redémarrage ne l'oublie
pas."""

from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import Any

KEY = "desktop_presence"
LOST_AFTER_S = 300     # silence avant d'alerter : un redémarrage de Windows ou une coupure de réseau passent avant
_LIVE_S = 90           # Nova le voyait encore juste avant : sinon la machine de Nova dormait, elle n'a rien vu partir
_ASKED_S = 90          # le PC répond encore quelques secondes après l'ordre de veille
_SAVE_S = 60


def when(at: float, now: float | None = None) -> str:
    """« à 7 h 29 », « hier à 7 h 29 », « le 25/12 à 7 h 29 »."""
    then, today = datetime.fromtimestamp(at), datetime.fromtimestamp(time.time() if now is None else now).date()
    hour = f"à {then.hour} h {then.minute:02d}"
    if then.date() == today:
        return hour
    return f"hier {hour}" if then.date() == today - timedelta(days=1) else f"le {then:%d/%m} {hour}"


class Presence:
    def __init__(self, memory: Any = None):
        self._memory = memory
        kept = (memory.kv_get(KEY, None) if memory is not None else None) or {}
        self.seen: float | None = kept.get("seen")             # dernière réponse
        self.asked: float | None = kept.get("asked")           # endormi par Nova, à cette heure
        self.wake_failed = bool(kept.get("wake_failed"))       # un réveil est resté sans réponse depuis
        self.told = bool(kept.get("told"))                     # sa disparition a été signalée
        self.silent_since: float | None = kept.get("silent_since")   # premier silence constaté
        self._live = bool(kept.get("live"))                    # Nova l'a vu partir
        self.here = ""                                         # ce qui empêche cette machine-ci de le voir
        self.elsewhere = False                                 # allumé, mais absent de Tailscale (dernier réveil)
        self.waking = False                                    # réveil en cours (desktop.py) : son retour est attendu
        self._returned = False
        self._saved = self.seen or 0.0

    def _save(self, now: float) -> None:
        self._saved = now
        if self._memory is not None:
            self._memory.kv_set(KEY, {"seen": self.seen, "asked": self.asked, "wake_failed": self.wake_failed,
                                      "told": self.told, "silent_since": self.silent_since, "live": self._live})

    def observe(self, on: bool, now: float | None = None) -> None:
        now = time.time() if now is None else now
        if not on:
            if self.silent_since is None:
                self.silent_since = now
                self._live = self.seen is not None and now - self.seen < _LIVE_S
                self._save(now)
            return
        self.seen = now
        if self.asked is not None and now - self.asked < _ASKED_S:
            return
        news = self.silent_since is not None or self.asked is not None or self.wake_failed or self.told
        if not self.waking:
            self._returned = self._returned or self.told or self.wake_failed
        self.silent_since, self.asked, self.wake_failed, self.told = None, None, False, False
        self.elsewhere, self.here = False, ""
        if news or now - self._saved > _SAVE_S:
            self._save(now)

    def sleep_asked(self, now: float | None = None) -> None:
        self.asked = time.time() if now is None else now
        self.wake_failed = self.elsewhere = False
        self._save(self.asked)

    def woken(self) -> None:
        """Réveillé par Nova : son retour n'est pas une nouvelle, et l'ordre de veille d'avant ne vaut plus."""
        self.asked, self.wake_failed, self.told, self._returned = None, False, False, False
        self.observe(True)
        self._returned = False

    def on_elsewhere(self) -> None:
        """Allumé, vu sur le réseau de la maison mais pas par Tailscale : ni endormi, ni injoignable, ni perdu."""
        self.asked, self.wake_failed, self._live, self.elsewhere = None, False, False, True
        self._save(time.time())

    def wake_unanswered(self) -> None:
        self.wake_failed, self.elsewhere = True, False
        self._save(time.time())

    def lost(self, now: float | None = None) -> bool:
        """Parti sous les yeux de Nova, sans qu'elle l'ait endormi, depuis assez longtemps, et pas encore signalé. Un
        réveil en cours ou raté : l'utilisateur le sait déjà."""
        now = time.time() if now is None else now
        return (self.silent_since is not None and self._live and self.asked is None and not self.told
                and not self.waking and not self.wake_failed and not self.here
                and now - self.silent_since >= LOST_AFTER_S)

    def tell(self) -> None:
        self.told = True
        self._save(time.time())

    def take_return(self) -> bool:
        """Vrai une fois quand il répond de nouveau après avoir été signalé absent, ou après un réveil raté."""
        back, self._returned = self._returned, False
        return back

    def payload(self) -> dict[str, Any]:
        return {"seen_at": self.seen, "sleep_asked": self.asked is not None and not self.wake_failed,
                "unreachable": self.wake_failed, "here": self.here}

    def describe(self, label: str) -> str:
        """Début d'une réponse quand il est muet."""
        if self.here:
            return f"Nova ne voit plus {label} : {self.here}."
        if self.wake_failed:
            seen = f"vu pour la dernière fois {when(self.seen)}, et " if self.seen else ""
            return (f"{label} est injoignable : {seen}le dernier réveil est resté sans réponse. Il faut sans doute "
                    "l'allumer sur place.")
        if self.asked is not None:
            return f"{label} est en veille."
        seen = f", vu pour la dernière fois {when(self.seen)}" if self.seen else ""
        return f"{label} ne répond pas (éteint ou en veille{seen})."
