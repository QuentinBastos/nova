"""Démarrage à neuf : le README dit vrai sur l'installation. Chaque option des installateurs y est décrite, et les
installateurs ne contredisent pas ce que fait le Studio."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")


def test_chaque_option_de_install_sh_est_dans_le_readme():
    script = (ROOT / "scripts" / "install.sh").read_text(encoding="utf-8")
    options = set(re.findall(r"^\s+(--[a-z-]+)\)", script, re.M))
    assert {"--dir", "--ollama", "--voice"} <= options
    missing = sorted(o for o in options if f"`{o}" not in README)
    assert not missing, f"options de install.sh absentes du README : {missing}"


def test_chaque_option_de_install_ps1_est_dans_le_readme():
    script = (ROOT / "scripts" / "install.ps1").read_text(encoding="utf-8")
    block = script[script.index("param("):]
    params = re.findall(r"^\s*\[(?:switch|string)\]\$([A-Za-z]+)", block[:block.index("\n)")], re.M)
    assert "Dir" in params and "Ollama" in params
    missing = sorted(p for p in params if f"-{p}" not in README)
    assert not missing, f"options de install.ps1 absentes du README : {missing}"


def test_les_installateurs_ne_nient_pas_la_conversation_vocale():
    for name in ("install.sh", "install.ps1"):
        text = (ROOT / "scripts" / name).read_text(encoding="utf-8")
        assert "n'a pas de conversation vocale" not in text, name


def test_chaque_workflow_de_la_ci_est_cite_dans_le_readme():
    # Un workflow que le README ne cite pas passe inaperçu (l'installation sur machine vierge l'était).
    for wf in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        if wf.name in ("ci.yml", "native-android.yml", "native-windows.yml"):
            continue        # la CI de chaque push et les builds de l'appli, décrits dans leurs sections
        assert f".github/workflows/{wf.name}" in README, wf.name


def test_le_readme_dit_ce_qui_sort_de_la_machine():
    # Chaque service extérieur que le code appelle est nommé dans la section Sécurité du README.
    securite = README.split("## Sécurité", 1)[1].split("\n## ", 1)[0]
    for name in ("Open-Meteo", "Radio France", "DuckDuckGo", "Spotify", "GitHub", "Firebase", "ollama.com",
                 "Referrer-Policy"):
        assert name in securite, name


def test_le_guide_de_contribution_reprend_les_commandes_de_la_ci():
    # CONTRIBUTING.md donne les mêmes vérifications que la section Développer du README, sans en inventer.
    guide = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    assert "CONTRIBUTING.md" in README
    for cmd in ("uv run pytest -q", "uvx ruff@0.17.7 check .", "npx tsc --noEmit -p . && npm run lint",
                "npx prettier --check . ../e2e/tests", "npx playwright test"):
        assert cmd in guide and cmd in README, cmd
    for tpl in ("ISSUE_TEMPLATE/bug.md", "ISSUE_TEMPLATE/idee.md", "pull_request_template.md"):
        assert "Aucune donnée personnelle" in (ROOT / ".github" / tpl).read_text(encoding="utf-8"), tpl


def test_le_readme_explique_les_fonctions_du_telephone():
    # Barre du bas, Musique, flash radio, assistant écran verrouillé et écouteurs en mode appel : expliqués.
    for words in ("Barre du bas", "mini-lecteur", "news.radio", "Assistant numérique", "mode « appel »",
                  "pas les AirPods"):
        assert words in README, words


def test_faille_et_code_de_conduite_renvoient_au_signalement_prive():
    # Pas d'adresse e-mail publique : le signalement privé de GitHub (activé sur le dépôt).
    url = "https://github.com/QuentinBastos/nova/security/advisories/new"
    for name in ("SECURITY.md", "CODE_OF_CONDUCT.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert url in text, name
        assert "@" not in text.replace("https://", ""), name   # aucune adresse e-mail
        assert name in README, name


def test_les_captures_du_readme_existent_et_sont_decrites():
    import re

    images = re.findall(r'<img src="([^"]+)"[^>]*alt="([^"]+)"', README)
    assert len(images) == 3
    for src, alt in images:
        assert (ROOT / src).is_file(), src
        assert len(alt) > 20, src          # texte de remplacement utile aux lecteurs d'écran


def test_le_choix_d_issue_renvoie_les_failles_au_signalement_prive():
    import yaml

    cfg = yaml.safe_load((ROOT / ".github" / "ISSUE_TEMPLATE" / "config.yml").read_text(encoding="utf-8"))
    urls = [link["url"] for link in cfg["contact_links"]]
    assert "https://github.com/QuentinBastos/nova/security/advisories/new" in urls
    for tpl in ("bug.md", "idee.md"):
        head = (ROOT / ".github" / "ISSUE_TEMPLATE" / tpl).read_text(encoding="utf-8").split("---")[1]
        meta = yaml.safe_load(head)
        assert meta["name"] and meta["about"], tpl   # champs exigés par GitHub pour proposer le modèle


def test_le_readme_dit_les_limites_d_envoi_et_les_reglages_inconnus():
    # Les limites écrites dans le README sont celles du code (main._upload_rule), et le message des réglages inconnus
    # est celui que le backend écrit au démarrage.
    from backend import main, notes, sharing

    mb = 1024 * 1024
    for size, words in ((sharing.MAX_BYTES, "50 Mo pour un fichier partagé"), (notes.MAX_PHOTO, "20 Mo pour une photo"),
                        (main._TICKET_FILE_MAX, "200 Mo pour une pièce de ticket"),
                        (main._STT_MAX, "100 Mo pour une transcription"),
                        (main._DEFAULT_BODY_MAX, "64 Mo pour tout le reste")):
        assert words in README and words.startswith(str(size // mb)), words
    assert notes.MAX_IMPORT == 2 * 1024 * mb and "2 Go pour un enregistrement importé" in README
    assert "Réglage inconnu dans\nconfig.local.yaml" in README or "Réglage inconnu dans config.local.yaml" in README



def test_le_depannage_dit_comment_mieux_comprendre_la_voix():
    """Voix mal comprise : le Dépannage nomme le réglage du modèle Whisper et le micro écouté par l'appli Android."""
    row = next(line for line in README.splitlines() if line.startswith("| Nova comprend mal ce que tu dis"))
    assert "`voice.stt_model: large-v3-turbo`" in row and "micro du téléphone" in row
    config = (ROOT / "config.yaml").read_text(encoding="utf-8")
    assert "large-v3-turbo" in config.split("\nvoice:", 1)[1].split("\n\n", 1)[0]


def test_sans_la_voix_les_routes_disent_comment_l_installer(monkeypatch):
    """Installé sans --voice : dictée, synthèse et transcription OpenAI répondent 503 en nommant l'option de
    l'installateur, pas une commande uv à part (qu'une mise à jour défaisait)."""
    from starlette.testclient import TestClient

    from backend import main

    monkeypatch.setattr(main.voice, "availability", lambda: {"stt": False, "tts": False})
    client = TestClient(main.app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8420",
                        headers={"X-Nova": "1"})
    answers = [client.post("/api/voice/stt", files={"audio": ("a.wav", b"x", "audio/wav")}),
               client.post("/api/voice/tts", json={"text": "bonjour"})]
    for r in answers:
        assert r.status_code == 503 and "install.sh --voice" in r.json()["detail"], r.text
    from backend import openai_api
    assert openai_api.STT_MISSING == main.STT_MISSING
    studio = (ROOT / "livekit_app" / "components" / "studio")
    for name in ("DictateButton.tsx", "notes/NotesView.tsx"):
        assert "installateur avec --voice" in (studio / name).read_text(encoding="utf-8"), name
    assert "uv sync --extra voice" not in (studio / "notes" / "NotesView.tsx").read_text(encoding="utf-8")


def test_la_ci_controle_la_mise_en_forme_du_studio_et_des_tests():
    """Le job Interface passe prettier sur le Studio et les tests de bout en bout (A-056 : 13 fichiers avaient
    dérivé sans que personne le voie) ; tsconfig.json, réécrit par Next.js à chaque build, en est exclu."""
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    interface = ci.split("name: Interface (types, lint, build)", 1)[1].split("    name: ", 1)[0]
    assert "npx prettier --check . ../e2e/tests" in interface
    ignore = (ROOT / "livekit_app" / ".prettierignore").read_text(encoding="utf-8").splitlines()
    assert "tsconfig.json" in ignore


def test_le_readme_dit_que_conversation_et_notes_partagent_whisper():
    """Notes et conversation sur le même Whisper : un seul exemplaire en mémoire (voice.shared_whisper). Le README le
    dit, et config.yaml ne présente plus le modèle des notes comme forcément plus précis que celui de la dictée."""
    assert "partagé avec la conversation vocale si `voice.stt_model` est le même" in README
    config = (ROOT / "config.yaml").read_text(encoding="utf-8")
    assert "plus précis que celui de la dictée" not in config
    assert "un seul en mémoire" in config
