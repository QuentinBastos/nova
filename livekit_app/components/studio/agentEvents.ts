// Récit d'une IA de code (Claude Code, Gemini CLI) dans le chat : événements `agent_event` du backend, schéma décrit dans
// backend/agent_events.py. Un événement qui reprend le kind et l'id d'un précédent le met à jour.

export type AgentState = 'running' | 'done' | 'error' | 'stopped';

export interface AgentTodo {
  text: string;
  active_text?: string;
  status: 'pending' | 'in_progress' | 'completed';
}

export interface AgentQuestion {
  question: string;
  header?: string;
  options: { label: string; description?: string }[];
  multi_select?: boolean;
}

export type AgentEvent = { id: string } & (
  | { kind: 'todos'; items: AgentTodo[] }
  | {
      kind: 'question';
      questions?: AgentQuestion[];
      state: 'waiting' | 'answered' | 'expired';
      answers?: Record<string, string>;
    }
  | {
      kind: 'tool';
      name: string;
      category: string;
      summary: string;
      state: AgentState;
      parent?: string;
    }
  | {
      kind: 'task';
      label: string;
      task_type: 'subagent' | 'background';
      agent_type?: string;
      detail?: string;
      tool_uses?: number;
      state: AgentState;
    }
  | { kind: 'note'; text: string; truncated?: boolean }
  | { kind: 'usage_limit'; provider: string; message?: string; resets_at?: number | null }
  | { kind: 'files'; files: { path: string; action: string }[] }
  | {
      kind: 'context';
      model?: string;
      permission_mode?: string;
      used?: number;
      window?: number;
    }
);

export type ToolEvent = Extract<AgentEvent, { kind: 'tool' }>;
export type TaskEvent = Extract<AgentEvent, { kind: 'task' }>;
export type QuestionEvent = Extract<AgentEvent, { kind: 'question' }>;

const KINDS = new Set([
  'todos',
  'question',
  'tool',
  'task',
  'note',
  'usage_limit',
  'files',
  'context',
]);

/** Applique un événement reçu (inconnu ou mal formé : ignoré). */
export function applyAgentEvent(list: AgentEvent[] | undefined, raw: unknown): AgentEvent[] {
  const ev = raw as AgentEvent | null;
  const events = list ?? [];
  if (!ev || typeof ev !== 'object' || !KINDS.has(ev.kind) || typeof ev.id !== 'string')
    return events;
  const i = events.findIndex((e) => e.kind === ev.kind && e.id === ev.id);
  if (i < 0) return [...events, ev];
  const next = [...events];
  next[i] = { ...events[i], ...ev } as AgentEvent;
  return next;
}

/** Récit gardé avec un message (conversation rouverte). */
export function agentEventsOf(value: unknown): AgentEvent[] | undefined {
  if (!Array.isArray(value)) return undefined;
  const out = value.reduce<AgentEvent[]>((acc, ev) => applyAgentEvent(acc, ev), []);
  return out.length ? out : undefined;
}

export type TimelineItem =
  | { type: 'note'; id: string; text: string; truncated?: boolean }
  | { type: 'tools'; id: string; tools: ToolEvent[] }
  | { type: 'task'; id: string; task: TaskEvent; children: ToolEvent[] }
  | { type: 'question'; id: string; question: QuestionEvent }
  | { type: 'limit'; id: string; event: Extract<AgentEvent, { kind: 'usage_limit' }> };

/** Fil du récit : notes, groupes d'appels qui se suivent, tâches (avec leurs appels), questions. La liste des
 *  tâches et les fichiers modifiés s'affichent à part. La dernière note, reprise par la réponse, est retirée. */
export function timeline(events: AgentEvent[], answer: string): TimelineItem[] {
  const items: TimelineItem[] = [];
  const children = new Map<string, ToolEvent[]>();
  for (const ev of events)
    if (ev.kind === 'tool' && ev.parent)
      children.set(ev.parent, [...(children.get(ev.parent) ?? []), ev]);
  for (const ev of events) {
    if (ev.kind === 'note')
      items.push({ type: 'note', id: ev.id, text: ev.text, truncated: ev.truncated });
    else if (ev.kind === 'tool' && !ev.parent) {
      const last = items[items.length - 1];
      if (last?.type === 'tools') last.tools.push(ev);
      else items.push({ type: 'tools', id: ev.id, tools: [ev] });
    } else if (ev.kind === 'task')
      items.push({ type: 'task', id: ev.id, task: ev, children: children.get(ev.id) ?? [] });
    else if (ev.kind === 'question' && ev.questions?.length)
      items.push({ type: 'question', id: ev.id, question: ev });
    else if (ev.kind === 'usage_limit') items.push({ type: 'limit', id: ev.id, event: ev });
  }
  const final = answer.trim();
  for (let i = items.length - 1; final && i >= 0; i--) {
    const it = items[i];
    if (it.type !== 'note') continue;
    // Même règle que backend/agent_events.repeats : une note coupée est reprise si la réponse commence par elle.
    const text = it.text.trim();
    if (text && (text === final || (it.truncated && final.startsWith(text)))) items.splice(i, 1);
    break;
  }
  return items;
}

const COUNTS: Record<string, [string, string, string]> = {
  // catégorie : [verbe, singulier, pluriel]
  command: ['exécuté', 'commande', 'commandes'],
  read: ['lu', 'fichier', 'fichiers'],
  edit: ['modifié', 'fichier', 'fichiers'],
  search: ['fait', 'recherche', 'recherches'],
  web: ['ouvert', 'page', 'pages'],
  other: ['utilisé', 'outil', 'outils'],
};

/** « Exécuté 3 commandes, lu 2 fichiers » */
export function groupSummary(tools: ToolEvent[]): string {
  const counts = new Map<string, number>();
  for (const t of tools) {
    const cat = t.category in COUNTS ? t.category : 'other';
    counts.set(cat, (counts.get(cat) ?? 0) + 1);
  }
  const parts = Object.keys(COUNTS)
    .filter((cat) => counts.has(cat))
    .map((cat) => {
      const n = counts.get(cat)!;
      const [verb, one, many] = COUNTS[cat];
      return `${verb} ${n} ${n > 1 ? many : one}`;
    });
  const text = parts.join(', ');
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Texte envoyé comme message suivant quand l'IA n'attend plus la réponse en direct. */
export function answerAsMessage(answers: Record<string, string>): string {
  const lines = Object.entries(answers).map(([q, a]) => `« ${q} » : ${a}`);
  return lines.length === 1
    ? `Réponse à ta question ${lines[0]}`
    : `Réponses à tes questions :\n${lines.map((l) => `- ${l}`).join('\n')}`;
}
