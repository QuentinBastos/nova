"""Sous-agent de l'IA locale (outil « explore ») : une recherche ou une longue lecture faite à part, dans son propre
contexte. L'assistante n'en reçoit que la conclusion, et garde sa place pour la conversation. Il ne fait que lire."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from pydantic import Field, create_model

from mcp_servers.claude_delegate import DATA_RULE
from mcp_servers.macos_tools import _follow_cd, _shell_reason, classify_shell
from mcp_servers.registry import REGISTRY, ToolSpec, parse_args

from .config import AgentCfg, settings

NAME = "explore"
MAX_STEPS = 40            # lectures avant de conclure avec ce qu'il a
MAX_CONCLUSION = 9000     # caractères rendus à l'assistante
# Ce qu'il peut appeler. Ni mails ni coffre : l'assistante les lit elle-même. Ni « explore » : un seul niveau.
TOOLS = ("files_search", "files_list", "files_read_document", "run_shell", "memory_search", "memory_read",
         "note_search", "note_read", "web_search")

PROMPT = """Tu es un sous-agent de {assistant}, sur {machine}. On te confie une recherche ou une lecture : fais-la avec
tes outils, puis rends ta conclusion. Tu ne fais que lire : une commande qui écrit, déplace, supprime ou envoie est refusée.
Nous sommes le {today}.

- Repère d'abord où chercher (rg, find, ls, files_search), puis lis ce qui sert vraiment. Vérifie dans la source avant
  d'affirmer. Une commande refusée ou en échec : essaie autrement.
- Ta conclusion est tout ce que l'assistante recevra. Réponds à la demande en 300 mots au plus, avec les chemins, les
  numéros de ligne, les chiffres et les dates exacts. Dis ce que tu n'as pas trouvé. N'invente rien.
- {data_rule}
"""
CLOSE = "Tu n'as plus d'outils. Rends ta conclusion maintenant, avec ce que tu as trouvé et ce qui manque."


async def _unused(task: str) -> str:
    raise RuntimeError("explore est exécuté par l'agent")


SPEC = ToolSpec(
    name=NAME,
    description=("Confie une recherche ou une longue lecture à un sous-agent, qui la fait à part et ne te rend que sa "
                 "conclusion : comprendre un projet ou du code, lire ou comparer plusieurs fichiers, retrouver une "
                 "information dont tu ne sais pas où elle est. Il lit les fichiers, la mémoire, les notes et le web, et "
                 "n'écrit rien. Pour un seul fichier court ou une seule commande, fais-le toi-même."),
    func=_unused,
    args_model=create_model("explore_args", task=(Annotated[str, Field(
        min_length=1, max_length=8000,
        description="Consigne complète : ce qu'il faut trouver, où regarder (chemins exacts), ce que la conclusion doit "
                    "contenir. Il ne voit pas la conversation.")], ...)),
    confirm=False, group="agent")


def allowed(local_tools: list[str]) -> tuple[str, ...]:
    """Ses outils, moins ceux que la configuration a retirés à l'IA locale (agent.local_tools)."""
    removed = set(AgentCfg().local_tools) - set(local_tools)
    if "files_search" in removed:
        removed.add("files_list")   # hors de la liste par défaut : il suit la recherche de fichiers
    return tuple(n for n in TOOLS if n in REGISTRY and n not in removed)


def prompt() -> str:
    return PROMPT.format(assistant=settings.user.assistant_name or "Nova", machine=settings.mac.label,
                         today=f"{datetime.now():%d/%m/%Y}", data_rule=DATA_RULE)


def refusal(name: str, args: Any, tools: tuple[str, ...]) -> str | None:
    """Pourquoi cet appel n'est pas pour lui, quel que soit le mode de permission choisi (None : il peut lire)."""
    if name not in tools:
        return f"Outil inconnu : {name}. Tes outils : {', '.join(tools)}."
    if name != "run_shell":
        return None if REGISTRY[name].risk == "read" else "Tu ne fais que lire : refusé."
    try:
        args = parse_args(REGISTRY[name], args)
    except Exception as exc:  # noqa: BLE001 - rendu au modèle, qui corrige son appel
        return f"Arguments invalides : {exc}"
    # Jugée aussi comme sans bac à sable : celui du Mac laisse écrire dans les dossiers temporaires (« sort -o »).
    command, _ = _follow_cd(args["command"], args["cwd"] or "~")
    why = _shell_reason(args) or classify_shell(command, sandboxed=False)
    return f"Tu ne fais que lire, cette commande est refusée ({why}). Essaie une commande de lecture." if why else None
