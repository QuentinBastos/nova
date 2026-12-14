"""Agent vocal Nova pour LiveKit.

LiveKit tient la conversation : micro, détection de la parole (Silero, local), fin de tour,
interruptions, lecture. Tout le reste est le backend Nova, par son API compatible OpenAI :
l'oreille (Whisper local), le cerveau (routage Mac / PC fixe / Claude Code, outils, mémoire)
et la voix (Kokoro local). Le son reste sur la machine ; le texte transcrit, lui, part chez
Claude ou Gemini quand le routage les choisit.

    .venv/bin/python agent.py start     # service (uv sync --frozen d'abord ; uv run peut réécrire uv.lock)
    .venv/bin/python agent.py dev       # développement, rechargement à chaud
"""

from __future__ import annotations

import asyncio
import logging
import os

import aiohttp

from dotenv import load_dotenv
from livekit.agents import Agent, AgentSession, JobContext, JobProcess, WorkerOptions, cli
from livekit.plugins import openai, silero

load_dotenv()
log = logging.getLogger("nova.voice_agent")
os.environ.setdefault("LIVEKIT_URL", "ws://127.0.0.1:7880")


def _livekit_keys() -> None:
    """Clés du serveur LiveKit : .env, sinon ~/.nova/livekit.keys (« clé secret », écrit par l'installation, qui
    lance le serveur avec ~/.nova/livekit.yaml). Les clés publiques du mode --dev ne servent plus qu'à un
    serveur installé avant : relancer le script d'installation lui donne des clés propres à la machine."""
    if os.environ.get("LIVEKIT_API_KEY") and os.environ.get("LIVEKIT_API_SECRET"):
        return
    path = os.path.expanduser(os.environ.get("NOVA_LIVEKIT_KEYS", "~/.nova/livekit.keys"))
    try:
        with open(path, encoding="utf-8") as fh:
            key, secret = fh.read().split()[:2]
    except (OSError, ValueError):
        log.warning("Clés LiveKit absentes (%s) : clés publiques du mode --dev, relance l'installation", path)
        key, secret = "devkey", "secret"
    os.environ["LIVEKIT_API_KEY"], os.environ["LIVEKIT_API_SECRET"] = key, secret


_livekit_keys()

NOVA = os.environ.get("NOVA_OPENAI_URL", "http://127.0.0.1:8420/v1")
GREETING = os.environ.get("NOVA_GREETING", "Je t’écoute.")
# Nom de l'agent : il ne rejoint que les salles dont le jeton du client le demande (RoomConfiguration, ou
# l'API AgentDispatch). Vide : il rejoint toutes les salles du serveur (comportement d'avant).
AGENT_NAME = os.environ.get("AGENT_NAME", "").strip()


def _voice_token() -> str:
    """Jeton de l'agent vocal (~/.nova/voice_token, écrit par le backend au démarrage) : il n'ouvre que /v1/,
    et seul lui fait trancher à la voix une demande de validation (jamais une suppression ni une action externe
    critique, qui se valident dans le Studio)."""
    path = os.path.expanduser(os.environ.get("NOVA_VOICE_TOKEN_FILE", "~/.nova/voice_token"))
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip() or "local"
    except OSError:
        log.warning("Jeton de l'agent vocal absent (%s) : Nova ne le reconnaît pas comme agent vocal", path)
        return "local"


def prewarm(proc: JobProcess) -> None:
    # Le modèle de détection de la parole se charge une fois par processus, pas à chaque appel.
    proc.userdata["vad"] = silero.VAD.load(min_silence_duration=0.45)


async def _prime() -> None:
    """Préchauffe le cerveau pendant le message d'accueil (voix, oreille, préfixe du prompt en cache)."""
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120)) as client:
            async with client.post(f"{NOVA}/prime", json={"greeting": GREETING},
                                   headers={"Authorization": f"Bearer {_voice_token()}"}) as resp:
                log.info("Nova préchauffé en %s s", (await resp.json()).get("seconds"))
    except Exception as exc:  # noqa: BLE001
        log.warning("Préchauffage impossible : %s", exc)


async def entrypoint(ctx: JobContext) -> None:
    priming = asyncio.create_task(_prime())
    await ctx.connect()
    # Une conversation par appel (job de LiveKit), pas par salle : un client rejoint souvent toujours la même
    # salle, et un seul tour en mode Privé aurait sinon verrouillé sur le PC toutes les conversations vocales
    # suivantes (une conversation privée ne repart jamais vers un autre mode).
    session_id = f"livekit-{ctx.room.name[:40]}-{ctx.job.id}"
    token = _voice_token()   # relu à chaque appel : le backend le recrée s'il a été retiré

    session = AgentSession(
        vad=ctx.proc.userdata["vad"],
        stt=openai.STT(model="whisper-1", language="fr", base_url=NOVA, api_key=token, use_realtime=False),
        llm=openai.LLM(model="nova-auto", base_url=NOVA, api_key=token,
                       extra_headers={"x-nova-session": session_id, "x-nova-spoken": "1"},
                       timeout=180),
        tts=openai.TTS(model="tts-1", voice="nova", base_url=NOVA, api_key=token,
                       response_format="wav", sample_rate=24000),
        # Fin de tour 0,4 s après le silence. Pas de génération anticipée : le cerveau exécute ses outils
        # côté serveur (minuteur, note, commande), et une réponse anticipée puis annulée parce que
        # l'utilisateur reprend la parole les aurait lancés deux fois. Elle ne faisait gagner que 0,4 s.
        turn_handling={"endpointing": {"min_delay": 0.4}, "preemptive_generation": {"enabled": False}},
    )
    # Le cerveau a ses propres consignes côté Nova ; celles-ci ne servent qu'au cadre LiveKit.
    await session.start(room=ctx.room, agent=Agent(instructions="Tu es Nova. Réponds en français."))
    await session.say(GREETING, allow_interruptions=True)
    await priming


if __name__ == "__main__":
    # Le petit serveur de santé de l'agent n'écoute que la machine elle-même, sur un port libre choisi par le
    # système (rien dans Nova ne l'interroge ; 8081 par défaut pourrait être déjà pris).
    cli.run_app(WorkerOptions(entrypoint_fnc=entrypoint, prewarm_fnc=prewarm, host="127.0.0.1", port=0,
                              agent_name=AGENT_NAME))
