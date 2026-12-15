"""Bac à sable des commandes de lecture du modèle, pour de vrai (pas simulé) : jetons d'appareil et clés du cloud
illisibles, le reste lisible. Sous macOS avec sandbox-exec, sous Linux avec bubblewrap (installé par la CI)."""

import subprocess
import sys

import pytest

from backend import oskit
from backend.config import settings


def _tool() -> str | None:
    if sys.platform == "win32":
        return None
    tool, _why = oskit.shell_sandbox()
    return tool


@pytest.mark.skipif(_tool() is None, reason="pas de bac à sable sur cette machine")
def test_jetons_illisibles_le_reste_lisible():
    data = settings.data_path
    data.mkdir(parents=True, exist_ok=True)
    token, env, other = data / "app_token", data / "cloud.env", data / "notes-lisibles.txt"
    token.write_text("jeton-secret", encoding="utf-8")
    env.write_text("CLE=secrete", encoding="utf-8")
    other.write_text("lisible", encoding="utf-8")
    try:
        def run(path):
            p = subprocess.run(oskit.shell_argv(f"cat '{path}'", True), capture_output=True, text=True, timeout=30)
            return p.stdout

        if "Operation not permitted" in subprocess.run(oskit.shell_argv("true", True), capture_output=True,
                                                         text=True, timeout=30).stderr:
            pytest.skip("bac à sable refusé ici (déjà dans un autre bac à sable)")
        assert "lisible" in run(other)
        assert "jeton-secret" not in run(token)
        assert "secrete" not in run(env)
    finally:
        for f in (token, env, other):
            f.unlink(missing_ok=True)
