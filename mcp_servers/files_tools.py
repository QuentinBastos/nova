"""Serveur MCP « jarvis-files » : gestion complète des fichiers du Mac, fiches de paie (PDF/OCR), tri et apps."""

from __future__ import annotations

import asyncio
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
from mcp_servers.registry import build_fastmcp, tool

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
        return {"error": f"Permission refusée sur {target}. Accorde 'Accès complet au disque' à Jarvis dans Réglages Système."}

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
        if shutil.which("pdftotext"):
            proc = await asyncio.create_subprocess_exec(
                "pdftotext", "-layout", str(p), "-",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            out, _ = await asyncio.wait_for(proc.communicate(), 30)
            text = out.decode("utf-8", errors="replace").strip()
        if not text and ocr and shutil.which("pdftoppm") and shutil.which("tesseract"):
            method = "pdf_ocr"
            tmp = p.parent / f".jarvis_ocr_{p.stem}"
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
                    res = await asyncio.to_thread(
                        subprocess.run, ["tesseract", str(img), "stdout", "-l", "fra+eng"],
                        capture_output=True, text=True, timeout=30,
                    )
                    parts.append(res.stdout)
                text = "\n\n".join(parts).strip()
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
    elif ext in {".png", ".jpg", ".jpeg", ".webp", ".tiff", ".tif", ".bmp", ".heic"}:
        method = "ocr"
        if ocr and shutil.which("tesseract"):
            res = await asyncio.to_thread(
                subprocess.run, ["tesseract", str(p), "stdout", "-l", "fra+eng"],
                capture_output=True, text=True, timeout=30,
            )
            text = res.stdout.strip()
        else:
            return {"error": "tesseract absent pour l'OCR sur image"}
    else:
        try:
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


def _confirm_overwrite_moves(args: dict[str, Any], _ctx: dict[str, Any]) -> str | None:
    ops = args.get("operations") or []
    for op in ops:
        dst = expand(str(op.get("dst", "")))
        if dst.exists() and dst.is_file():
            return f"Écraser un fichier existant lors du déplacement ({dst.name})"
    return None


@tool(group=GROUP, risk="write_local", confirm=_confirm_overwrite_moves)
def files_move_batch(
    operations: Annotated[list[MoveOp], Field(description="Liste de déplacements/renommages {src, dst}")],
    dry_run: Annotated[bool, Field(description="Prévisualiser sans déplacer")] = False,
) -> dict[str, Any]:
    """Déplace ou renomme un ou plusieurs fichiers/dossiers (ex. trier ~/Downloads)."""
    done: list[dict[str, str]] = []
    errors: list[dict[str, str]] = []
    for op in operations:
        src = expand(op.src)
        dst = expand(op.dst)
        if not src.exists():
            errors.append({"src": str(src), "error": "Source introuvable"})
            continue
        target = dst / src.name if dst.is_dir() else dst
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
    build_fastmcp("jarvis-files", {GROUP}).run()
