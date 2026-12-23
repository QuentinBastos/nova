'use client';

// Sessions « Confier à Claude » d'un ticket, dans sa fiche : en cours (étape en direct, durée),
// finie, en attente de ta réponse, échouée. Un tap ouvre la conversation. L'état en direct vient des événements « activity »
// (passés par `live`), la liste du backend (/api/tickets/{n}/sessions) est relue à chaque bascule.
import { useEffect, useState } from 'react';
import {
  CheckCircle2,
  ChevronRight,
  CircleSlash,
  MessageCircleQuestionMark,
  XCircle,
} from 'lucide-react';
import type { Activity } from '../ActivityBar';
import { cx } from '../ui';

export type ClaudeSession = {
  conversation_id: string;
  title: string;
  started_at: number;
  ended_at: number | null;
  state: 'running' | 'done' | 'awaiting' | 'failed' | 'cancelled' | 'interrupted';
  label: string | null;
  excerpt: string | null;
  /** Dépôt du ticket au moment où la session est partie (« propriétaire/dépôt »). */
  repo?: string | null;
};

const STATE: Record<Exclude<ClaudeSession['state'], 'running'>, { label: string; tone: string }> = {
  done: { label: 'Terminée', tone: 'text-sys-green' },
  // Finie sur une question ou une demande d'accord : la réponse est à donner dans la conversation.
  awaiting: { label: 'Attend ta réponse', tone: 'text-sys-orange' },
  failed: { label: 'Échouée', tone: 'text-sys-red' },
  cancelled: { label: 'Arrêtée', tone: 'text-label-2' },
  interrupted: { label: 'Interrompue', tone: 'text-label-2' },
};

function since(ts: number, now: number): string {
  const s = Math.max(0, Math.round(now / 1000 - ts));
  if (s < 60) return "à l'instant";
  const m = Math.floor(s / 60);
  if (m < 60) return `depuis ${m} min`;
  const h = Math.floor(m / 60);
  return `depuis ${h} h ${String(m % 60).padStart(2, '0')}`;
}

function when(ts: number): string {
  const d = new Date(ts * 1000);
  const today = new Date();
  const sameDay = d.toDateString() === today.toDateString();
  return sameDay
    ? `à ${d.toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' })}`
    : `le ${d.toLocaleString('fr-FR', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })}`;
}

function Dots() {
  return (
    <span aria-hidden className="flex h-5 w-5 shrink-0 items-center justify-center gap-[3px]">
      {[0, 200, 400].map((delay) => (
        <span
          key={delay}
          className="bg-sys-blue h-1.5 w-1.5 animate-pulse rounded-full motion-reduce:animate-none"
          style={{ animationDelay: `${delay}ms` }}
        />
      ))}
    </span>
  );
}

/** Liste des sessions d'un ticket (rien tant qu'il n'y en a pas). */
export function useClaudeSessions(
  number: number,
  live: Activity[],
  /** Change quand la fiche se charge : une liste ratée en même temps qu'elle est relue. */
  loaded = true
): ClaudeSession[] {
  const [sessions, setSessions] = useState<ClaudeSession[]>([]);
  // Relu quand une session démarre ou finit (ensemble des conversations actives du ticket).
  const liveKey = live
    .map((a) => a.conversation_id)
    .sort()
    .join(',');
  useEffect(() => {
    let gone = false;
    void fetch(`/backend/api/tickets/${number}/sessions`)
      .then((r) => (r.ok ? r.json() : null))
      .then((list: ClaudeSession[] | null) => {
        if (!gone && Array.isArray(list)) setSessions(list);
      })
      .catch(() => undefined);
    return () => {
      gone = true;
    };
  }, [number, liveKey, loaded]);
  return sessions;
}

/** Sessions du ticket du même numéro dans un autre dépôt (réglage changé depuis) : rubrique « Autres dépôts ». */
export function useElsewhereSessions(number: number, loaded = true): ClaudeSession[] {
  const [sessions, setSessions] = useState<ClaudeSession[]>([]);
  useEffect(() => {
    let gone = false;
    setSessions([]);
    void fetch(`/backend/api/tickets/${number}/sessions?elsewhere=true`)
      .then((r) => (r.ok ? r.json() : null))
      .then((list: ClaudeSession[] | null) => {
        if (!gone && Array.isArray(list)) setSessions(list);
      })
      .catch(() => undefined);
    return () => {
      gone = true;
    };
  }, [number, loaded]);
  return sessions;
}

export function ClaudeSessionList({
  sessions,
  live,
  onOpen,
  onStop,
  showRepo = false,
}: {
  sessions: ClaudeSession[];
  live: Activity[];
  onOpen: (cid: string) => void;
  /** Arrête une session en cours (seul moyen une fois la connexion qui l'a lancée perdue). */
  onStop?: (cid: string) => void;
  /** Dit le dépôt de chaque session (rubrique « Autres dépôts »). */
  showRepo?: boolean;
}) {
  const [now, setNow] = useState(() => Date.now());
  const running = live.length > 0;
  useEffect(() => {
    if (!running) return;
    const t = window.setInterval(() => setNow(Date.now()), 15000);
    return () => window.clearInterval(t);
  }, [running]);

  return (
    <ul className="cell rounded-card overflow-hidden">
      {sessions.map((s, i) => {
        const act = live.find((a) => a.conversation_id === s.conversation_id);
        const isRunning = Boolean(act) || s.state === 'running';
        const meta = isRunning ? null : STATE[s.state as keyof typeof STATE];
        const said = isRunning ? (act?.label ?? s.label) : s.excerpt;
        const detail = showRepo && s.repo ? [s.repo, said].filter(Boolean).join(' · ') : said;
        const status = isRunning
          ? `En cours, ${since(act?.since ?? s.started_at, now)}`
          : `${meta?.label} ${when(s.ended_at ?? s.started_at)}`;
        return (
          <li key={s.conversation_id} className="relative flex items-stretch">
            {i > 0 && (
              <span aria-hidden className="bg-separator absolute top-0 right-0 left-12 h-px" />
            )}
            <button
              type="button"
              onClick={() => onOpen(s.conversation_id)}
              aria-label={`Ouvrir la conversation : ${status}${detail ? `. ${detail}` : ''}`}
              className="hover:bg-cell-hover active:bg-cell-2 flex min-h-11 min-w-0 flex-1 items-start gap-3 px-4 py-2.5 text-left transition-colors"
            >
              <span className="mt-0.5">
                {isRunning ? (
                  <Dots />
                ) : s.state === 'done' ? (
                  <CheckCircle2 className="text-sys-green h-5 w-5 lg:h-4 lg:w-4" aria-hidden />
                ) : s.state === 'awaiting' ? (
                  <MessageCircleQuestionMark
                    className="text-sys-orange h-5 w-5 lg:h-4 lg:w-4"
                    aria-hidden
                  />
                ) : s.state === 'failed' ? (
                  <XCircle className="text-sys-red h-5 w-5 lg:h-4 lg:w-4" aria-hidden />
                ) : (
                  <CircleSlash className="text-label-3 h-5 w-5 lg:h-4 lg:w-4" aria-hidden />
                )}
              </span>
              <span className="min-w-0 flex-1">
                <span
                  className={cx(
                    'text-body lg:text-subhead block font-medium',
                    isRunning ? 'text-sys-blue' : meta?.tone
                  )}
                >
                  {status}
                </span>
                {detail && (
                  <span className="text-footnote text-label-2 mt-0.5 line-clamp-2 block [overflow-wrap:anywhere]">
                    {detail}
                  </span>
                )}
              </span>
              {!(isRunning && onStop) && (
                <ChevronRight className="text-label-3 mt-0.5 h-4 w-4 shrink-0" aria-hidden />
              )}
            </button>
            {isRunning && onStop && (
              <button
                type="button"
                onClick={() => onStop(s.conversation_id)}
                className="text-sys-red text-subhead hover:bg-cell-hover shrink-0 px-4 font-semibold transition-colors"
              >
                Arrêter
              </button>
            )}
          </li>
        );
      })}
    </ul>
  );
}
