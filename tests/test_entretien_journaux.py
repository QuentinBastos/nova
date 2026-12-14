"""Réglages > Entretien : les erreurs montrées des journaux sont celles qui comptent."""


def test_erreurs_de_redemarrage_du_backend_ignorees(tmp_path, monkeypatch):
    from backend import maintenance
    from backend.config import settings

    port = settings.server.port
    log = tmp_path / "ui.log"
    log.write_text(
        f"Error: connect ECONNREFUSED 127.0.0.1:{port}\n"
        f"    at <unknown> (Error: connect ECONNREFUSED 127.0.0.1:{port}) {{\n"
        f"Failed to proxy http://127.0.0.1:{port}/api/apps/memory Error: connect ECONNREFUSED\n"
        "TypeError: Cannot read properties of undefined\n", encoding="utf-8")
    monkeypatch.setattr(maintenance, "_log_files", lambda: {"ui": log})
    lines = [e["line"] for e in maintenance.recent_errors()]
    assert lines == ["TypeError: Cannot read properties of undefined"]
