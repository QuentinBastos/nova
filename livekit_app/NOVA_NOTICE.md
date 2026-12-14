# Interface de Nova : provenance

Base : [livekit-examples/agent-starter-react](https://github.com/livekit-examples/agent-starter-react),
licence MIT (`LICENSE`, copyright LiveKit, Inc.). Il en reste la configuration du projet (Next.js,
Tailwind, ESLint, Prettier), `components/app/` (thème) et `components/ui/sonner.tsx` (notifications
à l'écran). Les composants vocaux du starter (`components/agents-ui/`, `hooks/`) et les paquets
LiveKit du navigateur ont été retirés : le Studio ne se connecte pas à LiveKit.

Propre à Nova : `app/` (page, partage, manifeste), `components/studio/` (le Studio : chat,
tickets, todo, réglages), `middleware.ts`, `public/sw.js` (notifications) et `styles/`.

Le Studio n'a pas d'écran de conversation vocale : la dictée (bouton micro) passe par la
transcription Whisper du backend. Service : `com.nova.ui` sur http://127.0.0.1:8430.
