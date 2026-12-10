# Interface de Nova : provenance

Base : [livekit-examples/agent-starter-react](https://github.com/livekit-examples/agent-starter-react),
licence MIT (`LICENSE`, copyright LiveKit, Inc.). Il en reste surtout `components/agents-ui/`,
`hooks/agents-ui/`, `hooks/` et `components/ui/`, ainsi que la configuration du projet (Next.js,
Tailwind, ESLint, Prettier). Les composants vocaux du starter (`components/agents-ui/`, `hooks/`)
ne sont plus utilisés par le Studio.

Propre à Nova : `app/` (page, partage, manifeste), `components/studio/` (le Studio : chat,
tickets, todo, réglages), `middleware.ts`, `public/sw.js` (notifications) et `styles/`.

Le Studio n'a pas d'écran de conversation vocale : la dictée (bouton micro) passe par la
transcription Whisper du backend. Service : `com.nova.ui` sur http://127.0.0.1:8430.
