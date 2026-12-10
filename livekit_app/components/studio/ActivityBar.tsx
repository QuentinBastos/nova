'use client';

import { useEffect, useState } from 'react';
import { ShieldAlert } from 'lucide-react';
import { cx } from './ui';

// Barre d'état au-dessus du champ de saisie : quel cerveau travaille, sur quelle étape, depuis quand.
// Alimentée par les événements « activity » du backend (diffusés à toutes les fenêtres, machine maison et téléphone).

export type Activity = {
  conversation_id: string;
  active?: boolean;
  since?: number;
  engine?: string;
  label?: string;
  stage?: string;
  /** Conversation lancée depuis ce ticket (« Confier à Claude »). */
  ticket?: number | null;
};

function elapsed(since?: number): string {
  if (!since) return '';
  const s = Math.max(0, Math.round(Date.now() / 1000 - since));
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, '0')}`;
}

/** Trois points bleus dont l'opacité varie doucement, décalés : « en cours », sans halo. */
function WorkingDots() {
  return (
    <span aria-hidden className="flex shrink-0 items-center gap-[3px]">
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

export function ActivityBar({
  activity,
  waitingConfirm,
}: {
  activity?: Activity;
  waitingConfirm: boolean;
}) {
  const [, tick] = useState(0);
  useEffect(() => {
    if (!activity) return;
    const t = setInterval(() => tick((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, [activity]);

  if (!activity && !waitingConfirm) return null;
  const waiting = waitingConfirm || activity?.label?.includes('attend');

  return (
    <div
      className={cx(
        'glass animate-rise text-footnote lg:text-caption mb-2 flex min-h-9 items-center gap-2.5 rounded-full py-1.5 pr-3.5 pl-3',
        waiting ? 'text-sys-orange' : 'text-label-2'
      )}
    >
      {waiting ? <ShieldAlert className="text-sys-orange h-4 w-4 shrink-0" /> : <WorkingDots />}
      {activity?.engine && (
        <span className="bg-fill-2 text-label text-caption shrink-0 rounded-full px-2 py-0.5 font-medium">
          {activity.engine}
        </span>
      )}
      <span className="min-w-0 flex-1 truncate">
        {waitingConfirm
          ? 'Attend ta validation (bandeau ci-dessus)'
          : activity?.label || 'Nova travaille'}
      </span>
      {activity?.since && (
        <span className="text-label-2 shrink-0 tabular-nums">{elapsed(activity.since)}</span>
      )}
    </div>
  );
}
