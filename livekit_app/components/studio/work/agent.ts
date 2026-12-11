// Qui travaille sur un ticket, pour choisir le bon geste au lieu de proposer « Confier à Claude » partout :
// - une session lancée dans l'appli tourne : on la suit ;
// - un agent hors de l'appli (Claude Code, Gemini CLI…) vient d'agir : on montre son activité, sans doublon ;
// - une session de l'appli a fini sur une question ou une demande d'accord : on va lui répondre ;
// - une session de l'appli est terminée : on la reprend, dans la même conversation ;
// - personne : on confie le ticket à Claude.
import type { TicketActivity, TicketCard, TicketSession } from './api';

/** Une action hors de l'appli plus récente que ça : quelqu'un est probablement encore dessus. */
export const RECENT_EXTERNAL_S = 30 * 60;

export type AgentState =
  | { kind: 'live'; conversationId: string | null }
  | { kind: 'external'; activity: TicketActivity }
  | { kind: 'awaiting'; conversationId: string; session: TicketSession }
  | { kind: 'resume'; conversationId: string; session: TicketSession }
  | { kind: 'none' };

export function agentState(
  t: Pick<TicketCard, 'last_activity' | 'session' | 'status'>,
  liveConversationId: string | null,
  nowS: number = Date.now() / 1000
): AgentState {
  if (liveConversationId !== null || t.session?.state === 'running') {
    return {
      kind: 'live',
      conversationId: liveConversationId ?? t.session?.conversation_id ?? null,
    };
  }
  const a = t.last_activity;
  if (a && a.external && nowS - a.at < RECENT_EXTERNAL_S) return { kind: 'external', activity: a };
  if (t.session?.state === 'awaiting' && t.status !== 'fait') {
    return { kind: 'awaiting', conversationId: t.session.conversation_id, session: t.session };
  }
  if (t.session && t.status !== 'fait') {
    return { kind: 'resume', conversationId: t.session.conversation_id, session: t.session };
  }
  return { kind: 'none' };
}

/** « à l'instant », « il y a 4 min », « il y a 2 h », « il y a 3 j ». */
export function ago(atS: number, nowS: number = Date.now() / 1000): string {
  const d = Math.max(0, nowS - atS);
  if (d < 60) return 'à l’instant';
  if (d < 3600) return `il y a ${Math.floor(d / 60)} min`;
  if (d < 86400) return `il y a ${Math.floor(d / 3600)} h`;
  return `il y a ${Math.floor(d / 86400)} j`;
}

/** Libellé du geste principal selon l'état. */
export function agentActionLabel(state: AgentState): string {
  switch (state.kind) {
    case 'live':
      return 'Suivre Claude au travail';
    case 'external':
      return 'Voir l’activité';
    case 'awaiting':
      return 'Répondre à Claude';
    case 'resume':
      return 'Reprendre avec Claude';
    default:
      return 'Confier à Claude';
  }
}

/** Consigne envoyée dans la conversation existante pour « Reprendre avec Claude ». */
export function resumePrompt(number: number): string {
  return `@claude Reprends le ticket #${number} là où tu t'es arrêté : fais le point en deux lignes, puis continue.`;
}
