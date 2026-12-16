"""Mise à jour en un clic (Réglages) : y a-t-il du nouveau, lancer scripts/update.sh, suivre son état.

Le script tourne détaché du backend (nouvelle session) : il relance lui-même les services à la fin, backend
compris, et revient à la version d'avant si une étape échoue. Sous Windows et dans Docker, la mise à jour
se fait autrement (install.ps1, docker compose) : l'interface le dit.

Le backend regarde aussi tout seul, une fois par heure, s'il y a du nouveau (check_forever) : le Studio le signale
sur le bouton Réglages, et une notification part une seule fois par nouvelle version. Après une mise à jour
réussie, « Revenir à la version précédente » (rollback) défait la dernière, tant que rien n'a changé depuis.

Le redémarrage de la fin couperait le travail en cours (tours, sessions « Confier à Claude », conversation
vocale). Trois façons de lancer : tout de suite (refusé si Nova travaille), « quand Nova aura fini » (mise à jour
en attente, gardée dans <données>/update-pending.json et lancée par pending_forever dès que plus rien ne tourne),
ou « quand même » (main.py arrête d'abord les tours et les sessions). Dès que son lancement commence, et tant
qu'update.sh est là (relance des services comprise), Nova refuse le travail nouveau (UPDATING, blocking) : partie
seule, personne ne la voit, et le redémarrage le couperait quelques minutes plus tard.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import json
import logging
import os
import subprocess
import threading
import time
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any

from . import native, oskit
from .config import ROOT, settings

SCRIPT = ROOT / "scripts" / "update.sh"
CHECK_EVERY_S = 3600
log = logging.getLogger("nova.updater")
# Dernière vérification réussie (bouton ou boucle horaire), relue par le Studio sans refaire de git fetch.
_last: dict[str, Any] = {}
# Dernier échec, s'il est plus récent que la dernière réussite : Entretien le montre au lieu d'un « à jour » périmé.
_failure: dict[str, Any] = {}
_GIT_ENV = {"GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}
# Sans nouvelle étape depuis plus longtemps, Nova ne refuse plus le travail (étape bloquée : git fetch, installation),
# et un état « running » sans pid ne compte plus.
RUNNING_STALE_S = 1800
RUNNING_PID_STALE_S = 3 * 3600   # update.sh vivant : plafond de dernier recours avant qu'une autre puisse partir
PENDING_EVERY_S = 5      # une mise à jour en attente part au plus 5 s après la fin du travail en cours
ACTIONS = ("update", "rollback")
NO_PREVIOUS = "Pas de version précédente : Nova a changé depuis la dernière mise à jour"
UPDATING = "Mise à jour de Nova en cours : elle redémarre dans quelques minutes, réessaie ensuite"
ALREADY = "Une mise à jour est déjà en cours"
# Attente, annulation et lancement (départ de l'attente compris, _advance) lisent et écrivent update-pending.json
# l'un après l'autre : chacun tourne dans un fil à part (asyncio.to_thread).
_lock = threading.Lock()
# Lancement en route (garde-fous, arrêt des tâches de « quand même ») : Nova refuse déjà le travail nouveau, qui
# ne serait ni arrêté ni compté avant le départ. Lu et écrit seulement sur la boucle asyncio.
_starting = False
# Dernier update.sh lancé par ce backend : relevé à sa fin (poll), il ne reste pas en zombie, compté vivant.
_proc: subprocess.Popen[bytes] | None = None


class Busy(RuntimeError):
    """Du travail tourne encore au moment de lancer : la mise à jour ne part pas (l'attente, elle, continue)."""


def _status_file() -> Path:
    return settings.data_path / "update-status.json"


def _previous_file() -> Path:
    """Écrit par update.sh après une mise à jour réussie : {"from", "to", "at"}."""
    return settings.data_path / "update-previous.json"


def _notified_file() -> Path:
    return settings.data_path / "update-notified"


def _pending_file() -> Path:
    """Mise à jour (ou retour) en attente de la fin du travail : {"action", "state", "at", "message"}. Dans les
    données : un redémarrage du backend la garde, et tous les appareils la voient."""
    return settings.data_path / "update-pending.json"


def supported() -> tuple[bool, str]:
    # Nova de test (e2e/serve-backend.sh) lancé depuis un vrai dépôt : jamais de git fetch ni de mise à jour de ce
    # dépôt, ni de relance des vrais services.
    if os.environ.get("NOVA_UPDATES_OFF"):
        return False, "Mises à jour désactivées pour cette instance (NOVA_UPDATES_OFF)"
    if oskit.IS_WIN:
        return False, "Sous Windows : relance scripts/install.ps1 pour mettre Nova à jour"
    if not (ROOT / ".git").exists():
        return False, ("Installation sans dépôt git (Docker ?) : sur l'hôte, dans le dossier de Nova, "
                       "git pull puis docker compose up -d --build")
    if not SCRIPT.is_file():
        return False, "scripts/update.sh introuvable"
    return True, ""


async def _git(*args: str, timeout: float = 30, values: bool = False) -> tuple[int, str]:
    # Jamais de demande d'identifiants au terminal : le backend n'en a pas, git attendrait jusqu'au délai.
    # Sans verrou facultatif : la vérification horaire (git status) ne fait pas échouer un commit lancé au même moment.
    # `values` : sortie lue comme une valeur (commit, nombre, branche) ; un avertissement de git sur la sortie
    # d'erreur ne s'y mêle pas.
    return await oskit.run("git", "-C", str(ROOT), *args, timeout=timeout, env=_GIT_ENV, stdout_only=values)


def _count(text: str) -> int:
    """Nombre rendu par git rev-list --count ; 0 si la sortie n'en est pas un (au lieu d'une erreur 500)."""
    try:
        return int(text.strip() or 0)
    except ValueError:
        return 0


def _fetch_error(detail: str, code: int) -> str:
    """Échec de git fetch en français, sans la sortie brute de git (en anglais, avec des chemins de la machine)."""
    low = detail.lower()
    if code == 124 or "timed out" in low or "timeout" in low:
        return "Dépôt injoignable : délai dépassé (réseau lent ou coupé)"
    if "could not resolve host" in low or "network" in low or "connection" in low or "unable to access" in low:
        return "Dépôt injoignable : réseau coupé ou GitHub inaccessible"
    if ("authentication" in low or "permission denied" in low or "could not read username" in low
            or "host key verification" in low or "publickey" in low):
        return "Dépôt injoignable : accès refusé (gh auth login ou clé SSH)"
    if "not found" in low or "does not appear to be a git repository" in low:
        return "Dépôt injoignable : dépôt introuvable (adresse de origin à vérifier)"
    return "Dépôt injoignable (réseau, adresse ou accès) ; le détail est dans le journal de Nova"


async def check() -> dict[str, Any]:
    ok, why = supported()
    code, current = await _git("rev-parse", "--short", "HEAD", values=True)
    out: dict[str, Any] = {"supported": ok, "reason": why, "current": current.strip() if code == 0 else None}
    if not ok:
        return out
    _, branch = await _git("rev-parse", "--abbrev-ref", "HEAD", values=True)
    _, url = await _git("remote", "get-url", "origin", values=True)
    # Le service n'a pas l'agent SSH : adresse HTTPS d'abord (identifiants de gh, dépôt privé compris), puis origin.
    https = url.strip().replace("git@github.com:", "https://github.com/")
    # Délai court : la vérification à la main passe par le relais de l'interface, qui coupe à 30 s.
    code, first = await _git("fetch", "-q", https, branch.strip(), timeout=12)
    err = ""
    if code != 0:
        code, err = await _git("fetch", "-q", "origin", branch.strip(), timeout=12)
    if code != 0:
        detail = err.strip() or first.strip()
        log.warning("vérification des mises à jour : git fetch a échoué (%s)", detail[:300])
        out.update(error=_fetch_error(detail, code))
        _failure.update(error=out["error"], at=time.time())
        return out
    _, remote = await _git("rev-parse", "--short", "FETCH_HEAD", values=True)
    _, behind = await _git("rev-list", "--count", "HEAD..FETCH_HEAD", values=True)
    _, ahead = await _git("rev-list", "--count", "FETCH_HEAD..HEAD", values=True)
    _, log_lines = await _git("log", "--format=%h %s", "-n", "10", "HEAD..FETCH_HEAD", values=True)
    _, dirty = await _git("status", "--porcelain", "--untracked-files=no", values=True)
    out.update(
        behind=_count(behind), ahead=_count(ahead),
        commits=[line for line in log_lines.splitlines() if line.strip()],
        dirty=bool(dirty.strip()), remote=remote.strip(), checked_at=time.time(),
    )
    _last.clear()
    _last.update(out)
    _failure.clear()
    return out


@functools.cache
def version() -> str | None:
    """Version de Nova en service (commit court), lue une fois : une mise à jour relance le backend. Donnée par
    /api/health, route ouverte, pour la page « Diagnostic » de Nova Studio. None sans dépôt git (Docker)."""
    if not (ROOT / ".git").exists():
        return None
    try:
        out = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True,
                             text=True, timeout=10, env={**os.environ, **_GIT_ENV})
    except (OSError, subprocess.SubprocessError):
        return None
    return (out.stdout.strip() or None) if out.returncode == 0 else None


def cached() -> dict[str, Any]:
    """Dernière vérification réussie connue (aucun accès réseau, aucun git), et l'échec qui l'a suivie s'il y en a un."""
    out = dict(_last)
    if _failure:
        out.update(check_error=_failure["error"], check_error_at=_failure["at"])
    return out


def running() -> bool:
    """Une mise à jour ou un retour tourne vraiment (status : update.sh vivant)."""
    return status().get("state") == "running"


def _booted_at() -> float:
    """Heure du démarrage de la machine : CLOCK_BOOTTIME (Linux) et CLOCK_MONOTONIC (macOS) comptent depuis, veille
    comprise."""
    clock = getattr(time, "CLOCK_BOOTTIME", getattr(time, "CLOCK_MONOTONIC", None))
    return time.time() - time.clock_gettime(clock) if clock is not None else 0.0


def _alive(pid: int, at: float) -> bool:
    """update.sh tourne encore sous ce pid. Un état écrit avant le démarrage de la machine (coupure en pleine mise à
    jour) vient d'un script mort : le numéro a pu être repris depuis par un autre processus (services de Nova,
    ouverture à la session)."""
    if _proc is not None and _proc.pid == pid:
        return _proc.poll() is None
    if at < _booted_at():
        return False
    if os.name == "nt":   # os.kill(pid, 0) y termine le processus : seuls les plafonds d'âge en décident
        return True
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, PermissionError):   # fini, ou numéro repris par le processus d'un autre
        return False
    except OSError:
        return True
    return True


def _live(current: dict[str, Any]) -> bool:
    """update.sh est encore là derrière cet état. Il écrit son pid à chaque étape : un script tué en route
    (redémarrage du service qui l'emporte avec lui, manque de mémoire, coupure de courant) ne compte plus, et une
    étape longue (git fetch bloqué, build lent) ne le fait pas croire fini, ce qui laisserait partir une seconde
    mise à jour à côté. Le plafond de RUNNING_PID_STALE_S reste en dernier recours (pid repris sans redémarrage de
    la machine). Sans pid (« running » écrit par le backend juste avant de le lancer, ou par un update.sh d'avant ce
    suivi), l'âge seul en décide."""
    at = float(current.get("at") or 0)
    pid = current.get("pid") or (_proc.pid if _proc is not None else None)
    if isinstance(pid, int):
        return time.time() - at < RUNNING_PID_STALE_S and _alive(pid, at)
    return current.get("state") == "running" and time.time() - at < RUNNING_STALE_S


def blocking() -> bool:
    """Le travail nouveau est refusé (UPDATING) : lancement en route, ou update.sh encore là, quel que soit son état
    (il écrit son issue juste avant de relancer les services, ce qui couperait ce travail). Pas plus de
    RUNNING_STALE_S sans nouvelle étape : une étape bloquée ne coupe pas Nova pendant des heures."""
    if _starting:
        return True
    current = _read_status()
    return time.time() - float(current.get("at") or 0) < RUNNING_STALE_S and _live(current)


@contextlib.contextmanager
def starting() -> Iterator[None]:
    """Lancement en route (main._update, départ de l'attente) : dès l'entrée, Nova refuse le travail nouveau
    (blocking), et le travail compté ensuite ne peut plus que finir. Lève RuntimeError si un autre lancement est en
    route ou qu'une mise à jour tourne."""
    global _starting
    if blocking() or running():
        raise RuntimeError(ALREADY)
    _starting = True
    try:
        yield
    finally:
        _starting = False


def can_update(info: dict[str, Any]) -> bool:
    """Le bouton « Mettre à jour » marcherait : nouveautés, ni modifications locales ni commits non poussés."""
    return (bool(info.get("supported")) and not info.get("error") and not info.get("dirty")
            and not info.get("ahead") and int(info.get("behind") or 0) > 0)


async def check_forever(on_new: Callable[[dict[str, Any]], Awaitable[None]]) -> None:
    """Vérification toutes les heures. `on_new` est appelé une seule fois par nouvelle version distante (son
    commit est retenu dans <données>/update-notified), et seulement si la mise à jour est possible en un clic."""
    await asyncio.sleep(60)   # après le démarrage : pas de git fetch pendant que les services se relancent
    while True:
        try:
            if not running():
                info = await check()
                remote = str(info.get("remote") or "")
                if can_update(info) and remote and remote != _read(_notified_file()):
                    _notified_file().write_text(remote, encoding="utf-8")
                    await on_new(info)
        except Exception as exc:  # noqa: BLE001 - une vérification ratée ne coupe pas la boucle
            log.exception("vérification des mises à jour")
            # Montrée dans les Réglages (« Dernière vérification ratée ») au lieu de disparaître dans le journal.
            _failure.update(error=f"Vérification impossible ({type(exc).__name__}) ; détail dans le journal",
                            at=time.time())
        await asyncio.sleep(CHECK_EVERY_S)


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def previous() -> dict[str, Any] | None:
    """Version d'avant la dernière mise à jour réussie, si Nova est toujours exactement sur celle-ci."""
    try:
        prev = json.loads(_previous_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(prev, dict) or not prev.get("from") or not prev.get("to"):
        return None
    try:
        head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True,
                              text=True, timeout=10, env=os.environ | _GIT_ENV).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    if not head or not (head.startswith(prev["to"]) or prev["to"].startswith(head)):
        return None   # Nova a changé depuis (autre mise à jour, commit local) : plus de retour possible
    return {"from": prev["from"], "to": prev["to"], "at": prev.get("at")}


def guards(action: str, waiting: bool = False) -> str:
    """Garde-fous d'une mise à jour (ou d'un retour), hors travail en cours : lève RuntimeError si l'un bloque,
    sinon rend le message de départ. Revérifiés au moment où une mise à jour en attente part. `waiting` : mise en
    attente, ce qui peut finir d'ici le départ ne bloque pas encore (reconstruction de Nova Studio, attendue elle
    aussi ; modifications du dépôt, qu'une session « Confier à Claude » en cours commite souvent à la fin)."""
    message = "Mise à jour lancée"
    if action == "rollback":
        prev = previous()
        if not prev:
            raise RuntimeError(NO_PREVIOUS)
        message = f"Retour à la version {prev['from']} lancé"
    ok, why = supported()
    if not ok:
        raise RuntimeError(why)
    if running():
        raise RuntimeError(ALREADY)
    # Nova Studio se construit depuis native_app/ : changer les sources en pleine construction mélangerait deux
    # versions dans l'appli publiée.
    if not waiting and native.build_status().get("state") == "running":
        raise RuntimeError("Nova Studio est en train de se reconstruire (quelques minutes) : attends la fin")
    # update.sh refuserait aussitôt (et sans le dire à personne si la mise à jour partait seule) : refus ici.
    if not waiting and dirty():
        raise RuntimeError("Modifications non commitées dans le dépôt de Nova : commite-les ou annule-les d'abord")
    return message


def launch(action: str, busy: Callable[[], str] | None = None) -> dict[str, Any]:
    """Lance update.sh (détaché). `busy` : travail que le redémarrage de la fin couperait (texte de main._busy,
    « 1 tâche et une conversation vocale », vide si rien ne tourne), relu juste avant le départ."""
    with _lock:
        return _launch(action, busy)


def _launch(action: str, busy: Callable[[], str] | None = None,
            waited: dict[str, Any] | None = None) -> dict[str, Any]:
    """Sous _lock. `waited` : la mise à jour part de l'attente, dont l'issue reste suivie (état « started »)."""
    global _proc
    message = guards(action)
    if busy and (work := busy()):
        verb = "revenir en arrière" if action == "rollback" else "mettre à jour"
        raise Busy(f"Nova travaille encore : {work}. Attends la fin avant de {verb}, Nova redémarre à la fin")
    env = os.environ | _GIT_ENV | {"NOVA_DATA_DIR": str(settings.data_path), "PATH": oskit.tool_path()}
    # Écrit avant le départ : un update.sh qui finit très vite (dépôt modifié, injoignable) écrit son issue après.
    _proc = None
    before = _status_file().read_text(encoding="utf-8") if _status_file().exists() else None
    _status_file().write_text(json.dumps({"state": "running", "action": action, "at": time.time(),
                                          "message": message}), encoding="utf-8")
    # Nouvelle session : le script survit au redémarrage du backend qu'il provoque lui-même.
    args = ["--rollback"] if action == "rollback" else []
    try:
        _proc = subprocess.Popen(["/bin/bash", str(SCRIPT), *args], cwd=ROOT, env=env, start_new_session=True,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as exc:
        if before is None:
            _status_file().unlink(missing_ok=True)
        else:
            _status_file().write_text(before, encoding="utf-8")
        raise RuntimeError(f"update.sh n'a pas pu démarrer : {exc}") from exc
    if waited is None:
        _pending_file().unlink(missing_ok=True)   # lancée : plus rien n'attend
    else:
        # Partie sans personne devant l'écran : son issue est suivie (gardée dans les données, le redémarrage de la
        # fin de la mise à jour relance aussi ce backend).
        _pending_file().write_text(json.dumps({**waited, "state": "started", "at": time.time()}), encoding="utf-8")
    return {"ok": True}


def dirty() -> bool:
    """Fichiers suivis modifiés dans le dépôt (même règle qu'update.sh, qui refuse alors de mettre à jour)."""
    try:
        out = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=no"],
                             capture_output=True, text=True, timeout=20, env=os.environ | _GIT_ENV)
    except (OSError, subprocess.SubprocessError):
        return False
    return out.returncode == 0 and bool(out.stdout.strip())


def _load_pending() -> dict[str, Any] | None:
    """Fichier de l'attente, état « started » compris (mise à jour partie de l'attente, dont l'issue est suivie)."""
    try:
        p = json.loads(_pending_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(p, dict) or p.get("action") not in ACTIONS:
        return None
    return p if p.get("state") in {"waiting", "failed", "started"} else None


def pending() -> dict[str, Any] | None:
    """Mise à jour en attente (« waiting ») ou qui n'a pas pu partir ou aboutir (« failed », avec la raison)."""
    p = _load_pending()
    return p if p and p["state"] != "started" else None


def wait(action: str) -> dict[str, Any]:
    """« Attendre la fin » : la mise à jour partira seule dès que plus rien ne tourne (pending_forever). Les
    garde-fous sont vérifiés maintenant (rien ne sert d'attendre une mise à jour impossible) et au départ. Une
    reconstruction de Nova Studio en cours, ou un dépôt modifié, ne sont pas des refus : ils peuvent finir d'ici là
    (guards), et sinon l'attente devient un échec au départ, notifié."""
    with _lock:
        guards(action, waiting=True)
        p = {"action": action, "state": "waiting", "at": time.time()}
        _pending_file().write_text(json.dumps(p), encoding="utf-8")
        return p


def cancel_pending(finished_only: bool = False, at: float | None = None) -> dict[str, bool]:
    """Annule la mise à jour en attente, ou efface l'échec d'une mise à jour qui n'a pas pu partir. Déjà partie
    (« started ») : rien n'est annulé, et son suivi reste (un échec sera dit) ; `started` le signale.
    `at` : celle que la page montre. Remplacée entre-temps sur un autre appareil (nouvelle attente, autre échec),
    elle reste : la page relit l'état.
    `finished_only` : « Effacer » d'un échec déjà montré par la page qui suivait la mise à jour. Le suivi d'une
    mise à jour partie de l'attente et finie s'efface aussi (son échec ne revient pas plus tard, notifié), mais
    une attente créée entre-temps sur un autre appareil reste.
    Un échec effacé l'est pour tous les appareils : Entretien ne le remontre plus (`dismissed`)."""
    with _lock:
        p = _load_pending()
        state = p["state"] if p else None
        if state == "started" and (not finished_only or running()):
            return {"ok": False, "started": True}
        replaced = p is not None and state != "started" and at is not None and p.get("at") != at
        if (state == "waiting" and finished_only) or replaced:
            return {"ok": False, "started": False}
        _pending_file().unlink(missing_ok=True)
        if state == "failed" or finished_only:
            current = _read_status()
            if status().get("state") in {"failed", "rolled_back"}:
                _status_file().write_text(json.dumps({**current, "dismissed": True}), encoding="utf-8")
        return {"ok": p is not None, "started": False}


def _fail_pending(p: dict[str, Any], message: str) -> dict[str, Any]:
    failed = {**p, "state": "failed", "at": time.time(), "message": message}
    _pending_file().write_text(json.dumps(failed), encoding="utf-8")
    log.warning("mise à jour en attente : %s", message)
    return failed


def _started_outcome(p: dict[str, Any]) -> dict[str, Any] | None:
    """Issue d'une mise à jour partie de l'attente : un échec (update.sh refuse vite un dépôt injoignable ou divergé,
    ou revient en arrière si une étape casse) devient l'échec de l'attente, comme un refus au départ."""
    if running():
        return None
    st = status()
    if st.get("state") == "ok":
        _pending_file().unlink(missing_ok=True)
        return None
    if st.get("state") in {"failed", "rolled_back"} and st.get("message"):
        return _fail_pending(p, str(st["message"]))
    what = "Le retour à la version précédente s'est arrêté" if p["action"] == "rollback" else \
        "La mise à jour s'est arrêtée"
    return _fail_pending(p, f"{what} sans finir : voir logs/update.log")


async def run_pending(busy: Callable[[], str]) -> dict[str, Any] | None:
    """Lance la mise à jour en attente si plus rien ne tourne (`busy` : travail en cours, texte vide sinon ; il
    compte la voix et la reconstruction de Nova Studio, qui finit seule et fait donc attendre, comme main._busy).
    Si un autre garde-fou bloque, l'attente devient un échec, avec sa raison, jusqu'à ce qu'on l'efface ; de même
    si la mise à jour partie échoue."""
    p = _load_pending()
    if not p or p["state"] == "failed":
        return None
    if p["state"] == "started":
        return await asyncio.to_thread(_advance, busy)
    # Un autre lancement en route (« quand même », bouton) décide : il emporte aussi l'attente.
    if busy() or blocking() or running():
        return None
    # Rien entre la lecture de `busy` et le départ (même boucle, pas d'attente) : le travail nouveau est refusé dès
    # ici, et `busy` est relu juste avant de lancer update.sh.
    with starting():
        return await asyncio.to_thread(_advance, busy)


def _advance(busy: Callable[[], str] | None = None) -> dict[str, Any] | None:
    """Suite de l'attente, sous _lock : relue, car elle a pu être annulée ou la mise à jour lancée ailleurs depuis."""
    with _lock:
        p = _load_pending()
        if not p or p["state"] == "failed":
            return None
        if p["state"] == "started":
            return _started_outcome(p)
        try:
            return _launch(p["action"], busy, waited=p)
        except Busy:
            return None   # du travail a commencé juste avant : l'attente continue
        except RuntimeError as exc:
            return _fail_pending(p, _could_not_start(p["action"], str(exc)))


def _could_not_start(action: str, reason: str) -> str:
    """« La mise à jour n'a pas pu partir. Modifications non commitées… » : la raison (garde-fou) reste une phrase
    à part."""
    what = "Le retour à la version précédente" if action == "rollback" else "La mise à jour"
    return f"{what} n'a pas pu partir. {reason}"


async def pending_forever(busy: Callable[[], str], on_failed: Callable[[str, str], Awaitable[None]],
                          settle_s: float = 0) -> None:
    """`on_failed(action, raison)` : la mise à jour attendue n'a pas pu partir, ou partie, elle a échoué. Personne
    ne regarde peut-être l'écran à ce moment (« Attendre la fin », puis le téléphone posé) : une notification le dit.
    `settle_s` : délai avant le premier essai. Au démarrage du backend, le travail qui ne passe pas par lui n'a pas
    encore été vu : une conversation vocale (service à part, qui survit au redémarrage) ne se voit qu'à sa phrase
    suivante."""
    await asyncio.sleep(settle_s)
    while True:
        try:
            out = await run_pending(busy)
            if out and out.get("state") == "failed":
                await on_failed(str(out["action"]), str(out["message"]))
        except Exception:  # noqa: BLE001 - un essai raté ne coupe pas la boucle
            log.exception("mise à jour en attente")
        await asyncio.sleep(PENDING_EVERY_S)


def _read_status() -> dict[str, Any]:
    try:
        current = json.loads(_status_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return current if isinstance(current, dict) else {}


def status() -> dict[str, Any]:
    """État écrit par update.sh. Un « running » sans script vivant derrière (tué en route) se lit comme un échec :
    le Studio ne suit pas une mise à jour qui ne tourne plus, et l'attente partie seule le notifie."""
    current = _read_status()
    if not current:
        return {"state": "none"}
    if current.get("state") == "running" and not _live(current):
        what = "Le retour à la version précédente s'est arrêté" if current.get("action") == "rollback" else \
            "La mise à jour s'est arrêtée"
        current = {**current, "state": "failed", "message": f"{what} sans finir : voir logs/update.log"}
    return current
