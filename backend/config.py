"""Chargement de la configuration en modèles Pydantic typés.

config.yaml (suivi par git) porte des défauts neutres, valables pour n'importe quelle installation.
config.local.yaml (non suivi, écrit par l'assistant de premier lancement ou à la main) porte les valeurs
propres à la machine : nom, PC à GPU, dépôt des tickets. Il est fusionné clé par clé par-dessus.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = Path(os.environ.get("NOVA_CONFIG", ROOT / "config.yaml"))
LOCAL_CONFIG_PATH = Path(os.environ.get("NOVA_CONFIG_LOCAL", ROOT / "config.local.yaml"))
# Défauts propres à un déploiement (ex. docker/config.docker.yaml), glissés entre config.yaml et le fichier local.
EXTRA_DEFAULTS_PATH = Path(os.environ["NOVA_CONFIG_DEFAULTS"]) if os.environ.get("NOVA_CONFIG_DEFAULTS") else None


def expand(path: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(path)))


class ServerCfg(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8420
    ui_url: str = "http://127.0.0.1:8430/"
    ui_host: str = "127.0.0.1"   # adresse d'écoute de l'interface (si son service ne pose pas NOVA_UI_HOST)


class WeatherCfg(BaseModel):
    """Météo du résumé du matin (Open-Meteo, sans compte ni clé) : une ville, ou ses coordonnées. Vide : pas de météo."""
    city: str = ""
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)


class NewsCfg(BaseModel):
    """Grands titres du résumé du matin : adresses de fils RSS ou Atom (ex. https://www.franceinfo.fr/titres.rss).
    Vide : pas de titres. `flash_count` : articles lus (titre et chapeau) dans le flash info parlé ; `radio` : vrai
    journal de radio pour le flash, à la place de ces articles."""
    feeds: list[str] = Field(default_factory=list)
    count: int = Field(default=3, ge=0, le=10)
    flash_count: int = Field(default=6, ge=0, le=15)
    # Flash info : vrai journal de radio (fils de podcast, ex. les journaux de France Inter) lu après la partie de
    # Nova (météo, agenda, rappels), à la place des titres lus par Nova. Le plus récent publié le jour même est pris.
    radio: list[str] = Field(default_factory=list)


class UserCfg(BaseModel):
    name: str = ""                 # prénom utilisé par l'assistante ; vide = elle ne nomme personne
    assistant_name: str = "Nova"


# Réflexion du modèle avant sa réponse : non, oui (niveau par défaut du modèle), ou un niveau d'Ollama pour ceux qui en
# ont (Qwen4…). « low » suffit souvent : autant d'outils et de code justes, en un tiers de temps de moins.
Think = bool | Literal["low", "medium", "high", "max"] | None


class MacNodeCfg(BaseModel):
    """La machine maison (celle qui fait tourner Nova), quel que soit son système."""
    label: str = "Machine maison"
    base_url: str = "http://127.0.0.1:11434"
    model: str = "gemma4:12b"
    num_ctx: int = 16384
    embed_model: str = "bge-m3"
    think: Think = False
    keep_alive: str = "10m"


class WolCfg(BaseModel):
    mac_address: str = ""
    broadcast_addresses: list[str] = Field(default_factory=lambda: ["255.255.255.255"])
    port: int = 9
    ssh_relay: str = ""
    boot_timeout_s: int = 120
    poll_interval_s: float = 2.0


class DesktopNodeCfg(BaseModel):
    label: str = "PC à GPU"
    tailscale_ip: str = ""
    ollama_port: int = 11434
    power_port: int = 8421
    model: str = "gemma4:26b"
    alt_models: list[str] = Field(default_factory=list)
    # Mode « Privé » : modèle sans filtre (refus retirés) servi SANS AUCUN OUTIL ni délégation. Vide = mode masqué.
    private_model: str = ""
    num_ctx: int = 32768
    think: Think = False
    keep_alive: str = "30m"
    power_token: str = ""
    power_token_file: str = "~/.nova/power_token"
    wol: WolCfg = Field(default_factory=WolCfg)

    @property
    def enabled(self) -> bool:
        return bool(self.tailscale_ip.strip())

    @property
    def base_url(self) -> str:
        return f"http://{self.tailscale_ip}:{self.ollama_port}"

    @property
    def power_url(self) -> str:
        return f"http://{self.tailscale_ip}:{self.power_port}"

    def token(self) -> str:
        env = os.environ.get("NOVA_POWER_TOKEN", "").strip()
        if env:
            return env
        path = expand(self.power_token_file)
        if path.is_file():
            return path.read_text(encoding="utf-8").strip()
        return self.power_token.strip()


class RouterCfg(BaseModel):
    default_mode: str = "auto"
    healthcheck_timeout_ms: int = 500
    health_cache_s: float = 10
    status_poll_s: float = 10
    first_token_timeout_s: float = 45
    stream_idle_timeout_s: float = 30
    auto_sleep_after_heavy_task: bool = False
    heavy_task_min_s: float = 20
    auto_sleep_idle_s: int = 300
    auto_task_routing: bool = True
    privacy_keep_local: bool = True


class ClaudeCfg(BaseModel):
    binary: str = "claude"
    default_project: str = "~"
    timeout_s: int = 7200   # silence maximal, pas la durée de la tâche
    permission_mode: str = "acceptEdits"
    allowed_tools: list[str] = Field(default_factory=list)
    model: str = ""
    # Profil Claude propre à Nova (compte perso), distinct de celui de Claude Code au travail.
    # Vide = profil par défaut (~/.claude).
    config_dir: str = "~/.nova/claude"


class GeminiCfg(BaseModel):
    # Gemini CLI n'accepte plus les comptes Google perso (juin 2026) : coupé, ses tâches vont à Claude.
    enabled: bool = False
    binary: str = "gemini"
    default_project: str = "~/NovaMemory"
    timeout_s: int = 7200
    approval_mode: str = "auto_edit"   # default | auto_edit | yolo | plan
    model: str = ""
    include_directories: list[str] = Field(default_factory=list)



class CodexCfg(BaseModel):
    # Codex CLI d'OpenAI (connexion ChatGPT ou clé API) : proposé dès que la CLI est installée.
    enabled: bool = True
    binary: str = "codex"
    default_project: str = "~/NovaMemory"
    timeout_s: int = 7200
    model: str = ""


class AntigravityCfg(BaseModel):
    # Antigravity CLI de Google (commande « agy », compte Google) : proposé dès que la CLI est installée.
    enabled: bool = True
    binary: str = "agy"
    default_project: str = "~/NovaMemory"
    timeout_s: int = 7200
    model: str = ""


class VoiceCfg(BaseModel):
    stt_model: str = "small"
    stt_compute_type: str = "int8"
    stt_device: str = "auto"
    language: str = "fr"
    tts_model_path: str = "~/.nova/models/kokoro/kokoro-v1.0.onnx"
    tts_voices_path: str = "~/.nova/models/kokoro/voices-v1.0.bin"
    tts_voice: str = "ff_siwis"
    tts_lang: str = "fr-fr"
    tts_speed: float = 1.1
    # Flash info parlé : voix d'un modèle de mlx-audio (Apple Silicon, scripts/install_voice_mlx.sh), plus naturelle
    # que Kokoro mais plus lente (~1,3 fois la durée lue) ; vide = Kokoro. Repli sur Kokoro si elle échoue.
    flash_voice: str = ""                      # ex. fr_female, fr_male (Voxtral)
    flash_model: str = "mlx-community/Voxtral-4B-TTS-2603-mlx-bf16"
    flash_python: str = "~/.nova/tts-mlx/bin/python"


class NotesCfg(BaseModel):
    """Prise de notes (cours, réunions) : enregistrement long, transcription, notes rédigées par l'IA."""
    # Modèle Whisper des longs enregistrements : plus précis que celui de la dictée, sur le GPU s'il y en a un
    # (Apple Silicon : ~6 s par minute et quart d'audio, soit ~7 min pour un cours d'1 h 30).
    stt_model: str = "large-v3-turbo"
    # Filtre FFmpeg avant la transcription (souffle, ronflement, bruit de salle), en plus de la détection de voix.
    denoise: bool = True
    # Rédaction des notes : « auto » (Claude, sinon l'IA locale), « claude » ou « local » (jamais le cloud).
    writer: str = "auto"


class AgentCfg(BaseModel):
    # Garde-fou d'une demande au modèle local, pas une limite de travail : au-delà, Nova fait le bilan et propose de
    # continuer. 0 = aucun plafond.
    max_steps: int = 200
    history_messages: int = 30
    # Conversation avec l'IA locale presque trop longue : Nova en résume le début toute seule, après sa réponse.
    # Interrupteur dans « /context », qui remplace cette valeur.
    auto_compact: bool = True
    rag_auto_inject: bool = True
    rag_min_score: float = 0.55
    rag_top_k: int = 4
    # Outils montrés au modèle local. Un petit modèle local se perd dans une longue liste : le reste passe par
    # Claude / Gemini et les serveurs MCP de mcp.yaml.
    local_tools: list[str] = Field(default_factory=lambda: [
        "explore",   # sous-agent en lecture seule (backend/explore.py)
        "memory_search", "memory_read", "memory_write",
        "files_search", "files_read_document", "files_move_batch", "files_trash",
        "list_installed_apps", "apps_memory_usage", "quit_app", "run_shell", "web_search",
        "delegate_to_claude_code", "delegate_to_gemini",
        "todo_list", "todo_add", "todo_update", "ticket_list", "ticket_get",
        "note_search", "note_read", "note_create", "note_append", "music",
    ])


class SecurityCfg(BaseModel):
    permission_mode: str = "auto"          # ask | auto | unrestricted
    confirm_critical_external: bool = True  # même en sans-limite, confirme envoi mail / post / rm destructif
    # Une demande d'accord attend ta réponse (12 h) au lieu d'être refusée si tu n'es pas devant l'écran ; une
    # notification la rappelle. Question d'une IA de code : au-delà, elle la pose dans sa réponse et finit son tour.
    confirm_timeout_s: int = 43200
    question_timeout_s: int = 120
    # Garde-fou d'une commande qui ne finit jamais (2 h) : une longue commande va au bout, « Arrêter » la coupe.
    shell_timeout_s: int = 7200
    shell_max_output: int = 20000
    # Appairage : l'API et le flux exigent le jeton d'un appareil appairé (code à 6 chiffres).
    device_pairing: bool = True
    # Clients natifs de la machine maison (app de la barre des menus, outils MCP, agent vocal), reconnus à ce
    # qu'ils joignent 127.0.0.1 directement, sans en-tête de navigateur ni de proxy : sans jeton.
    trust_local_clients: bool = True
    # Navigateur de la machine maison (Studio sur http://127.0.0.1:8430, proxy Next sans autre relais) :
    # appairé seul au premier lancement. Mets false si un proxy sans X-Forwarded-For expose l'interface.
    trust_local_browser: bool = True


class WorkCfg(BaseModel):
    github_repo: str = ""      # « propriétaire/dépôt » : tickets et plans = issues de ce dépôt ; vide = pas de tickets
    label: str = ""            # nom affiché des tickets (ex. le nom du projet) ; vide = nom du dépôt
    projects: list[str] = Field(default_factory=lambda: ["perso"])   # projets proposés dans la todo

    @property
    def enabled(self) -> bool:
        return "/" in self.github_repo.strip()

    @property
    def display(self) -> str:
        return self.label.strip() or self.github_repo.strip().split("/")[-1]


class Settings(BaseModel):
    server: ServerCfg = Field(default_factory=ServerCfg)
    user: UserCfg = Field(default_factory=UserCfg)
    weather: WeatherCfg = Field(default_factory=WeatherCfg)
    news: NewsCfg = Field(default_factory=NewsCfg)
    memory_dir: str = "~/NovaMemory"
    # Dossiers montés en LECTURE SEULE dans la mémoire (nom -> chemin) : indexés et lisibles par
    # Nova sous « nom/… », jamais écrits. Ex. la mémoire de Claude Code sur un projet.
    memory_mounts: dict[str, str] = Field(default_factory=dict)
    data_dir: str = "~/.nova"
    mac: MacNodeCfg = Field(default_factory=MacNodeCfg)
    desktop: DesktopNodeCfg = Field(default_factory=DesktopNodeCfg)
    router: RouterCfg = Field(default_factory=RouterCfg)
    claude: ClaudeCfg = Field(default_factory=ClaudeCfg)
    gemini: GeminiCfg = Field(default_factory=GeminiCfg)
    codex: CodexCfg = Field(default_factory=CodexCfg)
    antigravity: AntigravityCfg = Field(default_factory=AntigravityCfg)
    voice: VoiceCfg = Field(default_factory=VoiceCfg)
    notes: NotesCfg = Field(default_factory=NotesCfg)
    agent: AgentCfg = Field(default_factory=AgentCfg)
    security: SecurityCfg = Field(default_factory=SecurityCfg)
    work: WorkCfg = Field(default_factory=WorkCfg)
    # Options Ollama par modèle (clé = début du nom), ajoutées à chaque requête.
    model_options: dict[str, dict[str, Any]] = Field(default_factory=dict)

    @property
    def memory_path(self) -> Path:
        return expand(self.memory_dir)

    @property
    def mount_paths(self) -> dict[str, Path]:
        return {name: expand(p) for name, p in self.memory_mounts.items()}

    def resolve_memory(self, rel: str) -> tuple[Path, bool]:
        """Chemin relatif de la mémoire -> (chemin réel, lecture seule). Lève ValueError hors des racines."""
        # Espaces autour retirés (le modèle en ajoute), sauf si le fichier existe tel quel : « A lire.md »
        # précédé d'une espace doit rester lisible et indexable.
        raw = rel.lstrip("/")
        rel = raw if raw != raw.strip() and (self.memory_path / raw).exists() else raw.strip().lstrip("/")
        head, _, rest = rel.partition("/")
        mounts = self.mount_paths
        root, readonly = (mounts[head], True) if head in mounts else (self.memory_path, False)
        if head in mounts:
            rel = rest
        target = (root / rel).resolve()
        if not target.is_relative_to(root.resolve()):
            raise ValueError("Chemin hors de la mémoire refusé")
        return target, readonly

    @property
    def data_path(self) -> Path:
        return expand(self.data_dir)


def deep_merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    """Fusion clé par clé : un dictionnaire se fusionne, toute autre valeur (liste comprise) remplace."""
    out = dict(base)
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} : un dictionnaire YAML est attendu")
    return data


def unknown_keys(data: dict[str, Any], model: type[BaseModel] | None = None, prefix: str = "") -> list[str]:
    """Clés d'un fichier de réglages que config.py ne connaît pas (« weather.cty ») : pydantic les ignore en silence,
    une faute de frappe n'aurait donc aucun effet sans que personne le voie."""
    model = model or Settings
    out: list[str] = []
    for key, value in (data or {}).items():
        field = model.model_fields.get(str(key))
        if field is None:
            out.append(f"{prefix}{key}")
            continue
        ann = field.annotation
        if isinstance(value, dict) and isinstance(ann, type) and issubclass(ann, BaseModel):
            out += unknown_keys(value, ann, f"{prefix}{key}.")
    return out


# Clés inconnues de config.local.yaml, relevées au chargement ; le backend les écrit dans son journal au démarrage.
LOCAL_UNKNOWN: list[str] = []


def load_settings(path: Path = CONFIG_PATH, local: Path = LOCAL_CONFIG_PATH) -> Settings:
    raw = _read_yaml(path)
    if EXTRA_DEFAULTS_PATH is not None:
        raw = deep_merge(raw, _read_yaml(EXTRA_DEFAULTS_PATH))
    local_raw = _read_yaml(local)
    LOCAL_UNKNOWN[:] = unknown_keys(local_raw)
    raw = deep_merge(raw, local_raw)
    settings = Settings.model_validate(raw)
    settings.memory_path.mkdir(parents=True, exist_ok=True)
    settings.data_path.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        # Bases SQLite, jeton local, configs MCP : jamais lisibles par les autres comptes de la machine, même
        # sans installateur (même règle que install.sh, install_mac.sh et docker/entrypoint.sh).
        os.chmod(settings.data_path, 0o700)
    except OSError:
        pass
    return settings


settings = load_settings()
