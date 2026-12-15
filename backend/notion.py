"""Envoi d'une note vers Notion : la note reste sur la machine maison (l'original), Notion en reçoit une copie.

Réglage (Studio, Notes > Notion) : un jeton d'intégration interne (https://www.notion.so/my-integrations) et la
page sous laquelle ranger les notes, partagée avec l'intégration. Gardés dans ~/.nova/notion.json (lisible par toi
seul), jamais dans cloud.env (donné à Claude Code). Les photos partent par l'API d'envoi de fichiers de Notion.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

import httpx

from .config import settings

API = "https://api.notion.com/v1"
VERSION = "2022-06-28"
_TEXT_MAX = 1900          # Notion refuse plus de 2000 caractères par morceau de texte
_BATCH = 90               # et plus de 100 blocs par requête


def _file() -> Path:
    return settings.data_path / "notion.json"


def config() -> dict[str, str]:
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    parent = str(data.get("parent") or settings.notes.notion_parent or "")
    return {"token": str(data.get("token") or ""), "parent": parent}


def status() -> dict[str, Any]:
    c = config()
    return {"configured": bool(c["token"] and parse_page_id(c["parent"])), "has_token": bool(c["token"]),
            "parent": c["parent"]}


def parse_page_id(value: str) -> str:
    """Identifiant de page (32 caractères hexadécimaux) tiré d'un lien Notion ou d'un identifiant avec tirets."""
    raw = (value or "").strip().split("?")[0].split("#")[0]
    m = re.search(r"([0-9a-f]{32})$", raw.replace("-", ""), re.I)
    return m.group(1).lower() if m else ""


def save(token: str | None, parent: str | None) -> dict[str, Any]:
    current = config()
    if token is not None:
        token = token.strip()
        if token and not re.fullmatch(r"(secret_|ntn_)[A-Za-z0-9]{20,120}", token):
            raise ValueError("Jeton Notion invalide (il commence par « ntn_ » ou « secret_ »)")
        current["token"] = token
    if parent is not None:
        if parent.strip() and not parse_page_id(parent):
            raise ValueError("Lien de page Notion non reconnu")
        current["parent"] = parent.strip()
    path = _file()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(current), encoding="utf-8")
    if os.name != "nt":
        os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    return status()


# ---------------------------------------------------------------- Markdown -> blocs Notion
_INLINE = re.compile(r"(\*\*[^*]+\*\*|`[^`]+`|\*[^*\s][^*]*\*|_[^_\s][^_]*_|\[[^\]]+\]\([^)]+\))")


def rich_text(text: str) -> list[dict[str, Any]]:
    """Gras, italique, code et liens du Markdown en morceaux de texte Notion (2000 caractères au plus chacun)."""
    out: list[dict[str, Any]] = []
    for part in _INLINE.split(text):
        if not part:
            continue
        ann: dict[str, bool] = {}
        link = None
        content = part
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            content, ann = part[2:-2], {"bold": True}
        elif part.startswith("`") and part.endswith("`") and len(part) > 2:
            content, ann = part[1:-1], {"code": True}
        elif (part.startswith("*") and part.endswith("*")) or (part.startswith("_") and part.endswith("_")):
            content, ann = part[1:-1], {"italic": True}
        elif (m := re.fullmatch(r"\[([^\]]+)\]\(([^)]+)\)", part)):
            content, link = m.group(1), m.group(2)
        for i in range(0, len(content), _TEXT_MAX):
            piece: dict[str, Any] = {"type": "text", "text": {"content": content[i:i + _TEXT_MAX]}}
            if link and link.startswith(("http://", "https://")):
                piece["text"]["link"] = {"url": link}
            if ann:
                piece["annotations"] = ann
            out.append(piece)
    return out or [{"type": "text", "text": {"content": ""}}]


def _block(kind: str, text: str, **extra: Any) -> dict[str, Any]:
    return {"object": "block", "type": kind, kind: {"rich_text": rich_text(text), **extra}}


def markdown_blocks(md: str) -> list[dict[str, Any]]:
    """Blocs Notion d'une note. Les images (« ![…](images/001.jpg) ») deviennent des blocs à part, marqués
    `_local` : export() les envoie puis les remplace."""
    blocks: list[dict[str, Any]] = []
    lines = md.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        stripped = line.strip()
        if stripped.startswith("```"):
            lang = stripped[3:].strip().lower() or "plain text"
            code: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            blocks.append({"object": "block", "type": "code",
                           "code": {"rich_text": [{"type": "text", "text": {"content": c}}
                                                  for c in _chunks("\n".join(code))],
                                    "language": lang if lang in _LANGS else "plain text"}})
        elif (m := re.fullmatch(r"!\[([^\]]*)\]\(([^)]+)\)", stripped)):
            blocks.append({"_local": m.group(2), "caption": m.group(1)})
        elif (m := re.match(r"^(#{1,3})\s+(.*)", stripped)):
            blocks.append(_block(f"heading_{len(m.group(1))}", m.group(2)))
        elif (m := re.match(r"^[-*+]\s+(.*)", stripped)):
            blocks.append(_block("bulleted_list_item", m.group(1)))
        elif (m := re.match(r"^\d+[.)]\s+(.*)", stripped)):
            blocks.append(_block("numbered_list_item", m.group(1)))
        elif stripped.startswith(">"):
            blocks.append(_block("quote", stripped.lstrip("> ").strip()))
        elif re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", stripped):
            blocks.append({"object": "block", "type": "divider", "divider": {}})
        elif stripped.startswith("|") and stripped.endswith("|"):
            # Tableau : gardé en texte à espacement fixe (les tableaux Notion demandent une autre structure).
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(lines[i].strip())
                i += 1
            blocks.append({"object": "block", "type": "code",
                           "code": {"rich_text": [{"type": "text", "text": {"content": c}}
                                                  for c in _chunks("\n".join(rows))], "language": "plain text"}})
            continue
        elif stripped:
            blocks.append(_block("paragraph", stripped))
        i += 1
    return blocks


def _chunks(text: str) -> list[str]:
    return [text[i:i + _TEXT_MAX] for i in range(0, max(len(text), 1), _TEXT_MAX)]


_LANGS = {"python", "javascript", "typescript", "bash", "shell", "json", "html", "css", "sql", "java", "c", "c++",
          "markdown", "yaml", "rust", "go", "plain text"}


# ---------------------------------------------------------------- envoi
def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Notion-Version": VERSION}


def _error(r: httpx.Response) -> str:
    try:
        msg = r.json().get("message") or r.text
    except ValueError:
        msg = r.text
    if r.status_code == 401:
        return "Jeton Notion refusé : vérifie-le dans Notes > Notion"
    if r.status_code == 404:
        return "Page Notion introuvable : partage-la avec ton intégration (… > Connexions)"
    return f"Notion ({r.status_code}) : {msg[:200]}"


async def _upload(client: httpx.AsyncClient, token: str, path: Path) -> str:
    kind = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp", "gif": "image/gif"}[path.suffix[1:]]
    r = await client.post(f"{API}/file_uploads", headers=_headers(token),
                          json={"filename": path.name, "content_type": kind})
    if r.status_code >= 300:
        raise RuntimeError(_error(r))
    up = r.json()["id"]
    r = await client.post(f"{API}/file_uploads/{up}/send", headers=_headers(token),
                          files={"file": (path.name, path.read_bytes(), kind)})
    if r.status_code >= 300:
        raise RuntimeError(_error(r))
    return up


async def export(title: str, markdown: str, folder: Path) -> str:
    """Crée la page sous la page choisie, avec les notes et leurs photos. Rend l'adresse de la page créée."""
    c = config()
    parent = parse_page_id(c["parent"])
    if not c["token"] or not parent:
        raise RuntimeError("Notion n'est pas relié : donne le jeton et la page dans Notes > Notion")
    blocks = markdown_blocks(markdown)
    # Le titre de la note devient celui de la page : le premier « # » n'est pas répété dedans.
    if blocks and blocks[0].get("type") == "heading_1":
        blocks = blocks[1:]
    async with httpx.AsyncClient(timeout=60) as client:
        ready: list[dict[str, Any]] = []
        for b in blocks:
            if "_local" not in b:
                ready.append(b)
                continue
            rel = b["_local"]
            path = (folder / rel).resolve()
            if not rel.startswith("images/") or folder.resolve() not in path.parents or not path.is_file():
                continue
            up = await _upload(client, c["token"], path)
            image: dict[str, Any] = {"type": "file_upload", "file_upload": {"id": up}}
            if b.get("caption"):
                image["caption"] = rich_text(b["caption"])
            ready.append({"object": "block", "type": "image", "image": image})
        r = await client.post(f"{API}/pages", headers=_headers(c["token"]), json={
            "parent": {"page_id": parent},
            "properties": {"title": {"title": [{"type": "text", "text": {"content": title[:_TEXT_MAX]}}]}},
            "children": ready[:_BATCH],
        })
        if r.status_code >= 300:
            raise RuntimeError(_error(r))
        page = r.json()
        for i in range(_BATCH, len(ready), _BATCH):
            r = await client.patch(f"{API}/blocks/{page['id']}/children", headers=_headers(c["token"]),
                                   json={"children": ready[i:i + _BATCH]})
            if r.status_code >= 300:
                raise RuntimeError(_error(r))
        return str(page.get("url") or "")
