# Interface vocale LiveKit : provenance

Base : [livekit-examples/agent-starter-react](https://github.com/livekit-examples/agent-starter-react),
licence MIT (`LICENSE`). Orbe : Speaking Orb de
[aqualang89/shipnotes-components](https://github.com/aqualang89/shipnotes-components), licence MIT
(`public/vendor/SPEAKING-ORB-LICENSE`), fichier `public/vendor/speaking-orb.js` repris sans modification.

Écarts avec le starter :

| Fichier | Changement |
|---|---|
| `components/app/jarvis-orb.tsx` | nouveau : pilote l'orbe (état de l'agent, voix, micro, sous-titres) |
| `…/audio-visualizer.tsx`, `agent-session-block.tsx`, `tile-view.tsx` | type de visuel `orb`, par défaut |
| `app/layout.tsx` | titre Jarvis, français, thème sombre forcé, script de l'orbe, sans en-tête LiveKit |
| `app/api/token/route.ts` | jeton servi en production aux seules requêtes locales (le serveur n'écoute que 127.0.0.1) |
| `components/app/welcome-view.tsx`, `view-controller.tsx`, textes des contrôles | français, sans caméra ni partage d'écran |
| `styles/globals.css` | fond plus profond, bouton principal neutre |

Chaîne : navigateur (WebRTC) → `livekit-server --dev` (127.0.0.1:7880) → `voice_agent/agent.py`
(LiveKit Agents, Silero VAD) → API compatible OpenAI de Jarvis (`/v1` : Whisper, cerveau, Kokoro).
Tout reste sur le Mac. Service : `com.jarvis.ui` sur http://127.0.0.1:8430.
