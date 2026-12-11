"""Guide « IA locale » : ce que la machine maison peut faire tourner, et comment installer Ollama.

Détecte la RAM, la carte graphique et sa mémoire (VRAM ; sur un Mac Apple Silicon, la mémoire est
partagée), l'état d'Ollama, puis conseille un modèle. Sans assez de mémoire : l'IA cloud (Claude Code).

    python -m backend.hardware            résumé lisible
    python -m backend.hardware --json     tout, en JSON
    python -m backend.hardware --model    seulement le modèle conseillé (ou « none »)
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any

import httpx

from . import oskit
from .config import settings

# Modèles proposés, du plus gros au plus petit : (nom Ollama, Go de mémoire à prévoir, note).
# Les tailles comptent le modèle quantifié plus son contexte : ce qu'il faut de libre, pas le poids du fichier.
MODELS: list[tuple[str, float, str]] = [
    ("gemma4:26b", 18.0, "le plus capable, MoE rapide : PC avec 20 Go de VRAM ou Mac de 32 Go et plus"),
    ("gemma4:12b", 9.0, "très bon équilibre, outils et français solides : Mac de 16 Go, carte de 12 Go"),
    ("gemma3:4b", 3.5, "petit et rapide, pour 8 Go : réponses simples, moins fiable sur les outils"),
]
EMBED_MODEL = ("bge-m3", 1.2)   # recherche dans la mémoire, en plus du modèle de conversation

_cache: tuple[float, dict[str, Any]] | None = None
_DEDICATED = re.compile(r"NVIDIA|GeForce|Quadro|Tesla|Radeon|AMD/ATI|\bArc\b", re.I)
# Puces intégrées : « Radeon Graphics », Vega, les Radeon numérotées des Ryzen (680M, 780M, 890M, 8060S) et les Arc
# des Core Ultra (140V, 140T). Les cartes dédiées portent RX, Pro ou HD avant le numéro (Radeon RX 7600M).
_INTEGRATED = re.compile(r"(Radeon|Arc)(\(TM\))? Graphics\b|Radeon Vega|\bVega \d|Radeon(\(TM\))?\s+\d{3,4}[MS]\b"
                         r"|\bArc(\(TM\))?\s+1\d0[VT]\b", re.I)


async def _gpus() -> list[dict[str, Any]]:
    gpus: list[dict[str, Any]] = []
    if oskit.IS_MAC:
        code, out = await oskit.run("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string", timeout=5)
        name = out.strip() if code == 0 else ""
        if name.startswith("Apple"):
            # Apple Silicon : la « VRAM » est la mémoire unifiée, comptée avec la RAM.
            gpus.append({"name": f"{name} (mémoire unifiée)", "vram_gb": None, "unified": True})
        return gpus
    if shutil.which("nvidia-smi"):
        code, out = await oskit.run("nvidia-smi", "--query-gpu=name,memory.total",
                                    "--format=csv,noheader,nounits", timeout=10)
        if code == 0:
            for line in out.strip().splitlines():
                name, _, mib = line.rpartition(",")
                try:
                    gpus.append({"name": name.strip(), "vram_gb": round(int(mib.strip()) / 1024, 1), "unified": False})
                except ValueError:
                    continue
    if shutil.which("rocm-smi"):
        code, out = await oskit.run("rocm-smi", "--showmeminfo", "vram", "--showproductname", "--json", timeout=10)
        if code == 0:
            try:
                for card in json.loads(out).values():
                    total = card.get("VRAM Total Memory (B)") or card.get("vram Total Memory (B)")
                    name = card.get("Card series") or card.get("Card SKU") or "Carte AMD"
                    gpus.append({"name": str(name), "unified": False,
                                 "vram_gb": round(int(total) / 1073741824, 1) if total else None})
            except (ValueError, AttributeError, TypeError):
                pass
    if not gpus and oskit.IS_LINUX:
        # Pilote amdgpu sans rocm-smi (Ollama embarque son propre ROCm) : la VRAM est dans sysfs, en octets.
        for f in sorted(Path("/sys/class/drm").glob("card[0-9]*/device/mem_info_vram_total")):
            try:
                gb = round(int(f.read_text().strip()) / 1073741824, 1)
            except (OSError, ValueError):
                continue
            if gb >= 1:
                gpus.append({"name": "Carte AMD", "vram_gb": gb, "unified": False})
    if not gpus and oskit.IS_LINUX and shutil.which("lspci"):
        code, out = await oskit.run("lspci", timeout=5)
        for line in out.splitlines():
            if re.search(r"VGA|3D controller", line):
                gpus.append({"name": line.split(":", 2)[-1].strip(), "vram_gb": None, "unified": False})
    if not gpus and oskit.IS_WIN:
        code, out = await oskit.run("powershell", "-NoProfile", "-NonInteractive", "-Command",
                                    "(Get-CimInstance Win32_VideoController).Name", timeout=15)
        for line in out.strip().splitlines():
            if line.strip():
                # AdapterRAM plafonne à 4 Go : la VRAM n'est fiable que par nvidia-smi.
                gpus.append({"name": line.strip(), "vram_gb": None, "unified": False})
    return gpus


async def _ollama() -> dict[str, Any]:
    installed = bool(shutil.which("ollama", path=oskit.tool_path())) or (
        oskit.IS_MAC and Path("/Applications/Ollama.app").exists())
    try:
        async with httpx.AsyncClient(timeout=2) as client:
            r = await client.get(f"{settings.mac.base_url}/api/tags")
        models = [m.get("name", "") for m in r.json().get("models", [])] if r.status_code == 200 else []
        running = r.status_code == 200
    except (httpx.HTTPError, ValueError):
        models, running = [], False
    return {"installed": installed or running, "running": running, "models": models,
            "url": settings.mac.base_url}


def recommend(ram_gb: float | None, gpus: list[dict[str, Any]]) -> dict[str, Any]:
    """Mémoire utilisable par un modèle, puis le plus gros modèle qui y tient."""
    vram = max((g["vram_gb"] or 0 for g in gpus if not g.get("unified")), default=0)
    unified = any(g.get("unified") for g in gpus)
    # Carte dédiée vue sans sa VRAM (AMD sous Windows, lspci) : ce n'est pas « sans carte graphique ». Une puce
    # intégrée (Intel UHD, Radeon Graphics d'un Ryzen) ou un adaptateur de base reste « processeur seul ».
    unknown = any(not g.get("unified") and not g.get("vram_gb") and _DEDICATED.search(g.get("name") or "")
                  and not _INTEGRATED.search(g.get("name") or "") for g in gpus)
    ram = ram_gb or 0
    if vram >= 4:
        budget, where = vram * 0.9, f"la carte graphique ({vram:g} Go de VRAM)"
    elif unified:
        budget, where = ram * 0.6, f"la mémoire unifiée du Mac ({ram:g} Go, environ 60 % pour le modèle)"
    elif unknown:
        budget, where = ram * 0.5, (f"la RAM ({ram:g} Go, environ la moitié pour le modèle), car la mémoire de ta "
                                    "carte graphique est inconnue")
    else:
        budget, where = ram * 0.5, f"le processeur seul ({ram:g} Go de RAM, environ la moitié pour le modèle, lent)"
    fits = [m for m in MODELS if m[1] <= budget]
    if not fits:
        return {"model": None, "size_gb": None, "budget_gb": round(budget, 1),
                "reason": f"{where[0].upper()}{where[1:]} : pas assez pour un modèle local confortable. Choisis l'IA cloud (Claude Code).",
                "alternatives": [{"model": n, "size_gb": s, "note": note} for n, s, note in MODELS]}
    name, size, note = fits[0]
    slow = ""
    if vram < 4 and not unified:
        slow = (" Si ta carte graphique a assez de VRAM, choisis un modèle plus gros à la main." if unknown
                else " Sans carte graphique, compte quelques mots par seconde.")
    return {"model": name, "size_gb": size, "budget_gb": round(budget, 1),
            "reason": f"Selon {where} : {note}.{slow}",
            "alternatives": [{"model": n, "size_gb": s, "note": note} for n, s, note in MODELS if n != name]}


def install_hint() -> dict[str, str]:
    if oskit.IS_MAC:
        return {"title": "Installer Ollama", "command": "brew install ollama",
                "note": "ou l'appli Ollama.app depuis https://ollama.com/download"}
    if oskit.IS_WIN:
        return {"title": "Installer Ollama", "command": "winget install Ollama.Ollama",
                "note": "ou l'installateur depuis https://ollama.com/download"}
    return {"title": "Installer Ollama", "command": "curl -fsSL https://ollama.com/install.sh | sh",
            "note": "installateur officiel (sudo), service système ollama"}


async def detect(force: bool = False) -> dict[str, Any]:
    global _cache
    if not force and _cache is not None and time.monotonic() - _cache[0] < 600:
        info = dict(_cache[1])
        info["ollama"] = await _ollama()   # l'état d'Ollama change, la machine non
        return info
    ram = oskit.total_ram_gb()
    gpus = await _gpus()
    info = {
        "os": oskit.OS,
        "os_label": oskit.os_label(),
        "ram_gb": ram,
        "gpus": [{"name": g["name"], "vram_gb": g["vram_gb"]} for g in gpus],
        "ollama": await _ollama(),
        "recommendation": recommend(ram, gpus),
        "embed_model": {"model": EMBED_MODEL[0], "size_gb": EMBED_MODEL[1]},
        "install": install_hint(),
    }
    _cache = (time.monotonic(), info)
    return info


def _main(argv: list[str]) -> int:
    info = asyncio.run(detect(force=True))
    if "--model" in argv:
        print(info["recommendation"]["model"] or "none")
        return 0
    if "--json" in argv:
        print(json.dumps(info, ensure_ascii=False, indent=1))
        return 0
    gpus = ", ".join(f"{g['name']}{f' ({g['vram_gb']} Go)' if g['vram_gb'] else ''}" for g in info["gpus"]) or "aucune détectée"
    rec = info["recommendation"]
    print(f"Système      : {info['os_label']}")
    print(f"RAM          : {info['ram_gb']} Go")
    print(f"Carte(s)     : {gpus}")
    o = info["ollama"]
    print(f"Ollama       : {'en marche' if o['running'] else 'installé, arrêté' if o['installed'] else 'absent'}"
          f"{f' ({len(o['models'])} modèle(s))' if o['models'] else ''}")
    print(f"Conseil      : {rec['model'] or 'IA cloud'} : {rec['reason']}")
    if not o["installed"]:
        print(f"Installation : {info['install']['command']}  ({info['install']['note']})")
    if rec["model"]:
        print(f"Puis         : ollama pull {rec['model']} && ollama pull {EMBED_MODEL[0]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv))
