"""Tests de Nova : chaque session de tests a ses propres dossiers de données et de mémoire (jamais ceux de
la machine), posés AVANT le premier import du backend, qui lit sa configuration à l'import."""

import os
import tempfile
from pathlib import Path

_ROOT = Path(tempfile.mkdtemp(prefix="nova-tests-"))
(_ROOT / "defaults.yaml").write_text(
    f"data_dir: {_ROOT / 'data'}\nmemory_dir: {_ROOT / 'memoire'}\n"
    "work:\n  github_repo: ''\n"
    # Jeton d'alimentation du PC (copié par la sauvegarde) : jamais celui de ~/.nova.
    f"desktop:\n  power_token_file: {_ROOT / 'power_token'}\n", encoding="utf-8")
os.environ["NOVA_CONFIG_DEFAULTS"] = str(_ROOT / "defaults.yaml")
os.environ["NOVA_CONFIG_LOCAL"] = str(_ROOT / "absent.yaml")
for var in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "NOVA_ACTOR", "GEMINI_CLI"):
    os.environ.pop(var, None)

import pytest  # noqa: E402


@pytest.fixture
def data_dir() -> Path:
    from backend.config import settings

    return settings.data_path


def studio_source() -> str:
    """Tout le code du Studio (components/studio, sans les sous-dossiers) : NovaStudio.tsx et les composants et
    hooks qui en sont sortis. Un test qui y cherche un morceau ne casse pas quand le code change de fichier."""
    folder = Path(__file__).resolve().parents[1] / "livekit_app" / "components" / "studio"
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted([*folder.glob("*.tsx"), *folder.glob("*.ts")]))



@pytest.fixture(autouse=True)
def _sans_vrai_tailscale(monkeypatch):
    """Aucun test ne dépend du Tailscale de la machine qui les lance (arrêté, il fait échouer un réveil simulé)."""
    from backend import oskit

    monkeypatch.setattr(oskit, "_tailscale_bin", lambda: None)
