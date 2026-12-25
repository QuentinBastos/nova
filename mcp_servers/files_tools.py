"""Serveur MCP « nova-files » : gestion complète des fichiers du Mac, fiches de paie (PDF/OCR), tri et apps."""

from __future__ import annotations

import asyncio
import logging
import os
import plistlib
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, Field

from backend.config import expand
from mcp_servers.registry import PROJECT_MOVE, build_fastmcp, tool

log = logging.getLogger("nova.files")

GROUP = "files"


class MoveOp(BaseModel):
    src: str = Field(description="Chemin source (absolu ou ~)")
    dst: str = Field(description="Chemin destination (absolu ou ~, fichier ou dossier)")


@tool(group=GROUP, risk="read")
def files_list(
    path: Annotated[str, Field(description="Dossier à lister (ex: ~, ~/Downloads, ~/Documents, ~/Desktop)")] = "~",
    show_hidden: Annotated[bool, Field(description="Inclure les fichiers cachés")] = False,
    limit: Annotated[int, Field(ge=1, le=500)] = 150,
) -> dict[str, Any]:
    """Liste les fichiers et sous-dossiers n'importe où sur le Mac avec taille et date."""
    target = expand(path)
    if not target.exists():
        return {"error": f"Chemin introuvable : {target}"}
    if not target.is_dir():
        return {"error": f"Pas un dossier : {target}"}
    entries: list[dict[str, Any]] = []
    try:
        items = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    except PermissionError:
        return {"error": f"Permission refusée sur {target}. Accorde 'Accès complet au disque' à Nova dans Réglages Système."}

    for p in items:
        if not show_hidden and p.name.startswith("."):
            continue
        try:
            st = p.stat()
            entries.append({
                "name": p.name,
                "path": str(p),
                "is_dir": p.is_dir(),
                "size": None if p.is_dir() else st.st_size,
                "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
            })
        except OSError:
            continue
        if len(entries) >= limit:
            break
    return {"dir": str(target), "count": len(entries), "entries": entries}


@tool(group=GROUP, risk="read")
async def files_search(
    query: Annotated[str, Field(description="Nom, mot-clé ou motif (ex: fiche de paie, facture, .pdf)")] ,
    directory: Annotated[str, Field(description="Dossier racine de recherche")] = "~",
    search_content: Annotated[bool, Field(description="Chercher aussi dans le texte indexé par Spotlight")] = True,
    limit: Annotated[int, Field(ge=1, le=100)] = 40,
) -> dict[str, Any]:
    """Recherche rapide sur le Mac via Spotlight (mdfind) avec repli par nom de fichier."""
    root = expand(directory)
    if not root.is_dir():
        return {"error": f"Dossier introuvable : {root}"}

    results: list[dict[str, Any]] = []
    seen: set[str] = set()

    if shutil.which("mdfind"):
        safe_q = query.replace('"', '\\"')
        expr = f'kMDItemFSName == "*{safe_q}*"cd'
        if search_content:
            expr = f'({expr} || kMDItemTextContent == "*{safe_q}*"cd)'
        proc = await asyncio.create_subprocess_exec(
            "mdfind", "-onlyin", str(root), expr,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), 15)
            for line in out.decode("utf-8", errors="replace").splitlines():
                p = Path(line.strip())
                if p.exists() and str(p) not in seen:
                    seen.add(str(p))
                    st = p.stat()
                    results.append({
                        "path": str(p),
                        "name": p.name,
                        "is_dir": p.is_dir(),
                        "size": None if p.is_dir() else st.st_size,
                        "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                    })
                    if len(results) >= limit:
                        break
        except TimeoutError:
            proc.kill()

    # Repli glob si Spotlight ne renvoie rien (ex. dossiers non indexés)
    if not results:
        needle = query.lower()
        def walk() -> list[dict[str, Any]]:
            found: list[dict[str, Any]] = []
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in {"node_modules", ".venv", "Library"}]
                for name in filenames + dirnames:
                    if needle in name.lower():
                        p = Path(dirpath) / name
                        try:
                            st = p.stat()
                            found.append({
                                "path": str(p),
                                "name": p.name,
                                "is_dir": p.is_dir(),
                                "size": None if p.is_dir() else st.st_size,
                                "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                            })
                        except OSError:
                            pass
                        if len(found) >= limit:
                            return found
            return found

        results = await asyncio.to_thread(walk)

    return {"query": query, "directory": str(root), "count": len(results), "results": results}


async def _tesseract(image: Path) -> str:
    """Texte d'une image par Tesseract, en français et anglais ; sans le pack français (installation minimale,
    Windows), repli sur l'anglais au lieu d'un échec muet."""
    for langs in ("fra+eng", "eng"):
        res = await asyncio.to_thread(
            subprocess.run, ["tesseract", str(image), "stdout", "-l", langs],
            capture_output=True, text=True, timeout=30,
        )
        if res.returncode == 0:
            return res.stdout
        log.warning("Tesseract (%s) : %s", langs, (res.stderr or "").strip()[-200:])
    return ""


def _install_hint(*tools: str) -> str:
    """Commande d'installation des lecteurs de documents (poppler pour les PDF, tesseract pour l'OCR)."""
    from backend import oskit

    want = set(tools)
    if oskit.IS_MAC:
        pkgs = (["poppler"] if want & {"pdftotext", "pdftoppm"} else []) + (
            ["tesseract", "tesseract-lang"] if "tesseract" in want else [])
        return f"brew install {' '.join(pkgs)}"
    if oskit.IS_WIN:
        pkgs = (["oschwartz10612.Poppler"] if want & {"pdftotext", "pdftoppm"} else []) + (
            ["UB-Mannheim.TesseractOCR"] if "tesseract" in want else [])
        return " ; ".join(f"winget install -e --id {p}" for p in pkgs)
    pkgs = (["poppler-utils"] if want & {"pdftotext", "pdftoppm"} else []) + (
        ["tesseract-ocr", "tesseract-ocr-fra"] if "tesseract" in want else [])
    return f"sudo apt install {' '.join(pkgs)} (ou l'équivalent de la distribution)"


# Formats bureautiques (archives zip ou binaires) : lus tels quels, ils ne rendraient que des octets.
_OFFICE = {".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt", ".odt", ".ods", ".odp", ".pages", ".numbers",
           ".key", ".zip", ".rtfd"}


@tool(group=GROUP, risk="read")
async def files_read_document(
    path: Annotated[str, Field(description="Chemin du fichier (PDF, texte, code, image scannée…)")],
    max_chars: Annotated[int, Field(ge=500, le=60000)] = 25000,
    ocr: Annotated[bool, Field(description="Tenter l'OCR (tesseract) si image ou PDF scanné")] = True,
) -> dict[str, Any]:
    """Lit un document sur le Mac : texte brut, PDF (pdftotext), ou image/scan (tesseract OCR)."""
    p = expand(path)
    if not p.is_file():
        return {"error": f"Fichier introuvable : {p}"}

    ext = p.suffix.lower()
    text = ""
    method = "text"

    if ext == ".pdf":
        method = "pdftotext"
        if not shutil.which("pdftotext"):
            return {"error": "Lecture des PDF impossible : l'outil pdftotext (poppler) n'est pas installé sur la "
                             f"machine maison. Pour l'installer : {_install_hint('pdftotext', 'tesseract')}. "
                             "Ne pas en conclure que le document est vide."}
        proc = await asyncio.create_subprocess_exec(
            "pdftotext", "-layout", str(p), "-",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), 30)
        text = out.decode("utf-8", errors="replace").strip()
        if not text and ocr and shutil.which("pdftoppm") and shutil.which("tesseract"):
            method = "pdf_ocr"
            tmp = p.parent / f".nova_ocr_{p.stem}"
            tmp.mkdir(exist_ok=True)
            try:
                p_ppm = await asyncio.create_subprocess_exec(
                    "pdftoppm", "-png", "-r", "200", str(p), str(tmp / "page"),
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                )
                await asyncio.wait_for(p_ppm.communicate(), 45)
                pages = sorted(tmp.glob("page-*.png"))[:8]
                parts = []
                for img in pages:
                    parts.append(await _tesseract(img))
                text = "\n\n".join(parts).strip()
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        if not text:
            missing = [t for t in ("pdftoppm", "tesseract") if not shutil.which(t)]
            why = ("OCR non demandé" if not ocr else
                   f"OCR impossible, outil absent : {', '.join(missing)} ({_install_hint(*missing)})" if missing
                   else "aucun texte reconnu, même par l'OCR")
            return {"path": str(p), "method": method, "chars": 0, "truncated": False, "content": "",
                    "error": f"Aucun texte extrait de ce PDF ({why}). Ne pas en conclure que le document est vide."}
    elif ext in {".png", ".jpg", ".jpeg", ".webp", ".tiff", ".tif", ".bmp", ".heic"}:
        method = "ocr"
        if ocr and shutil.which("tesseract"):
            text = (await _tesseract(p)).strip()
        elif not ocr:
            return {"error": "Image : le texte ne se lit que par l'OCR (ocr=true)"}
        else:
            return {"error": f"tesseract absent pour l'OCR sur image. Pour l'installer : {_install_hint('tesseract')}"}
    elif ext in _OFFICE:
        return {"error": f"Format {ext} non lu directement : exporte le document en PDF ou en texte."}
    else:
        try:
            with p.open("rb") as f:
                head = f.read(8192)
            if head.startswith((b"\xff\xfe", b"\xfe\xff")):
                # Texte UTF-16 avec BOM (Windows PowerShell 5.1 « > » et Out-File, Bloc-notes « Unicode »)
                text = p.read_text(encoding="utf-16", errors="replace")
            elif b"\x00" in head:
                return {"error": f"Fichier binaire, illisible comme texte : {p.name}"}
            else:
                text = p.read_text(encoding="utf-8", errors="replace")
        except PermissionError:
            return {"error": f"Permission refusée sur {p}"}

    return {
        "path": str(p),
        "method": method,
        "chars": len(text),
        "truncated": len(text) > max_chars,
        "content": text[:max_chars],
    }


@tool(group=GROUP, risk="write_local")
def files_mkdir(path: Annotated[str, Field(description="Dossier à créer")]) -> dict[str, Any]:
    """Crée un dossier (avec ses parents) n'importe où dans l'espace utilisateur."""
    p = expand(path)
    p.mkdir(parents=True, exist_ok=True)
    return {"ok": True, "path": str(p)}


def _move_target(src: Path, dst: Path) -> Path:
    """Chemin réellement écrit : dans le dossier destination s'il existe, sinon la destination elle-même."""
    return Path(os.path.normpath(dst / src.name if dst.is_dir() else dst))


def _project_of(src: Path) -> Path | None:
    """Projet (dépôt git) que ce déplacement toucherait : celui qui contient `src`, ou un projet rangé dans ce dossier
    (deux niveaux, comme ~/Developer). Un dossier personnel lui-même suivi par git n'en est pas un : sinon, ranger les
    téléchargements demanderait un accord à chaque fois."""
    try:
        if not src.exists():
            return None
        path = src.parent.resolve() / src.name   # un lien se déplace lui-même, pas ce qu'il vise
        home = Path.home().resolve()
        for folder in (path, *path.parents):
            if folder == home or folder in home.parents:
                break
            if (folder / ".git").exists():
                return folder
        if path.is_dir() and not path.is_symlink():
            return next((g.parent for pattern in ("*/.git", "*/*/.git") for g in path.glob(pattern)), None)
    except (OSError, RuntimeError):
        pass
    return None


def _confirm_moves(args: dict[str, Any], _ctx: dict[str, Any]) -> str | None:
    """Un rangement est libre, sauf s'il écrase un fichier ou touche à un projet : un fichier de code sorti de son
    dossier casse ce qui s'en sert."""
    if args.get("dry_run"):
        return None
    seen: set[Path] = set()
    projects: dict[Path, list[str]] = {}
    overwritten: list[str] = []
    clash: str | None = None
    for op in args.get("operations") or []:
        if isinstance(op, BaseModel):
            op = op.model_dump()
        if not isinstance(op, dict):
            continue
        src = expand(str(op.get("src", "")))
        target = _move_target(src, expand(str(op.get("dst", ""))))
        if (project := _project_of(src)) is not None:
            projects.setdefault(project, []).append(str(src))
        if target.is_file():
            if str(target) not in overwritten:
                overwritten.append(str(target))
        elif target in seen and clash is None:
            clash = target.name
        seen.add(target)
    project_move = ""
    if projects:
        moved = [p for paths in projects.values() for p in paths]
        shown = ", ".join(moved[:10]) + (f" et {len(moved) - 10} autre(s)" if len(moved) > 10 else "")
        names = ", ".join(f"« {p.name} »" for p in projects)
        project_move = f"{PROJECT_MOVE}{'u projet' if len(projects) == 1 else 'es projets'} {names} ({shown})"
    if overwritten:
        # Toutes les cibles écrasées sont nommées : la validation porte sur chacune.
        shown = ", ".join(overwritten[:10]) + (f" et {len(overwritten) - 10} autre(s)" if len(overwritten) > 10 else "")
        what = "un fichier existant" if len(overwritten) == 1 else f"{len(overwritten)} fichiers existants"
        return f"Écraser {what} lors du déplacement ({shown})" + (f". {project_move}" if project_move else "")
    same = f"Plusieurs éléments du lot vont au même endroit ({clash})" if clash else ""
    return ". ".join(filter(None, (project_move, same))) or None


@tool(group=GROUP, risk="write_local", confirm=_confirm_moves)
def files_move_batch(
    operations: Annotated[list[MoveOp], Field(description="Liste de déplacements/renommages {src, dst}")],
    dry_run: Annotated[bool, Field(description="Prévisualiser sans déplacer")] = False,
) -> dict[str, Any]:
    """Déplace ou renomme un ou plusieurs fichiers/dossiers (ex. trier ~/Downloads)."""
    # L'agent passe par parse_args, dont le model_dump rend des dict : on les relit comme des MoveOp.
    operations = [op if isinstance(op, MoveOp) else MoveOp.model_validate(op) for op in operations]
    done: list[dict[str, str]] = []
    errors: list[dict[str, str]] = []
    # Fichiers déjà présents aux cibles avant le lot : leur écrasement a été annoncé à la confirmation. Un
    # fichier qu'un déplacement précédent du même lot vient de poser, lui, n'est jamais écrasé.
    existing = {t for op in operations if (t := _move_target(expand(op.src), expand(op.dst))).is_file()}
    used: set[Path] = set()
    for op in operations:
        src = expand(op.src)
        dst = expand(op.dst)
        if not src.exists():
            errors.append({"src": str(src), "error": "Source introuvable"})
            continue
        target = _move_target(src, dst)
        if target in used or (target.is_file() and target not in existing):
            errors.append({"src": str(src), "error": f"Cible déjà prise par un autre déplacement du lot : {target}"})
            continue
        used.add(target)
        if dry_run:
            done.append({"src": str(src), "dst": str(target), "status": "preview"})
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(target))
            done.append({"src": str(src), "dst": str(target), "status": "moved"})
        except Exception as exc:  # noqa: BLE001
            errors.append({"src": str(src), "error": str(exc)})
    return {"ok": not errors, "dry_run": dry_run, "moved": done, "errors": errors}


@tool(group=GROUP, risk="external_critical", confirm=lambda args, _ctx: f"Mettre {len(args.get('paths') or [])} élément(s) à la Corbeille")
async def files_trash(
    paths: Annotated[list[str], Field(description="Chemins des fichiers/dossiers à envoyer à la Corbeille")],
) -> dict[str, Any]:
    """Envoie des fichiers/dossiers à la Corbeille (récupérable) : Finder sur macOS, gio sous Linux,
    Corbeille de Windows."""
    from backend import oskit

    trashed: list[str] = []
    errors: list[dict[str, str]] = []
    for raw in paths:
        p = expand(raw)
        if not p.exists():
            errors.append({"path": str(p), "error": "Introuvable"})
            continue
        # Le chemin passe en argument (ou par l'environnement), jamais dans le texte du script : un nom de
        # fichier qui contient « \" & … » ne peut pas sortir de la chaîne et faire évaluer du code.
        if oskit.IS_MAC:
            script = 'on run argv\ntell application "Finder" to delete POSIX file (item 1 of argv)\nend run'
            code, err = await oskit.run("osascript", "-e", script, str(p), timeout=30)
        elif oskit.IS_WIN:
            ps = ("Add-Type -AssemblyName Microsoft.VisualBasic; $p = $env:NOVA_PATH; "
                  "if (Test-Path -LiteralPath $p -PathType Container) { [Microsoft.VisualBasic.FileIO.FileSystem]::"
                  "DeleteDirectory($p, 'OnlyErrorDialogs', 'SendToRecycleBin') } else { [Microsoft.VisualBasic.FileIO."
                  "FileSystem]::DeleteFile($p, 'OnlyErrorDialogs', 'SendToRecycleBin') }")
            code, err = await oskit.run("powershell", "-NoProfile", "-NonInteractive", "-Command", ps,
                                        timeout=30, env={"NOVA_PATH": str(p)})
        elif shutil.which("gio"):
            code, err = await oskit.run("gio", "trash", "--", str(p), timeout=30)
        else:
            code, err = 127, "Corbeille indisponible : installe gio (paquet glib2 / libglib2.0-bin)"
        if code == 0:
            trashed.append(str(p))
        else:
            errors.append({"path": str(p), "error": err.strip()})
    return {"ok": not errors, "trashed": trashed, "errors": errors}


@tool(group=GROUP, risk="read")
def list_installed_apps() -> dict[str, Any]:
    """Liste les applications installées (macOS : /Applications ; Linux : fichiers .desktop ;
    Windows : raccourcis du menu Démarrer)."""
    from backend import oskit

    if not oskit.IS_MAC:
        return _list_apps_other(oskit.IS_WIN)
    roots = [
        Path("/Applications"),
        Path("/System/Applications"),
        Path("/Applications/Utilities"),
        Path.home() / "Applications",
    ]
    apps: list[dict[str, Any]] = []
    seen: set[str] = set()
    for root in roots:
        if not root.is_dir():
            continue
        for item in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            if item.suffix != ".app" or str(item) in seen:
                continue
            seen.add(str(item))
            version = ""
            plist = item / "Contents" / "Info.plist"
            if plist.is_file():
                try:
                    info = plistlib.loads(plist.read_bytes())
                    version = str(info.get("CFBundleShortVersionString") or info.get("CFBundleVersion") or "")
                except Exception:  # noqa: BLE001
                    pass
            apps.append({
                "name": item.stem,
                "version": version,
                "path": str(item),
                "location": str(root),
            })
    return {"count": len(apps), "apps": apps}


def _list_apps_other(windows: bool) -> dict[str, Any]:
    if windows:
        roots = [Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Microsoft/Windows/Start Menu/Programs",
                 Path(os.environ.get("APPDATA", str(Path.home()))) / "Microsoft/Windows/Start Menu/Programs"]
        pattern, suffix = "**/*.lnk", ".lnk"
    else:
        data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
        roots = [Path("/usr/share/applications"), Path("/usr/local/share/applications"),
                 data_home / "applications", Path("/var/lib/flatpak/exports/share/applications")]
        pattern, suffix = "*.desktop", ".desktop"
    apps: list[dict[str, Any]] = []
    seen: set[str] = set()
    for root in roots:
        if not root.is_dir():
            continue
        for item in sorted(root.glob(pattern), key=lambda p: p.name.lower()):
            name = item.name.removesuffix(suffix)
            if not windows:
                try:
                    text = item.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                if "NoDisplay=true" in text:
                    continue
                m = re.search(r"^Name=(.+)$", text, re.M)
                name = m.group(1).strip() if m else name
            if name.lower() in seen:
                continue
            seen.add(name.lower())
            apps.append({"name": name, "version": "", "path": str(item), "location": str(root)})
    return {"count": len(apps), "apps": apps}


if __name__ == "__main__":
    build_fastmcp("nova-files", {GROUP}).run()
