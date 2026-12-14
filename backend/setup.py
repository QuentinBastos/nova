"""Premier lancement : état de la configuration et écriture de config.local.yaml par l'assistant.

L'assistant de l'interface s'affiche tant que config.local.yaml n'existe pas. Il écrit ce fichier
(fusion avec l'existant), puis le backend redémarre pour relire la configuration : chaque module lit
`settings` à l'import, une relecture à chaud laisserait des valeurs anciennes un peu partout.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shlex
import shutil
import signal
import threading
from typing import Any

import yaml
from pydantic import BaseModel, Field

from . import oskit
from .config import LOCAL_CONFIG_PATH, _read_yaml, deep_merge, expand, settings

log = logging.getLogger("nova.setup")

_REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_MAC = re.compile(r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")
_MODEL = re.compile(r"^[A-Za-z0-9_.:/-]{1,80}$")
# Modèle du mode Privé : souvent tiré de Hugging Face (« hf.co/auteur/nom-GGUF:Q4_K_M »), donc plus long.
_PRIVATE_MODEL = re.compile(r"^[A-Za-z0-9_.:/-]{1,120}$")
# Adresse du PC à GPU : une IPv4 ou un nom (MagicDNS), sans http://, port, chemin ni espace (l'URL est
# construite autour : http://<adresse>:11434).
_HOST = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,62})(?:\.[A-Za-z0-9-]{1,63})*$")


class SetupDesktop(BaseModel):
    enabled: bool = False
    label: str = Field(default="PC à GPU", max_length=40)
    tailscale_ip: str = Field(default="", max_length=64)
    mac_address: str = Field(default="", max_length=17)
    model: str = Field(default="", max_length=80)
    # Mode « Privé » : modèle sans filtre servi sans aucun outil. Vide = mode masqué ; absent = inchangé.
    private_model: str | None = Field(default=None, max_length=120)


class SetupBody(BaseModel):
    user_name: str = Field(default="", max_length=40)
    machine_label: str = Field(default="", max_length=40)
    # local = Ollama sur la machine maison ; cloud = Claude Code (et Gemini) seulement ; both = les deux
    ai: str = Field(default="local", pattern="^(local|cloud|both)$")
    local_model: str = Field(default="", max_length=80)
    desktop: SetupDesktop = Field(default_factory=SetupDesktop)
    tickets_repo: str = Field(default="", max_length=120)
    tickets_label: str = Field(default="", max_length=40)
    # Clés cloud facultatives : jamais dans config.local.yaml, mais dans ~/.nova/cloud.env (chmod 600).
    # Vide = inchangée. Claude Code peut aussi se connecter par compte (claude, puis /login).
    anthropic_api_key: str = Field(default="", max_length=300)
    gemini_api_key: str = Field(default="", max_length=300)


# ---------------------------------------------------------------- clés cloud
CLOUD_KEYS = {"anthropic_api_key": "ANTHROPIC_API_KEY", "gemini_api_key": "GEMINI_API_KEY"}


def _cloud_file() -> Any:
    return settings.data_path / "cloud.env"


def cloud_env() -> dict[str, str]:
    """Variables des clés cloud, ajoutées à l'environnement de Claude Code et de Gemini CLI."""
    out: dict[str, str] = {}
    try:
        for line in _cloud_file().read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() in CLOUD_KEYS.values() and value.strip():
                out[key.strip()] = value.strip()
    except OSError:
        pass
    return out


def _save_cloud(body: SetupBody) -> bool:
    """Écrit les clés fournies (les autres restent). Rend vrai si une clé Gemini vient d'être donnée."""
    current = cloud_env()
    for field, var in CLOUD_KEYS.items():
        value = getattr(body, field).strip()
        if value:
            if not re.fullmatch(r"[A-Za-z0-9_\-.]{10,300}", value):
                raise ValueError("Clé API invalide (caractères inattendus)")
            current[var] = value
    if current:
        path = _cloud_file()
        tmp = path.with_suffix(".tmp")
        tmp.write_text("".join(f"{k}={v}\n" for k, v in current.items()), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    return bool(body.gemini_api_key.strip())   # vrai seulement pour une clé donnée à l'instant


def needed() -> bool:
    return not LOCAL_CONFIG_PATH.is_file()


def _claude_login_command() -> str:
    """Commande qui lance Claude Code dans le profil de Nova (même chemin que claude_delegate), avant /login."""
    d = settings.claude.config_dir.strip()
    if not d:
        return "claude"
    chemin = str(expand(d))
    if os.name == "nt":
        # Guillemets simples PowerShell (' doublé) : pas de développement de $ dans le chemin.
        return "$env:CLAUDE_CONFIG_DIR='" + chemin.replace("'", "''") + "'; claude"
    return f"CLAUDE_CONFIG_DIR={shlex.quote(chemin)} claude"


def _node_from_nova() -> bool:
    """Le Node trouvé est celui qu'install.sh a posé dans ~/.local/share/nova/node (pas de Node 20 sur la
    machine) : `npm install -g` sans --prefix y mettrait claude, dans un dossier qu'aucun terminal ne regarde."""
    node = shutil.which("node", path=oskit.tool_path())
    if not node:
        return False
    home = os.path.realpath(os.path.expanduser("~/.local/share/nova/node"))
    return os.path.realpath(node).startswith(home + os.sep)


def state() -> dict[str, Any]:
    """Ce que l'assistant affiche : faut-il configurer, et ce que la machine sait déjà faire."""
    return {
        "needed": needed(),
        "current": {
            "user_name": settings.user.name,
            "machine_label": settings.mac.label,
            "local_model": settings.mac.model,
            "default_mode": settings.router.default_mode,
            "desktop": {
                "enabled": settings.desktop.enabled,
                "label": settings.desktop.label,
                "tailscale_ip": settings.desktop.tailscale_ip,
                "mac_address": settings.desktop.wol.mac_address,
                "model": settings.desktop.model,
                "private_model": settings.desktop.private_model,
            },
            "tickets_repo": settings.work.github_repo,
            "tickets_label": settings.work.label,
        },
        "cloud_keys": {var: var in cloud_env() for var in CLOUD_KEYS.values()},
        "tools": {
            "gh": bool(shutil.which("gh")),
            "claude": bool(shutil.which(settings.claude.binary) or os.path.exists(os.path.expanduser("~/.local/bin/claude"))),
            "ollama": bool(shutil.which("ollama")),
            "node_from_nova": _node_from_nova(),   # commande d'installation de Claude Code avec --prefix ~/.local
        },
        "claude_login": _claude_login_command(),   # l'interface ajoute « , puis /login »
    }


def build_local(body: SetupBody, current_mode: str = "", current_private: str | None = None) -> dict[str, Any]:
    """Traduit les réponses de l'assistant en clés de config.local.yaml (validées ici). `current_mode` : le
    mode qui tourne vraiment (choisi dans le Studio), à défaut celui du fichier ; `current_private` : le
    modèle Privé en service (celui du Studio s'il y en a un), à défaut celui de la config.

    Nom de machine vide : `mac.label` vaut None, que save() retire du fichier (retour au nom par défaut)."""
    out: dict[str, Any] = {"user": {"name": body.user_name.strip()}, "mac": {"label": body.machine_label.strip() or None}}
    if body.local_model.strip():
        if not _MODEL.match(body.local_model.strip()):
            raise ValueError("Nom de modèle invalide")
        out.setdefault("mac", {})["model"] = body.local_model.strip()
    # Le mode actuel est gardé s'il va avec le choix (ex. « PC GPU » ou « Gemini » pour « les deux ») :
    # relancer l'assistant sans rien changer ne change pas de mode. Le PC à GPU désactivé ne peut plus
    # servir de mode. Toujours écrit : le backend le reprend aussi comme mode mémorisé.
    current = current_mode or settings.router.default_mode
    if current_private is None:
        current_private = settings.desktop.private_model
    private_after = current_private if body.desktop.private_model is None else body.desktop.private_model
    same = {"local": {"mac_only", "pc_fixe", "prive"}, "cloud": {"claude", "gemini", "codex", "antigravity"},
            "both": {"auto", "pc_fixe", "gemini", "codex", "antigravity", "prive"}}[body.ai]
    if current not in same or (current in {"pc_fixe", "prive"} and not body.desktop.enabled) or (
            current == "prive" and not private_after.strip()):
        current = {"local": "mac_only", "cloud": "claude", "both": "auto"}[body.ai]
    out["router"] = {"default_mode": current}

    d = body.desktop
    if d.enabled:
        ip = d.tailscale_ip.strip()
        if not ip:
            raise ValueError("Adresse du PC à GPU manquante")
        if not _HOST.match(ip):
            raise ValueError("Adresse du PC invalide : une IP ou un nom, sans http:// ni port (ex. 100.101.102.103)")
        mac = d.mac_address.strip()
        if mac and not _MAC.match(mac):
            raise ValueError("Adresse MAC invalide (format aa:bb:cc:dd:ee:ff)")
        desk: dict[str, Any] = {"label": d.label.strip() or "PC à GPU", "tailscale_ip": ip,
                                "wol": {"mac_address": mac}}
        if d.model.strip():
            if not _MODEL.match(d.model.strip()):
                raise ValueError("Nom de modèle du PC invalide")
            desk["model"] = d.model.strip()
        if d.private_model is not None:   # vide le retire (mode masqué)
            private = d.private_model.strip()
            if private and not _PRIVATE_MODEL.match(private):
                raise ValueError("Nom du modèle Privé invalide")
            desk["private_model"] = private
        out["desktop"] = desk
    else:
        out["desktop"] = {"tailscale_ip": ""}

    repo = body.tickets_repo.strip().removeprefix("https://github.com/").strip("/")
    if repo and not _REPO.match(repo):
        raise ValueError("Dépôt GitHub attendu sous la forme propriétaire/dépôt")
    out["work"] = {"github_repo": repo, "label": body.tickets_label.strip()}
    return out


HEADER = ("# Écrit par l'assistant de configuration de Nova. Modifiable à la main ;\n"
          "# fusionné clé par clé par-dessus config.yaml (modèle : config.example.yaml).\n")


def _hand_comments(text: str) -> bool:
    """Le fichier a des commentaires écrits à la main (autres que l'en-tête de l'assistant) : yaml.safe_dump
    ne les garde pas, une copie .bak les conserve."""
    ours = set(HEADER.splitlines())
    return any("#" in line and line.strip() not in ours for line in text.splitlines())


def backup_path() -> Any:
    return LOCAL_CONFIG_PATH.with_name(LOCAL_CONFIG_PATH.name + ".bak")


def save(body: SetupBody, current_mode: str = "", current_private: str | None = None) -> dict[str, Any]:
    """Fusionne les réponses dans config.local.yaml. ValueError (message lisible, rendu en 400) pour une
    réponse invalide ou un fichier existant qui n'est pas du YAML valide."""
    updates = build_local(body, current_mode, current_private)
    try:
        previous_text = LOCAL_CONFIG_PATH.read_text(encoding="utf-8") if LOCAL_CONFIG_PATH.is_file() else ""
        previous = _read_yaml(LOCAL_CONFIG_PATH)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" (ligne {mark.line + 1})" if mark is not None else ""
        raise ValueError(f"{LOCAL_CONFIG_PATH.name} n'est pas du YAML valide{where} : corrige-le ou "
                         "supprime-le, puis relance l'assistant") from exc
    if _save_cloud(body):
        updates["gemini"] = {"enabled": True}   # une clé API Gemini remplace la connexion par compte
    merged = deep_merge(previous, updates)
    mac = merged.get("mac")
    if isinstance(mac, dict) and mac.get("label") is None:   # nom de machine effacé : nom par défaut
        mac.pop("label", None)
        if not mac:
            merged.pop("mac")
    if previous_text and _hand_comments(previous_text):
        backup_path().write_text(previous_text, encoding="utf-8")
        log.info("Ancien config.local.yaml (avec ses commentaires) gardé dans %s", backup_path().name)
    tmp = LOCAL_CONFIG_PATH.with_suffix(".yaml.tmp")
    tmp.write_text(HEADER + yaml.safe_dump(merged, allow_unicode=True, sort_keys=False), encoding="utf-8")
    os.replace(tmp, LOCAL_CONFIG_PATH)
    log.info("config.local.yaml écrit par l'assistant")
    return merged


def schedule_restart(delay: float = 1.0, grace: float = 6.0) -> None:
    """Le service (launchd, systemd, tâche planifiée, Docker) relance le backend, qui relit la config.

    SIGTERM d'abord (arrêt propre) ; mais uvicorn attend sans limite la fin des connexions ouvertes, et le flux
    /api/events d'un Studio ouvert ailleurs ne finit jamais : passé `grace` secondes, sortie forcée."""
    loop = asyncio.get_running_loop()
    loop.call_later(delay, os.kill, os.getpid(), signal.SIGTERM)
    timer = threading.Timer(delay + grace, os._exit, args=(0,))
    timer.daemon = True
    timer.start()
