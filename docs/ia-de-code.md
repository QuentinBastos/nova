# IA de code : Claude Code, Codex, Antigravity, Gemini CLI

Nova confie des tâches à des agents de code en ligne de commande, garde leur session pour la reprendre, liste
leurs sessions (celles qu'il a lancées et celles ouvertes à la main sur la machine maison) et gère leur limite
d'utilisation : relance à l'heure de retour, ou relais vers une autre IA.

| IA | Commande | Mode du sélecteur | Délégation | Sessions lues dans |
|----|----------|-------------------|------------|--------------------|
| Claude Code | `claude` | `claude` | `mcp_servers/claude_delegate.py` | `<profil>/projects/<dossier>/<id>.jsonl` (profil de Nova et `~/.claude`) |
| Codex (OpenAI) | `codex` | `codex` | `mcp_servers/codex_delegate.py` | `~/.codex/sessions/**/rollout-*-<id>.jsonl` |
| Antigravity (Google) | `agy` | `antigravity` | `mcp_servers/antigravity_delegate.py` | `~/.gemini/antigravity-cli/conversation_summaries.db` |
| Gemini CLI | `gemini` | `gemini` | `mcp_servers/gemini_delegate.py` | `~/.gemini/tmp/<projet>/chats/session-*.jsonl` |

Gemini CLI n'accepte plus les comptes Google personnels : il est coupé par défaut (`gemini.enabled: false`).
Codex et Antigravity sont proposés dès que leur commande est installée (`codex.enabled`, `antigravity.enabled`).

## Où est quoi

- **`backend/ai_sessions.py`** : lecture des sessions de chaque IA (début et fin des fichiers seulement, ils
  peuvent peser des centaines de Mo), `describe()`, `find_*()`, repérage des limites (`usage_limit`,
  `codex_limit`, `antigravity_limit`, `gemini_limit`), consigne de relais (`handoff_prompt`), copie d'une session
  de Claude Code du profil de la machine vers celui de Nova (`adopt_claude`). `PROVIDERS` et `NAMES` listent les IA.
- **`backend/agent.py`** : `_run_claude`, `_run_gemini`, et `_run_cli_ai` (Codex et Antigravity, même déroulé).
  Chaque conversation garde la session dans sa méta (`claude_session` / `claude_project`, `codex_session` /
  `codex_dir`, `antigravity_session` / `antigravity_dir`, `gemini_session` / `gemini_dir`) et la reprend tant
  que le dossier ne change pas. Une limite atteinte passe par `_limit_reached` (méta `limit`, message en clair).
  `@codex`, `@antigravity`, `@claude`, `@gemini` choisissent l'IA en mode Auto.
- **`backend/main.py`** : routes `/api/ai-sessions` (liste), `/open` (conversation de Nova qui reprend une
  session), `/handoff` (consigne pour une autre IA, champ `to`), `/resume-later` (relance à l'heure de retour,
  file gardée dans `kv` sous `ai_resume_queue`, boucle `ai_resume_forever`). `_SESSION_KEY` et `_DIR_KEY` font le
  lien entre une IA et les clés de méta.
- **`backend/agent_events.py`** : schéma des événements du récit d'une IA de code dans le chat (liste de tâches,
  questions, appels d'outils, sous-agents et tâches de fond, limite, fichiers modifiés), `AgentTrace` (fusion et
  copie gardée avec la réponse, colonne `agent` des messages), `ClaudeStreamAdapter` (stream-json de Claude Code)
  et `GeminiStreamAdapter` (stream-json de Gemini CLI). Ce que chaque IA donne, et comment en brancher une autre,
  est écrit en tête du module. Gemini CLI : son texte s'écrit mot à mot dans la réponse (jetons, aussi pour la voix
  et les API Ollama et OpenAI) ; quand un appel d'outil le suit, il devient une note et la réponse du Studio
  repart de zéro (`reply_reset`), sans texte en double ; ses outils sont résumés en français, write_todos donne la liste des tâches, invoke_agent un sous-agent,
  une commande `is_background` une tâche de fond ; le contexte vient du modèle (taille selon Gemini CLI) et des
  jetons du dernier échange, relus à la fin du tour dans le fichier de la session (`gemini_last_tokens`) ; pas de
  question (ask_user est retiré en mode headless). Une question d'AskUserQuestion arrive par `nova-permission`
  (`/api/agent-permission`), attend la réponse de la carte du chat (`/api/agent-question`) et revient à Claude
  dans `updatedInput.answers` ; sans réponse à temps, Claude la pose dans sa réponse et la carte l'envoie comme
  message suivant. Interface : `AgentTrace.tsx` et `agentEvents.ts`.
- **`backend/session_info.py`** : panneau Session du Studio (`SessionPanel.tsx`), routes en lecture seule
  `/api/conversations/{id}/session` et `/api/conversations/{id}/diff` (git lancé dans le dossier de la
  conversation, sans rien y écrire).
- **`backend/router.py`** : `Mode` et l'état de chaque IA dans `/api/status` (`nodes.codex`, `nodes.antigravity`…).
- **`backend/config.py`** et `config.yaml` : sections `claude`, `codex`, `antigravity`, `gemini`.
- **Interface** : `livekit_app/components/studio/work/AiSessions.tsx` (vue « Sessions des IA », carte « limite
  atteinte » du chat, boutons « Continuer avec … »), sélecteur dans `NovaStudio.tsx` (`MODE_OPTIONS`).
- **Tests** : `tests/test_ai_sessions.py` (faux fichiers de session, fausses commandes `codex` et `agy`),
  `tests/test_agent_events.py` et `tests/test_gemini_events.py` (lignes stream-json de Claude Code et de
  Gemini CLI, tour complet), `tests/test_session_info.py` (panneau Session, diff, chemins refusés).

## Permissions

Claude Code passe par le pont de validation de Nova (`nova-permission`) : chaque action risquée est validée dans
le Studio selon le mode. Les autres n'ont pas ce pont ; leurs propres garde-fous suivent le mode de Nova :

| Mode de Nova | Codex | Antigravity |
|--------------|-------|-------------|
| Demander | `sandbox_mode="read-only"` | `--mode plan`, seules `ls` et `git status` |
| Équilibré | `sandbox_mode="workspace-write"` (projet, sans réseau) | `--mode accept-edits`, commandes de lecture (`READ_COMMANDS`) |
| Sans limite | `sandbox_mode="danger-full-access"` | `--dangerously-skip-permissions` |

Sans terminal, Antigravity refuse ce qui demanderait une validation et s'arrête : `run_antigravity` dit ce qu'il
a voulu faire (`denied_actions`).

## Ajouter une IA

1. `mcp_servers/<ia>_delegate.py` : `run_<ia>(dossier, consigne, session_id=, studio_mode=, on_event=)` qui
   renvoie `{"ok", "result", "session_id"}` (ou `"error"`, et `"limit"` si la limite est atteinte) et envoie
   `{"kind": "session" | "tool" | "text"}` pendant le travail. Pour un récit détaillé dans le chat, un
   adaptateur traduit sa sortie en événements de `backend/agent_events.py` (`{"kind": "agent", "event": …}`).
2. `backend/ai_sessions.py` : liste des sessions, `describe`, limite, branche de `handoff_prompt` ; ajouter l'IA à
   `PROVIDERS` et `NAMES`.
3. `backend/config.py` (section), `backend/router.py` (`Mode`, `nodes`), `backend/agent.py` (`_run_cli_ai` ou
   une fonction à part, `classify_cloud_intent`), `backend/main.py` (`_SESSION_KEY`, `_DIR_KEY`, `Literal`),
   `backend/memory.py` (`sessions_in_conversations`).
4. Interface : `Mode` dans `types.ts`, `MODE_OPTIONS`, `AI_PROVIDERS` et `AI_NAMES` dans `AiSessions.tsx`.
5. Tests dans `tests/test_ai_sessions.py`.
