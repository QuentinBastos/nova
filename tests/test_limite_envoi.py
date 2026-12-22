"""Limite d'envoi par route : chaque route d'envoi a la sienne, toute autre requête est bornée (64 Mo), et le refus
dit la limite."""

from __future__ import annotations

from starlette.testclient import TestClient

from backend import main, notes, sharing

MB = 1024 * 1024


def test_chaque_route_d_envoi_a_sa_limite():
    lim = main._upload_limit
    assert lim("/api/share/files") == sharing.MAX_BYTES + MB
    assert lim("/api/notes/x/audio") == notes.MAX_CHUNK + MB
    assert lim("/api/notes/x/import") > 2 * 1024 * MB
    assert lim("/api/notes/x/photo") == notes.MAX_PHOTO + MB
    assert lim("/api/tickets/7/files") == 201 * MB
    assert lim("/v1/audio/transcriptions") == lim("/api/voice/stt") == 101 * MB
    assert lim("/api/todos") == lim("/v1/chat/completions") == 64 * MB


def test_requete_json_trop_grosse_refusee_avec_la_limite(monkeypatch):
    monkeypatch.setattr(main, "_DEFAULT_BODY_MAX", 2 * MB)
    client = TestClient(main.app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420")   # sans « with »
    r = client.post("/api/todos", content=b"{" + b" " * (3 * MB) + b"}",
                    headers={"content-type": "application/json", "x-nova": "1"})
    assert r.status_code == 413
    assert r.json()["detail"] == "Fichier trop gros (plus de 2 Mo)"
