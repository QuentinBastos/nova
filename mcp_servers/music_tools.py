"""Musique à la voix : Spotify (backend/spotify.py), sur l'appareil Spotify ouvert (le téléphone en général)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field

from backend import spotify
from mcp_servers.registry import tool

GROUP = "music"


@tool(group=GROUP, risk="write_local")
async def music(
    action: Annotated[Literal["play", "pause", "next", "previous", "volume", "now_playing"],
                      Field(description="play : lancer (query) ou reprendre (query vide) ; pause ; next / previous : "
                                        "morceau suivant / précédent ; volume ; now_playing : ce qui joue")],
    query: Annotated[str, Field(description="Pour play : artiste, morceau, album ou playlist tel que dit "
                                            "(« Zutomayo », « Bohemian Rhapsody »), vide pour reprendre")] = "",
    kind: Annotated[Literal["auto", "artist", "track", "album", "playlist"],
                    Field(description="Ce que désigne query ; auto devine (artiste si le nom correspond)")] = "auto",
    volume: Annotated[int | None, Field(description="Pour volume : 0 à 100", ge=0, le=100)] = None,
) -> dict[str, Any]:
    """Spotify de l'utilisateur : lancer un artiste, un morceau, un album ou une playlist, mettre en pause,
    reprendre, passer au suivant ou au précédent, régler le volume, dire ce qui joue. Joue sur l'appareil Spotify
    ouvert (son téléphone). Réponds ensuite en une phrase courte (le champ « said »)."""
    try:
        if action == "play":
            return await spotify.play(query, kind)
        return await spotify.control(action, volume)
    except spotify.SpotifyError as exc:
        return {"ok": False, "error": str(exc)}
