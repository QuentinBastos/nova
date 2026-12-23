"""Relecture 1, lot documentation : le README et docs/ia-locale.md disent ce que fait le code (désinstallation
Windows, connexion de Claude Code sous Windows et Linux, règles d'autorisation de Claude Code, install_mac.sh sans
--app-only, page hors ligne de la machine maison)."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
DOC = ROOT / "docs" / "ia-locale.md"


def _text(path: Path) -> str:
    """Texte du fichier, espaces et retours à la ligne ramenés à une espace (les phrases sont coupées à 115 colonnes)."""
    return re.sub(r"\s+", " ", path.read_text(encoding="utf-8"))


def _section(text: str, start: str, end: str) -> str:
    i = text.index(start)
    return text[i:text.index(end, i)]


# ---------------------------------------------------------------- 1 et 5. désinstallation Windows
def test_desinstallation_windows_arrete_les_programmes_avant_de_retirer_les_taches():
    windows = _section(_text(README), "- Windows : `Unregister-ScheduledTask`", "- Interface publiée sur le tailnet")
    stop = ROOT / "scripts" / "windows" / "nova-stop.ps1"
    assert stop.is_file()
    names = re.search(r"ValidateSet\(([^)]*)\)", stop.read_text(encoding="utf-8")).group(1)
    for name in ("agent", "ui", "livekit", "voice"):
        assert f"'{name}'" in names and f"'{name}'" in windows
    # Ordre : la tâche d'abord (sinon le lanceur relance le programme 3 s plus tard), puis nova-stop.ps1, puis le
    # retrait de la tâche.
    i_task = windows.index("Stop-ScheduledTask")
    i_stop = windows.index("nova-stop.ps1 -Name $t")
    i_unreg = windows.index("Unregister-ScheduledTask -TaskPath")
    assert i_task < i_stop < i_unreg
    # Politique d'exécution par défaut de Windows : le script n'est lancé que par -ExecutionPolicy Bypass -File.
    assert "powershell -ExecutionPolicy Bypass -File .\\scripts\\windows\\nova-stop.ps1" in windows


# ---------------------------------------------------------------- 2. connexion de Claude Code sous Windows
def test_doc_connexion_claude_sous_windows_en_powershell():
    doc = DOC.read_text(encoding="utf-8")
    bash = re.search(r"```bash\n(npm install -g @anthropic-ai/claude-code.*?)```", doc, re.S).group(1)
    login = next(line for line in bash.splitlines() if line.startswith("CLAUDE_CONFIG_DIR="))
    assert "Windows" not in login   # forme POSIX, refusée par PowerShell
    ps = re.search(r"```powershell\n(.*?)```", doc, re.S).group(1)
    assert ps.startswith('$env:CLAUDE_CONFIG_DIR="$env:USERPROFILE\\.nova\\claude"; claude')

    # Même forme que celle de l'assistant sous Windows (backend/setup.py, _claude_login_command).
    setup_py = (ROOT / "backend" / "setup.py").read_text(encoding="utf-8")
    assert "\"$env:CLAUDE_CONFIG_DIR='\"" in setup_py


# ---------------------------------------------------------------- 7 et 8. npm et claude introuvables
def test_doc_chemin_de_npm_et_claude_comme_l_assistant():
    doc = _text(DOC)
    setup_tsx = (ROOT / "livekit_app" / "components" / "studio" / "Setup.tsx").read_text(encoding="utf-8")
    install = (ROOT / "scripts" / "install.sh").read_text(encoding="utf-8")
    # Linux : l'assistant et install.sh disent de se reconnecter (ou de relire ~/.profile) ; la doc aussi.
    assert ". ~/.profile" in setup_tsx and ". ~/.profile" in install
    assert "reconnecte-toi (ou lance `. ~/.profile` dans le terminal)" in doc
    # macOS avec le Node installé par Nova : ~/.local/bin n'est dans le PATH d'aucun terminal.
    assert '.local/share/nova/node' in install and "~/.zprofile" in doc
    assert "npm install -g --prefix ~/.local @anthropic-ai/claude-code # Linux, ou Node installé par Nova" in doc


# ---------------------------------------------------------------- 3 et 4. règles d'autorisation de Claude Code
def test_readme_nomme_les_regles_de_claude_qui_passent_sans_validation():
    from mcp_servers import claude_delegate

    readme = _text(README)
    config = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    for rule in config["claude"]["allowed_tools"]:
        m = re.fullmatch(r"Bash\((.+?):\*\)", rule)
        assert m, rule
        command = m.group(1)
        if rule.replace(" ", "").startswith(claude_delegate._PREFIX_WRITES):
            # Filtrées par run_claude : elles passent par nova-permission.
            assert f"`{command}`" in readme and "passent par Nova dans tous les modes" in readme
        elif command in {"git status", "ls"}:
            assert "seules les règles `git status` et `ls`" in readme
        else:
            # Règle qui lance du code du projet sans validation en Équilibré : le README doit la nommer.
            assert f"`{command}`" in readme, f"{command} passe sans validation en Équilibré sans que le README le dise"
    assert "passent sans validation en *Équilibré* et en *Sans limite*" in readme


def test_readme_regles_ask_des_secrets():
    source = (ROOT / "mcp_servers" / "claude_delegate.py").read_text(encoding="utf-8")
    name = re.search(r'data_path / "([^"]+\.json)"', source).group(1)
    assert '"--settings"' in source and '"ask"' in source
    readme = _text(README)
    assert f"`{name}`" in readme
    # Grep : seuls le dossier et le filtre de fichiers comptent, pas le texte cherché.
    from backend.agent import _secret_path_in

    assert _secret_path_in({"pattern": "*.env"}, "Grep") is None
    assert _secret_path_in({"glob": "*.env"}, "Grep") == "*.env"
    assert "pas le texte cherché" in readme
    assert "motif de fichiers de Grep (`*.env`)" not in readme


def test_readme_commandes_destructives_reconnues_par_le_code(monkeypatch):
    from backend import oskit
    from mcp_servers.macos_tools import classify_shell
    from mcp_servers.registry import _is_destructive_shell, _prog_destructive

    # Règle POSIX (macOS, Linux) : sous Windows, toute commande est déjà validée, sans distinguer sort.
    monkeypatch.setattr(oskit, "IS_WIN", False)
    monkeypatch.setattr(oskit, "shell_sandbox", lambda: ("sandbox-exec", ""))

    readme = _text(README)
    reason = classify_shell("sort --compress-program=sh f")
    assert reason and _is_destructive_shell(reason, "sort --compress-program=sh f")
    assert "`sort --compress-program`" in readme
    for word in ("`robocopy`", "`/MIR`", "`/PURGE`", "`/MOV`", "`/MOVE`", "`& $variable`", "`[IO.File]::Write…`",
                 "`files_move_batch`"):
        assert word in readme
    # Chaque option de robocopy que le code juge destructive est nommée dans le README.
    for option in ("/MIR", "/PURGE", "/MOV", "/MOVE"):
        assert _prog_destructive("robocopy", ["C:\\a", "C:\\b", option]), option
        assert f"`{option}`" in readme


def test_readme_config_local_remplace_la_liste_allowed_tools():
    """La liste de config.local.yaml remplace celle de config.yaml (pas de fusion des listes) : le README le dit, et
    dit que le réglage vaut pour tous les dossiers, pas pour un dépôt."""
    from backend.config import deep_merge

    base = {"claude": {"allowed_tools": ["Bash(git status:*)", "Bash(ls:*)", "Bash(npm run:*)"], "model": ""}}
    merged = deep_merge(base, {"claude": {"allowed_tools": ["Bash(git status:*)"]}})
    assert merged["claude"]["allowed_tools"] == ["Bash(git status:*)"]
    assert merged["claude"]["model"] == ""
    readme = _text(README)
    assert ("recopie `claude.allowed_tools` sans eux dans `config.local.yaml` : la liste y remplace celle de "
            "`config.yaml`, pour tous les dossiers") in readme
    assert "pour un dépôt dont tu ne connais pas le contenu" not in readme


# ---------------------------------------------------------------- 6. install_mac.sh sans --app-only
def test_readme_previent_que_install_mac_coupe_les_services():
    script = (ROOT / "scripts" / "install_mac.sh").read_text(encoding="utf-8")
    power = (ROOT / "scripts" / "nova_power.sh").read_text(encoding="utf-8")
    assert re.search(r'nova_power\.sh"\s+off\s+all', script)
    assert "com.nova.agent" in re.search(r"STUDIO_LABELS=\(([^)]*)\)", power).group(1)
    nova_app = _section(_text(README), "#### Nova.app (macOS, facultative)", "### 3. Premier lancement")
    assert "éteignant et désactivant tous les services, Studio compris" in nova_app


# ---------------------------------------------------------------- demandes des autres lots
def test_readme_page_hors_ligne_et_recompilation_de_nova_app():
    readme = _text(README)
    sw = (ROOT / "livekit_app" / "public" / "sw.js").read_text(encoding="utf-8")
    assert "fiche Play Store" in sw and "sa liste d'appareils, avec l'interrupteur de connexion" in readme
    assert "onHomeMachine" in sw and "Sur la machine maison elle-même" in readme
    update = (ROOT / "scripts" / "update.sh").read_text(encoding="utf-8")
    assert "source-tree" in update
    assert "diffèrent de celles de l'app installée" in readme
    assert "même quand Nova est déjà à jour" not in readme


def test_doc_sans_tiret_cadratin_ni_ancien_nom():
    for path in (README, DOC):
        text = path.read_text(encoding="utf-8")
        assert "\u2014" not in text, path.name
        assert "jarvis" not in text.lower(), path.name
