"""Entretien : sauvegarde de nuit et état de santé de la machine maison.

Sauvegarde : chaque nuit (3 h 30) ou à la demande, une copie cohérente des bases (conversations, todo et
journal des tickets, par l'API de sauvegarde de SQLite, même pendant l'écriture), des appareils appairés, des
abonnements aux notifications et de la configuration locale, dans <données>/backups/AAAA-MM-JJ. Les 7
dernières sont gardées. Les clés cloud (cloud.env) et le jeton d'alimentation du PC (power_token) y sont aussi,
en chmod 600 comme la clé VAPID. La mémoire n'y est pas (c'est un
dossier que tu synchronises déjà), sauf les notes prises dans le Studio (« Prises de notes » : texte, transcription, photos),
qui n'existent nulle part ailleurs ; un fichier inchangé d'un jour à l'autre n'y prend pas de place en plus. Une sauvegarde ratée est notée (erreur et heure, montrées dans Réglages > Entretien) et retentée une heure
plus tard, pas toutes les 5 minutes.

État de santé : services, dernières erreurs des journaux, quota GitHub, place sur le disque, sauvegardes.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import oskit, services
from .config import LOCAL_CONFIG_PATH, ROOT, settings

log = logging.getLogger("nova.maintenance")

KEEP = 7
BACKUP_AT = (3, 30)
_DATABASES = ("nova.sqlite3", "tasks.db")
_FILES = ("devices.json", "push_subscriptions.json", "vapid_private.pem", "board-cache.json", "cloud.env")
RETRY_S = 3600            # sauvegarde de nuit ratée : nouvel essai une heure plus tard
ERROR_KEY = "backup_error"   # kv : dernière erreur de sauvegarde {"error", "at"}, None après une réussite
# Le jour, suivi s'il y a lieu de « -avant-restauration-HHMMSS » (copie de sécurité interrompue).
_DEBRIS = re.compile(r"\.(\d{4}-\d{2}-\d{2}(?:-avant-restauration-\d{6})?)\.(tmp|old)")


def backups_dir() -> Path:
    return settings.data_path / "backups"


DB_WAIT_S = 120   # base verrouillée par une autre écriture : au-delà, la sauvegarde échoue (et sera retentée)


def _copy_db(src: Path, dst: Path) -> None:
    # closing() : « with sqlite3.connect » valide la transaction mais ne ferme pas la base. Sous Windows, un fichier
    # resté ouvert empêche de renommer ou supprimer le dossier de la sauvegarde (deuxième sauvegarde du jour).
    deadline = time.monotonic() + DB_WAIT_S

    def progress(status: int, _remaining: int, _total: int) -> None:
        # SQLite réessaie sans fin tant que la base est verrouillée : le bouton Sauvegarder restait bloqué.
        if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) and time.monotonic() > deadline:
            raise TimeoutError(f"{src.name} verrouillée depuis plus de {DB_WAIT_S} s")

    with closing(sqlite3.connect(src)) as source, closing(sqlite3.connect(dst)) as target:
        source.backup(target, pages=256, progress=progress)


# Bouton « Sauvegarder » depuis deux appareils, ou pendant la sauvegarde de nuit : les deux partageraient le
# dossier temporaire du jour et se détruiraient l'une l'autre. Les deux passent par un fil de ce processus.
_BACKUP_LOCK = threading.Lock()


# ---------------------------------------------------------------- copie hors de la machine (disque, NAS, cloud)
MIRROR_KEY = "backup_mirror"          # kv : dossier choisi dans Réglages > Entretien ("" = aucune copie)
MIRROR_STATE_KEY = "backup_mirror_state"   # kv : {"at", "day", "error"} de la dernière copie
MIRROR_FOLDER = "Nova sauvegardes"
# Jamais recopiés ailleurs : de quoi piloter le PC ou se faire passer pour Nova (jetons, clés). La copie sert à
# retrouver ses données, pas à cloner l'installation.
# config.local.yaml aussi : le jeton du PC peut y être écrit en clair (desktop.power_token).
_MIRROR_SKIP = {"power_token", "vapid_private.pem", "cloud.env", "devices.json", "push_subscriptions.json",
                "config.local.yaml"}
# Marque posée dans chaque copie faite par Nova : seules celles-là sont supprimées au-delà de KEEP (jamais un dossier
# daté qui appartient à quelqu'un d'autre, ni ce que vise un lien symbolique).
_MIRROR_MARK = ".copie-nova"


def mirror_root(path: str) -> Path:
    return Path(path).expanduser() / MIRROR_FOLDER


def check_mirror(path: str) -> str:
    """Dossier de copie valable ou ValueError en clair : chemin absolu, dossier existant où l'on peut écrire,
    hors des données de Nova (une copie dans ses propres données ne protège de rien)."""
    p = Path(path).expanduser()
    if not p.is_absolute():
        raise ValueError("Chemin complet attendu (ex. /Volumes/Disque ou ~/Library/Mobile Documents/…)")
    if not p.is_dir():
        raise ValueError(f"Dossier introuvable : {p} (disque branché ?)")
    target = p.resolve()
    for inside in (settings.data_path.resolve(), settings.memory_path.resolve()):
        # Données ou mémoire de Nova : chaque sauvegarde recopierait les précédentes, et l'index de la mémoire y
        # retrouverait les notes mises à la corbeille.
        if target == inside or inside in target.parents:
            raise ValueError("Choisis un dossier hors des données et de la mémoire de Nova (un autre disque, un NAS, "
                             "un dossier synchronisé)")
    if mirror_root(str(p)).is_symlink():
        raise ValueError(f"« {MIRROR_FOLDER} » est un lien symbolique dans {p} : remplace-le par un vrai dossier")
    if not os.access(target, os.W_OK):
        raise ValueError(f"Écriture refusée dans {p}")
    return str(p)


def mirror_backup(folder: str, path: str) -> dict[str, Any]:
    """Recopie la sauvegarde `folder` dans <path>/Nova sauvegardes/<folder> (dossier temporaire puis renommage :
    jamais de copie à moitié faite sous le bon nom), puis n'y garde que les KEEP plus récentes. Les fichiers
    secrets (_MIRROR_SKIP) restent sur la machine."""
    src = backups_dir() / folder
    dest_root = mirror_root(check_mirror(path))
    dest_root.mkdir(exist_ok=True)
    tmp, final, old = dest_root / f".{folder}.tmp", dest_root / folder, dest_root / f".{folder}.old"
    # Restes d'une copie ratée un autre jour (disque plein, NAS coupé) : jamais repris, ils gardaient leur place.
    for p in dest_root.iterdir():
        if p.is_dir() and not p.is_symlink() and p.name.startswith(".") and p.name.endswith(".tmp") \
                and _DAY.fullmatch(p.name[1:-4]):
            shutil.rmtree(p, ignore_errors=True)
    # Place faite avant de copier : sur un disque plein, la copie du jour ratait à chaque fois, et le tri des
    # anciennes (après une copie réussie) ne venait jamais. Les KEEP − 1 plus récentes restent, plus celle du jour.
    for p in _mirror_days(dest_root, but=folder)[KEEP - 1:]:
        shutil.rmtree(p, ignore_errors=True)
    # symlinks=True : un lien est recopié comme lien, jamais suivi (son contenu peut être n'importe quel fichier).
    shutil.copytree(src, tmp, symlinks=True, ignore=lambda _d, names: [n for n in names if n in _MIRROR_SKIP])
    (tmp / _MIRROR_MARK).write_text("Copie d'une sauvegarde de Nova\n", encoding="utf-8")
    os.chmod(tmp / _MIRROR_MARK, 0o600)
    shutil.rmtree(old, ignore_errors=True)
    if final.exists():
        final.rename(old)
    tmp.rename(final)
    shutil.rmtree(old, ignore_errors=True)
    _adopt_old_copies(dest_root)
    for p in _mirror_days(dest_root)[KEEP:]:
        shutil.rmtree(p, ignore_errors=True)
    return {"day": folder, "path": str(final)}


def _mirror_days(dest_root: Path, but: str = "") -> list[Path]:
    """Copies datées faites par Nova (marquées) dans le dossier miroir, de la plus récente à la plus ancienne."""
    return sorted((p for p in dest_root.iterdir() if p.is_dir() and not p.is_symlink() and _DAY.fullmatch(p.name)
                   and p.name != but and (p / _MIRROR_MARK).is_file()), reverse=True)


def _adopt_old_copies(dest_root: Path) -> None:
    """Copies faites avant la marque (première version de la copie ailleurs) : reconnues à leurs bases de Nova,
    marquées (pour être supprimées au-delà de KEEP) et vidées de ce qui ne doit plus en sortir (jeton du PC)."""
    for p in dest_root.iterdir():
        if (p.is_dir() and not p.is_symlink() and _DAY.fullmatch(p.name) and not (p / _MIRROR_MARK).exists()
                and any((p / db).is_file() for db in _DATABASES)):
            for name in _MIRROR_SKIP:
                with contextlib.suppress(OSError):
                    (p / name).unlink()
            with contextlib.suppress(OSError):   # copie en lecture seule : laissée telle quelle
                (p / _MIRROR_MARK).write_text("Copie d'une sauvegarde de Nova\n", encoding="utf-8")


def mirror_after_backup(result: dict[str, Any], memory: Any) -> None:
    """Après une sauvegarde réussie : la copie ailleurs, si un dossier est choisi. Son échec (disque débranché)
    est noté pour les Réglages, sans faire échouer la sauvegarde elle-même."""
    if memory is None:
        return
    path = memory.kv_get(MIRROR_KEY) or ""
    if not path or _SAFETY.fullmatch(result["day"]):
        return
    try:
        mirror_backup(result["day"], path)
        memory.kv_set(MIRROR_STATE_KEY, {"at": time.time(), "day": result["day"], "error": None})
    except Exception as exc:  # noqa: BLE001 - montré dans les Réglages
        log.warning("copie de la sauvegarde vers %s impossible : %s", path, exc)
        memory.kv_set(MIRROR_STATE_KEY, {"at": time.time(), "day": result["day"], "error": str(exc)[:300]})


def backup_now(memory: Any = None) -> dict[str, Any]:
    """Copie du jour (remplace celle du même jour), puis ne garde que les KEEP plus récentes. Avec `memory`,
    la dernière erreur (ou son absence après une réussite) est notée pour Réglages > Entretien."""
    # Une restauration en cours (_RESTORE_LOCK) remplace les données partie par partie : la sauvegarde l'attend,
    # sinon elle copierait un mélange d'avant et d'après. Même ordre que la restauration (restauration puis
    # sauvegarde) : pas d'interblocage.
    with _RESTORE_LOCK, _BACKUP_LOCK:
        try:
            result = _backup_now()
            _drop_orphan_audio()
        except Exception as exc:
            if memory is not None:
                memory.kv_set(ERROR_KEY, {"error": f"{type(exc).__name__}: {exc}"[:300], "at": time.time()})
            raise
    if memory is not None:
        memory.kv_set(ERROR_KEY, None)
    mirror_after_backup(result, memory)
    return result


def _drop_orphan_audio() -> None:
    """Audio d'enregistrement (gardé hors des sauvegardes) d'une note qui n'existe plus nulle part : ni dans les
    notes, ni à la corbeille, ni dans une sauvegarde gardée (une restauration a pu la faire disparaître). Effacé
    seulement quand plus aucune sauvegarde ne peut la ramener : défaire la restauration redonne ses notes avec
    leur audio. Un échec n'empêche pas la sauvegarde."""
    from . import notes

    base = notes.audio_root()
    # Dossier des notes absent (déplacé, disque pas monté) : tout l'audio paraîtrait orphelin ; rien n'est effacé.
    if not base.is_dir() or not notes.root().is_dir():
        return
    known: set[str] = set()
    for folder in [notes.root(), notes.trash_root()] + [
            backups_dir() / b for b in os.listdir(backups_dir()) if not b.startswith(".")]:
        for sub in ("", *_NOTES_DIRS):
            d = folder / sub if sub else folder
            if d.is_dir() and (sub or folder in (notes.root(), notes.trash_root())):
                known.update(x.name for x in d.iterdir())
    for d in base.iterdir():
        if d.is_dir() and d.name not in known:
            try:
                shutil.rmtree(d)
                log.info("audio sans note effacé : %s", d.name)
            except OSError:
                log.exception("audio sans note : %s", d.name)


def _prune_debris(root: Path, day: str) -> None:
    """Dossiers .<jour>.tmp / .<jour>.old laissés par une sauvegarde interrompue (arrêt, disque plein) les jours
    précédents : jamais repris, ils s'accumulaient."""
    for p in root.iterdir():
        m = _DEBRIS.fullmatch(p.name)
        if m and m.group(1) != day:
            final = root / m.group(1)
            if m.group(2) == "old" and p.is_dir() and any(p.iterdir()) and not final.exists():
                p.rename(final)   # arrêt entre les deux renommages : c'est la seule copie de ce jour
                continue
            shutil.rmtree(p, ignore_errors=True)


def _extra_files() -> list[tuple[Path, str]]:
    """Fichiers hors de la liste fixe : le jeton d'alimentation du PC (son chemin vient de la config)."""
    from .config import expand
    return [(expand(settings.desktop.power_token_file), "power_token")]


def _copy_notes(root: Path, day: str, tmp: Path) -> int:
    """Notes prises dans le Studio (texte, transcription, photos ; pas l'audio) : seule partie de la mémoire
    sauvegardée, parce qu'elle n'existe nulle part ailleurs. Un fichier inchangé depuis la copie précédente y
    est lié (lien physique) au lieu d'être recopié : sept jours de copies ne prennent pas sept fois la place."""
    from .notes import root as notes_root

    src_root = notes_root()
    if not src_root.is_dir():
        return 0
    earlier = sorted((p for p in root.iterdir() if p.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.name)
                      and p.name < day), reverse=True)
    before = earlier[0] / "Prises de notes" if earlier else None
    count = 0
    for src in src_root.rglob("*"):
        # Lien symbolique jamais suivi : posé dans le dossier des notes (synchronisé), il ferait entrer n'importe quel
        # fichier de la machine (clés, jetons) dans la sauvegarde, puis dans sa copie ailleurs.
        if src.is_symlink() or not src.is_file() or src.suffix in (".tmp", ".part") or src.name.startswith("."):
            continue
        rel = src.relative_to(src_root)
        dst = tmp / "Prises de notes" / rel
        dst.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        old = before / rel if before else None
        try:
            st = src.stat()
            try:
                if old is not None and old.is_file() and old.stat().st_size == st.st_size \
                        and int(old.stat().st_mtime) == int(st.st_mtime):
                    os.link(old, dst)
                else:
                    shutil.copy2(src, dst)
                    os.chmod(dst, 0o600)
            except FileNotFoundError:
                raise
            except OSError:
                shutil.copy2(src, dst)   # système sans liens physiques : copie simple
                os.chmod(dst, 0o600)
        except FileNotFoundError:
            continue   # page mise à la corbeille ou fichier remplacé pendant la copie : la suite est sauvée
        count += 1
    return count


def _copy_trash(tmp: Path) -> int:
    """Pages mises à la corbeille (30 jours, restaurables) : elles n'existent nulle part ailleurs non plus."""
    from .notes import trash_root

    src_root = trash_root()
    if not src_root.is_dir():
        return 0
    count = 0
    for src in src_root.rglob("*"):
        if src.is_symlink() or not src.is_file() or src.suffix in (".tmp", ".part"):
            continue
        dst = tmp / "Corbeille des notes" / src.relative_to(src_root)
        dst.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            shutil.copy2(src, dst)
            os.chmod(dst, 0o600)
        except FileNotFoundError:
            continue   # restaurée ou purgée pendant la copie
        count += 1
    return count


SAFETY_KEEP = 3   # copies faites avant une restauration, gardées à part des sauvegardes de nuit
_SAFETY = re.compile(r"\d{4}-\d{2}-\d{2}-avant-restauration-\d{6}")


def _backup_now(name: str | None = None) -> dict[str, Any]:
    """Copie dans <sauvegardes>/<name> (par défaut le jour, qui remplace celle du même jour)."""
    day = datetime.now().strftime("%Y-%m-%d")
    name = name or day
    root = backups_dir()
    root.mkdir(parents=True, exist_ok=True)
    os.chmod(root, 0o700)
    _prune_debris(root, day)
    tmp = root / f".{name}.tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()
    try:
        return _fill_and_publish(root, day, tmp, name)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)   # rien de partiel ne reste derrière une sauvegarde ratée
        previous, final = root / f".{name}.old", root / name
        if previous.is_dir() and not final.exists():   # échec entre les deux renommages : copie du jour remise
            previous.rename(final)
        raise


def _fill_and_publish(root: Path, day: str, tmp: Path, folder: str) -> dict[str, Any]:
    saved: list[str] = []
    for name in _DATABASES:
        src = settings.data_path / name
        if src.is_file():
            _copy_db(src, tmp / name)
            saved.append(name)
    for name in _FILES:
        src = settings.data_path / name
        if src.is_file():
            shutil.copy2(src, tmp / name)
            saved.append(name)
    if LOCAL_CONFIG_PATH.is_file():
        shutil.copy2(LOCAL_CONFIG_PATH, tmp / "config.local.yaml")
        saved.append("config.local.yaml")
    for src, name in _extra_files():
        if src.is_file() and name not in saved:
            shutil.copy2(src, tmp / name)
            saved.append(name)
    for f in tmp.iterdir():
        if f.is_file():
            os.chmod(f, 0o600)
    notes = _copy_notes(root, day, tmp)
    if notes:
        saved.append(f"Prises de notes ({notes} fichiers)")
    trashed = _copy_trash(tmp)
    if trashed:
        saved.append(f"Corbeille des notes ({trashed} fichiers)")
    final = root / folder
    # L'ancienne copie du jour est mise de côté avant d'être supprimée : le dossier du jour ne manque jamais.
    previous = root / f".{folder}.old"
    shutil.rmtree(previous, ignore_errors=True)
    if final.exists():
        final.rename(previous)
    tmp.rename(final)
    shutil.rmtree(previous, ignore_errors=True)
    # Seuls les jours passés comptent : un dossier daté dans le futur (horloge fausse un jour) ne prend pas la
    # place des vraies copies ; il n'est pas supprimé non plus.
    old = sorted((p for p in root.iterdir() if p.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.name)
                  and p.name <= day), reverse=True)[KEEP:]
    old += sorted((p for p in root.iterdir() if p.is_dir() and _SAFETY.fullmatch(p.name)),
                  reverse=True)[SAFETY_KEEP:]
    for p in old:
        shutil.rmtree(p, ignore_errors=True)
    size = sum(f.stat().st_size for f in final.rglob("*") if f.is_file())
    log.info("sauvegarde %s : %s fichiers, %.1f Mo", folder, len(saved), size / 1e6)
    return {"day": folder, "label": _label(folder), "files": saved, "size_mb": round(size / 1e6, 2),
            "path": str(final)}


_MOIS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
         "novembre", "décembre")


def _label(name: str) -> str:
    """« 15 décembre 2026 », ou « 15 décembre 2026, avant restauration (19 h 15) » pour une copie de sécurité."""
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})(?:-avant-restauration-(\d{2})(\d{2})\d{2})?", name)
    if not m or not 1 <= int(m.group(2)) <= 12:
        return name
    day = f"{int(m.group(3))} {_MOIS[int(m.group(2)) - 1]} {m.group(1)}"
    return f"{day}, avant restauration ({m.group(4)} h {m.group(5)})" if m.group(4) else day


def backups() -> list[dict[str, Any]]:
    root = backups_dir()
    if not root.is_dir():
        return []
    out = []
    # Sauvegardes de nuit d'abord (la plus récente en tête), puis les copies faites avant une restauration.
    dirs = [p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")]
    dirs = sorted((p for p in dirs if not _SAFETY.fullmatch(p.name)), key=lambda p: p.name, reverse=True) + \
        sorted((p for p in dirs if _SAFETY.fullmatch(p.name)), key=lambda p: p.name, reverse=True)
    for p in dirs:
        try:
            files = [f for f in p.rglob("*") if f.is_file()]
            out.append({"day": p.name, "label": _label(p.name), "safety": bool(_SAFETY.fullmatch(p.name)),
                        "files": len(files),
                        "size_mb": round(sum(f.stat().st_size for f in files) / 1e6, 2),
                        "at": max((f.stat().st_mtime for f in files), default=p.stat().st_mtime)})
        except FileNotFoundError:  # remplacée ou purgée pendant la lecture
            continue
    return out


# ---------------------------------------------------------------- restauration
# Parties qu'on peut restaurer depuis Réglages > Entretien. Les appareils appairés, abonnements aux notifications,
# clé VAPID, clés cloud, configuration et jeton d'alimentation ne le sont volontairement pas : remettre un ancien
# devices.json rendrait l'accès à un appareil retiré depuis (sécurité), et une vieille configuration ou de vieilles
# clés casseraient sans bruit ce qui marche aujourd'hui (confusion). Ceux-là se remettent à la main, s'il le faut.
_RESTORE_LOCK = threading.Lock()   # deux restaurations à la fois partageraient le dossier de copie à part
PARTS = {"todo": "tâches et journal des tickets", "conversations": "conversations",
         "notes": "notes (avec leur corbeille)"}
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_NOTES_DIRS = ("Prises de notes", "Corbeille des notes")


class RestoreError(ValueError):
    """Demande de restauration refusée ; `status` : code HTTP (400 demande invalide, 404 sauvegarde absente)."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _waiting(name: str) -> Any:
    """Suivi de l'API de sauvegarde : SQLite réessaie sans fin tant qu'une base est verrouillée."""
    deadline = time.monotonic() + DB_WAIT_S

    def progress(status: int, _remaining: int, _total: int) -> None:
        if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) and time.monotonic() > deadline:
            raise TimeoutError(f"{name} verrouillée depuis plus de {DB_WAIT_S} s")

    return progress


def _restore_db(src: Path, dst: Path) -> None:
    """Copie la base sauvegardée DANS la base vivante par l'API de sauvegarde de SQLite (jamais un fichier recopié
    par-dessus une base ouverte en WAL : le journal -wal resterait et serait rejoué dessus)."""
    with closing(sqlite3.connect(src)) as source, closing(sqlite3.connect(dst)) as target:
        source.backup(target, progress=_waiting(dst.name))


def _replace_notes(staged: Path) -> int:
    """Remplace les notes et leur corbeille par celles de la sauvegarde : l'actuel est mis de côté, la copie mise
    en place, puis l'ancien supprimé ; au moindre échec, tout est remis comme avant."""
    from . import notes

    pairs = [(staged / "Prises de notes", notes.root()), (staged / "Corbeille des notes", notes.trash_root())]
    done: list[tuple[Path, Path]] = []   # (dossier vivant, dossier mis de côté)
    count = 0
    with notes._mutex:
        try:
            for src, dst in pairs:
                aside = dst.with_name(f".{dst.name}.avant-restauration")
                shutil.rmtree(aside, ignore_errors=True)
                if dst.exists():
                    dst.rename(aside)
                done.append((dst, aside))
                if src.is_dir():
                    shutil.copytree(src, dst)
                    count += sum(1 for f in dst.rglob("*") if f.is_file())
                else:
                    dst.mkdir(parents=True, mode=0o700)
                os.chmod(dst, 0o700)
        except Exception:
            for dst, aside in reversed(done):
                shutil.rmtree(dst, ignore_errors=True)
                if aside.exists():
                    aside.rename(dst)
            raise
        for _dst, aside in done:
            shutil.rmtree(aside, ignore_errors=True)
        notes.replaced()   # un traitement en cours n'écrit plus par-dessus les notes restaurées
    return count


def restore(day: str, parts: list[str], memory: Any = None) -> dict[str, Any]:
    """Restaure les parties choisies de la sauvegarde `day`. L'état actuel est d'abord sauvegardé (backup_now) :
    la restauration se défait en restaurant cette copie-là. Avec `memory` (le MemoryStore du backend), la base des
    conversations est restaurée par sa propre connexion, et son index relu."""
    if not isinstance(day, str) or not (_DAY.fullmatch(day) or _SAFETY.fullmatch(day)):
        raise RestoreError("Jour de sauvegarde invalide (attendu : AAAA-MM-JJ)")
    if not isinstance(parts, (list, tuple)) or not all(isinstance(p, str) for p in parts):
        raise RestoreError("Parties à restaurer invalides (attendu : une liste de noms)")
    wanted = list(dict.fromkeys(parts))
    if not wanted:
        raise RestoreError("Choisis au moins une partie à restaurer")
    unknown = [p for p in wanted if p not in PARTS]
    if unknown:
        raise RestoreError(f"Partie inconnue : {', '.join(map(str, unknown))} (possibles : {', '.join(PARTS)})")
    root = backups_dir()
    source = root / day
    if not source.is_dir():
        raise RestoreError(f"Aucune sauvegarde du {day}", 404)
    needed = {"todo": "tasks.db", "conversations": "nova.sqlite3"}
    for part in wanted:
        if part in needed and not (source / needed[part]).is_file():
            raise RestoreError(f"La sauvegarde du {day} n'a pas de {PARTS[part]}", 404)
    if "notes" in wanted and not any((source / d).is_dir() for d in _NOTES_DIRS):
        raise RestoreError(f"La sauvegarde du {day} n'a pas de notes", 404)

    with _RESTORE_LOCK:
        # La copie de sécurité remplace la sauvegarde du jour : si c'est celle qu'on restaure, elle serait écrasée
        # avant d'être lue. Les parties voulues sont donc d'abord copiées à part.
        staged = root / ".restauration.tmp"
        shutil.rmtree(staged, ignore_errors=True)
        staged.mkdir(mode=0o700)
        try:
            for part in wanted:
                if part in needed:
                    shutil.copy2(source / needed[part], staged / needed[part])
            if "notes" in wanted:
                for d in _NOTES_DIRS:
                    if (source / d).is_dir():
                        shutil.copytree(source / d, staged / d)
            # Copie de sécurité à part (jamais à la place de la sauvegarde du jour, qui peut être celle qu'on
            # restaure, ou servir à une autre restauration ensuite).
            with _BACKUP_LOCK:
                # Deux restaurations dans la même seconde (ou dans l'heure répétée du passage à l'heure d'hiver) :
                # la seconde n'écrase pas la première copie, qui garde l'état d'origine.
                # Nom pris : une seconde plus tard, même format (reconnu par le tri, le libellé et la restauration).
                at = datetime.now()
                while (backups_dir() / (name := f"{at:%Y-%m-%d}-avant-restauration-{at:%H%M%S}")).exists():
                    at += timedelta(seconds=1)
                safety = _backup_now(name)
            restored: list[str] = []
            try:
                notes_count = _restore_parts(wanted, staged, memory, restored)
            except Exception as exc:
                done = f" (déjà restauré : {', '.join(PARTS[p] for p in restored)})" if restored else ""
                raise RuntimeError(f"{exc}{done}. L'état d'avant est dans la sauvegarde du {safety['day']}.") \
                    from exc
        finally:
            shutil.rmtree(staged, ignore_errors=True)
    log.info("restauration du %s : %s (état d'avant dans %s)", day, ", ".join(restored), safety["day"])
    return {"day": day, "restored": restored, "labels": [PARTS[p] for p in restored],
            "safety_day": safety["day"], "safety_label": _label(safety["day"]), "safety_path": safety["path"],
            "notes_files": notes_count}


def _restore_parts(wanted: list[str], staged: Path, memory: Any, restored: list[str]) -> int | None:
    """Met en place les parties copiées dans `staged`, dans l'ordre ; `restored` dit lesquelles sont faites."""
    notes_count = None
    if "todo" in wanted:
        _restore_db(staged / "tasks.db", settings.data_path / "tasks.db")
        from . import work
        work.after_restore()
        restored.append("todo")
    if "conversations" in wanted:
        db = settings.data_path / "nova.sqlite3"
        if memory is not None and Path(getattr(memory, "db_path", "")) == db:
            # Par la connexion du backend, qui relâche aussi son index. Dates de sauvegarde gardées : celles de
            # la base restaurée sont fausses aujourd'hui.
            # Réglages gardés (mode de permission, modèle, réveil…) : seule la conversation revient en arrière,
            # pas la configuration (une ancienne permission « sans limite » reviendrait au redémarrage).
            kept = memory.kv_all()
            memory.restore_from(staged / "nova.sqlite3", progress=_waiting(db.name))
            memory.kv_replace(kept)
            from . import work
            work.sessions_restored(memory)
        else:
            _restore_db(staged / "nova.sqlite3", db)
        restored.append("conversations")
    if "notes" in wanted:
        notes_count = _replace_notes(staged)
        restored.append("notes")
    return notes_count


async def nightly_once(memory: Any, state: dict[str, Any]) -> None:
    """Un tour de la boucle de nuit. `state` : {"retry_at", "failures"}, gardé d'un tour à l'autre. Après un
    échec, pas de nouvel essai avant RETRY_S, et une seule trace complète dans le journal par série d'échecs."""
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    target = now.replace(hour=BACKUP_AT[0], minute=BACKUP_AT[1], second=0, microsecond=0)
    if now < target or memory.kv_get("backup_day") == today or time.time() < state.get("retry_at", 0.0):
        return
    try:
        await asyncio.to_thread(backup_now, memory)
    except Exception as exc:  # noqa: BLE001 - une sauvegarde ratée ne doit pas tuer la boucle
        state["failures"] = state.get("failures", 0) + 1
        state["retry_at"] = time.time() + RETRY_S
        if state["failures"] == 1:
            log.exception("sauvegarde de nuit impossible, nouvel essai dans une heure")
        else:
            log.warning("sauvegarde de nuit toujours impossible (%s), nouvel essai dans une heure", exc)
        return
    state["failures"], state["retry_at"] = 0, 0.0
    memory.kv_set("backup_day", today)


async def backup_forever(memory: Any) -> None:
    """Une sauvegarde par jour à 3 h 30, rattrapée dans la journée si la machine dormait."""
    state: dict[str, Any] = {}
    while True:
        try:
            await nightly_once(memory, state)
        except Exception:  # noqa: BLE001
            log.exception("sauvegarde de nuit")
        await asyncio.sleep(300)


# ---------------------------------------------------------------- état de santé
def _log_files() -> dict[str, Path]:
    """Journaux des services, selon l'installateur (macOS complet, ou install.sh / install.ps1). Après un changement
    d'installateur, les deux dossiers existent : le journal le plus récent l'emporte."""
    out: dict[str, Path] = {}
    folders = (Path.home() / "Library" / "Logs" / "Nova", settings.data_path / "logs")
    for name in ("backend", "ui", "voice", "livekit", "ollama"):
        found = [f / f"{name}.log" for f in folders if (f / f"{name}.log").is_file()]
        try:
            if found:
                out[name] = max(found, key=lambda p: p.stat().st_mtime)
        except OSError:  # supprimé entre les deux lectures
            continue
    return out


# Niveaux de journal, traces Python, et messages d'exception (« Error: ENOENT », « ValueError: x »).
_ERROR = re.compile(r"\b(ERROR|CRITICAL|Traceback)\b|(Error|Exception):(?:\s|$)")
_BACKEND_DOWN = re.compile(rf"(ECONNREFUSED|ECONNRESET|socket hang up)[^\n]*:{settings.server.port}\b"
                           rf"|Failed to proxy http://127\.0\.0\.1:{settings.server.port}/")
_STAMP = re.compile(r"^(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2})")


def recent_errors(limit: int = 6, since_h: float = 24) -> list[dict[str, Any]]:
    """Dernières erreurs des journaux (fin des fichiers seulement), des dernières `since_h` heures."""
    found: list[tuple[str, dict[str, Any]]] = []
    horizon = time.time() - since_h * 3600
    for name, path in _log_files().items():
        try:
            mtime = path.stat().st_mtime
            if mtime < horizon:
                continue
            with path.open("rb") as fh:
                fh.seek(max(0, path.stat().st_size - 200_000))
                lines = fh.read().decode("utf-8", errors="replace").splitlines()
        except OSError:
            continue
        # Une ligne sans horodatage (suite d'une trace, message d'exception) prend celui de la dernière ligne
        # horodatée au-dessus : une vieille trace ne passe plus pour récente. Un journal sans aucun horodatage
        # (interface) n'est borné que par sa date de modification.
        last: str | None = None
        for line in lines:
            stamp = _STAMP.match(line)
            if stamp:
                last = stamp.group(1)
            if not _ERROR.search(line) or "All connection attempts failed" in line:
                continue
            # L'interface qui n'a pas joint le backend pendant qu'il redémarrait (mise à jour, relance) : sans
            # intérêt ici, puisque cette liste n'est lisible que backend en marche.
            if name == "ui" and _BACKEND_DOWN.search(line):
                continue
            if last:
                try:
                    if datetime.fromisoformat(last.replace(" ", "T")).timestamp() < horizon:
                        continue
                except ValueError:
                    pass
            order = (last or datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S")).replace("T", " ")
            found.append((order, {"service": name, "line": line.strip()[:240], "at": last}))
    found.sort(key=lambda e: e[0])  # tri stable : dans l'ordre du temps, puis du fichier
    return [e for _, e in found[-limit:]]


_quota_cache: tuple[float, dict[str, Any] | None] = (0.0, None)


async def github_quota() -> dict[str, Any] | None:
    """Quota GraphQL du compte gh (partagé avec les sessions Claude), relu au plus toutes les 5 min."""
    global _quota_cache
    if not settings.work.enabled:
        return None
    if time.time() - _quota_cache[0] < 300:
        return _quota_cache[1]
    code, out = await oskit.run(shutil.which("gh", path=oskit.tool_path()) or "gh", "api", "rate_limit", timeout=10)
    info = None
    if code == 0:
        try:
            g = json.loads(out)["resources"]["graphql"]
            info = {"remaining": g["remaining"], "limit": g["limit"],
                    "reset_in_min": max(0, int((g["reset"] - time.time()) / 60))}
        except (ValueError, KeyError):
            info = None
    _quota_cache = (time.time(), info)
    return info


def _git_version() -> str | None:
    git = ROOT / ".git"
    try:
        ref = (git / "HEAD").read_text().strip()
        if not ref.startswith("ref: "):
            return ref[:7]
        name = ref[5:]
        loose = git / name
        if loose.is_file():
            return loose.read_text().strip()[:7]
        # Références empaquetées par git gc / git pack-refs : plus de fichier par branche.
        for line in (git / "packed-refs").read_text().splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1] == name:
                return parts[0][:7]
    except OSError:
        pass
    return None


async def health(memory: Any = None) -> dict[str, Any]:
    disk = shutil.disk_usage(settings.data_path)
    sizes = {name: round((settings.data_path / name).stat().st_size / 1e6, 2)
             for name in _DATABASES if (settings.data_path / name).is_file()}
    group = await services.group_status()
    last = backups()
    return {
        "version": _git_version(),
        "services": {k: v for k, v in group.items() if k != "docker"},
        "errors": recent_errors(),
        "logs_found": bool(_log_files()),  # faux en Docker : journaux sur la sortie standard, pas « aucune erreur »
        "github": await github_quota(),
        "disk": {"free_gb": round(disk.free / 1e9, 1), "total_gb": round(disk.total / 1e9, 1)},
        "databases_mb": sizes,
        "backups": [b for b in last if not b["safety"]][:KEEP] + [b for b in last if b["safety"]],
        "backup_late": not [b for b in last if not b["safety"]]
        or datetime.now() - datetime.fromtimestamp(next(b for b in last if not b["safety"])["at"]) > timedelta(days=2),
        "backup_error": memory.kv_get(ERROR_KEY) if memory is not None else None,
        "backup_mirror": {"path": memory.kv_get(MIRROR_KEY) or "", **(memory.kv_get(MIRROR_STATE_KEY) or {})}
        if memory is not None else None,
    }
