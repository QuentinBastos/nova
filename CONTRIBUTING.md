# Contribuer à Nova

Merci de ton aide. Nova est écrit et documenté en français : issues, commits, textes de l'interface et messages
d'erreur aussi.

## Avant d'ouvrir une issue

- Regarde le [Dépannage](README.md#dépannage) et les issues déjà ouvertes.
- **Aucune donnée personnelle** : ni nom, ni adresse e-mail, ni nom de machine ou de tailnet, ni adresse IP, ni
  jeton, ni extrait de tes conversations ou de tes notes. Masque-les dans les journaux que tu colles.
- Une faille de sécurité ne s'ouvre pas en issue publique : voir [SECURITY.md](SECURITY.md).
- Les échanges suivent le [code de conduite](CODE_OF_CONDUCT.md).

## Proposer un changement

1. Une branche par changement, depuis `main`.
2. Tes réglages vont dans `config.local.yaml` et `mcp.local.yaml` (ignorés par git), jamais dans `config.yaml`.
3. Un test qui verrouille le changement : `tests/` pour le backend, `e2e/tests/` pour un parcours du Studio.
4. Lance les vérifications de la CI (voir [Développer](README.md#développer)) :

   ```bash
   uv run pytest -q
   uvx ruff@0.17.7 check .
   cd livekit_app && npx tsc --noEmit -p . && npm run lint
   cd livekit_app && npx prettier --check . ../e2e/tests
   cd e2e && npx playwright test
   ```

   Pour l'appli native : `cargo test` et `cargo clippy` dans `native_app/src-tauri`, tests Kotlin dans
   `native_app/src-tauri/gen/android`.
5. Un message de commit en français qui dit ce qui change pour la personne qui utilise Nova, puis la preuve
   (« Test : … »).

## Structure

- `backend/` : API FastAPI, agent, rappels, notes, voix.
- `livekit_app/` : le Studio (Next.js), primitives d'interface dans `components/studio/ui.tsx`.
- `native_app/` : l'appli Nova Studio (Tauri : Mac, Windows, Android).
- `mcp_servers/` : outils de l'agent.
- `scripts/` : installateurs et outils d'entretien.
