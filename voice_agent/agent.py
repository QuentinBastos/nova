"""Agent vocal Nova pour LiveKit.

LiveKit tient la conversation : micro, détection de la parole (Silero, local), fin de tour,
interruptions, lecture. Tout le reste est le backend Nova, par son API compatible OpenAI :
l'oreille (Whisper local), le cerveau (routage Mac / PC fixe / Claude Code, outils, mémoire)
et la voix (Kokoro local). Rien ne sort de la machine.

    uv run python agent.py start     # service
    uv run python agent.py dev       # développement, rechargement à chaud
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
os.environ.setdefault("LIVEKIT_URL", "ws://127.0.0.1:7880")
os.environ.setdefault("LIVEKIT_API_KEY", "devkey")
os.environ.setdefault("LIVEKIT_API_SECRET", "secret")

NOVA = os.environ.get("NOVA_OPENAI_URL", "http://127.0.0.1:8420/v1")
GREETING = os.environ.get("NOVA_GREETING", "Je t’écoute.")
log = logging.getLogger("nova.voice_agent")


def prewarm(proc: JobProcess) -> None:
    # Le modèle de détection de la parole se charge une fois par processus, pas à chaque appel.
    proc.userdata["vad"] = silero.VAD.load(min_silence_duration=0.45)


async def _prime() -> None:
    """Préchauffe le cerveau pendant le message d'accueil (voix, oreille, préfixe du prompt en cache)."""
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120)) as client:
            async with client.post(f"{NOVA}/prime", json={"greeting": GREETING}) as resp:
                log.info("Nova préchauffé en %s s", (await resp.json()).get("seconds"))
    except Exception as exc:  # noqa: BLE001
        log.warning("Préchauffage impossible : %s", exc)


async def entrypoint(ctx: JobContext) -> None:
    priming = asyncio.create_task(_prime())
    await ctx.connect()
    session_id = f"livekit-{ctx.room.name}"

    session = AgentSession(
        vad=ctx.proc.userdata["vad"],
        stt=openai.STT(model="whisper-1", language="fr", base_url=NOVA, api_key="local", use_realtime=False),
        llm=openai.LLM(model="nova-auto", base_url=NOVA, api_key="local",
                       extra_headers={"x-nova-session": session_id, "x-nova-spoken": "1"},
                       timeout=180),
        tts=openai.TTS(model="tts-1", voice="nova", base_url=NOVA, api_key="local",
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
    cli.run_app(WorkerOptions(entrypoint_fnc=entrypoint, prewarm_fnc=prewarm, host="127.0.0.1", port=0))
