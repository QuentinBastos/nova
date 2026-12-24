"""Lot G (documentation) : le README suit le code et les scripts qu'il décrit."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")


def test_desinstaller_linux_voix_a_part() -> None:
    """Sans --voice, nova-livekit et nova-voice n'existent pas : les nommer avec nova-agent et nova-ui fait
    échouer `systemctl disable --now` avant l'arrêt, et les deux services restent lancés."""
    commandes = re.findall(r"systemctl --user disable --now ([^`]+)`", README)
    assert commandes, "commande de désinstallation Linux introuvable"
    for unites in commandes:
        noms = set(unites.split())
        assert not ({"nova-agent", "nova-ui"} & noms and {"nova-livekit", "nova-voice"} & noms), unites
    assert "systemctl --user disable --now nova-agent nova-ui`" in README


def test_desinstaller_linux_liens_node() -> None:
    """install.sh relie node, npm et npx de ~/.local/bin au Node de Nova : le README les cite avec lui."""
    install = (ROOT / "scripts" / "install.sh").read_text(encoding="utf-8")
    assert "for b in node npm npx" in install
    assert "`npx` de `~/.local/bin`" in README


def test_restauration_tasks_db_sans_wal(data_dir: Path) -> None:
    """tasks.db reste en journal classique : le reste à effacer est tasks.db-journal, pas -wal ni -shm."""
    from backend import work

    con = work._db()
    try:
        mode = con.execute("PRAGMA journal_mode").fetchone()[0]
    finally:
        con.close()
    assert mode.lower() != "wal"
    assert "tasks.db-journal" in README
    assert "tasks.db-wal" not in README


def test_voix_interrupteur_du_studio() -> None:
    """Le serveur vocal n'apparaît dans Machines que s'il tourne, pour le couper ; le README dit comment l'allumer."""
    from tests.conftest import studio_source

    studio = studio_source()
    assert "{voice?.running && (" in studio and "voice?.installed" not in studio
    assert "toggleMacService('voice')" in studio
    assert "ne montre le serveur vocal que s'il\ntourne, pour le couper. Pour l'allumer" in README
    assert "interrupteur de l'IA locale (et du serveur vocal LiveKit, seulement s'il tourne)" in README
    # Les installateurs ne promettent plus un interrupteur qui n'est pas là.
    for name in ("install.sh", "install.ps1"):
        assert "interrupteur Voix" not in (ROOT / "scripts" / name).read_text(encoding="utf-8-sig"), name
