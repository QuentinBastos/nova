'use client';

// Briques des pages de Réglages, façon iOS : un groupe titré, des lignes « libellé, valeur », des lignes d'action.
import { ChevronRight, Loader2 } from 'lucide-react';
import { SectionHeader, cx } from './ui';

export type Tone = 'dim' | 'ok' | 'warn' | 'bad';
const TONE: Record<Tone, string> = {
  dim: 'text-label-2',
  ok: 'text-label-2',
  warn: 'text-sys-orange',
  bad: 'text-sys-red',
};
const ROW =
  'text-body lg:text-subhead flex min-h-11 w-full items-center gap-3 px-4 py-2 lg:min-h-10';

export function Group({
  title,
  note,
  children,
  label,
  clip = true,
}: {
  title?: string;
  /** Explication sous le groupe. */
  note?: React.ReactNode;
  /** Nom du groupe pour les lecteurs d'écran, s'il n'a pas de titre. */
  label?: string;
  /** Faux si un menu s'ouvre depuis une ligne : la carte le couperait. */
  clip?: boolean;
  children: React.ReactNode;
}) {
  return (
    <div role="group" aria-label={title ?? label}>
      {title && <SectionHeader>{title}</SectionHeader>}
      <div className={cx('cell rounded-card divide-inset', clip && 'overflow-hidden')}>
        {children}
      </div>
      {note && <p className="text-label-2 text-footnote mt-2 px-4">{note}</p>}
    </div>
  );
}

function Value({ value, tone = 'dim' }: { value?: React.ReactNode; tone?: Tone }) {
  if (value === undefined || value === null || value === '') return null;
  return (
    <span className={cx('min-w-0 text-right [overflow-wrap:anywhere]', TONE[tone])}>{value}</span>
  );
}

/** Ligne à lire : libellé à gauche, valeur à droite. */
export function InfoRow({
  label,
  value,
  tone,
}: {
  label: React.ReactNode;
  value?: React.ReactNode;
  tone?: Tone;
}) {
  return (
    <div className={ROW}>
      <span className="text-label min-w-0 flex-1">{label}</span>
      <Value value={value} tone={tone} />
    </div>
  );
}

/** Ligne qui ouvre quelque chose : chevron à droite (il pivote si elle se déplie sur place). */
export function OpenRow({
  label,
  value,
  tone,
  onClick,
  expanded,
  disabled,
}: {
  label: React.ReactNode;
  value?: React.ReactNode;
  tone?: Tone;
  onClick: () => void;
  expanded?: boolean;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-expanded={expanded}
      disabled={disabled}
      className={cx(ROW, 'hover:bg-cell-hover text-left transition-colors disabled:opacity-60')}
    >
      <span className="text-label min-w-0 flex-1 [overflow-wrap:anywhere]">{label}</span>
      <Value value={value} tone={tone} />
      <ChevronRight
        className={cx(
          'text-label-4 h-4 w-4 shrink-0 transition-transform',
          expanded && 'rotate-90'
        )}
        aria-hidden
      />
    </button>
  );
}

/** Ligne d'action, en bleu (en rouge si elle retire quelque chose). */
export function ActionRow({
  label,
  value,
  onClick,
  busy = false,
  disabled = false,
  danger = false,
}: {
  label: string;
  /** Précision à droite, en gris (« 18 Go »). */
  value?: string;
  onClick: () => void;
  busy?: boolean;
  disabled?: boolean;
  danger?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled || busy}
      className={cx(
        ROW,
        'hover:bg-cell-hover text-left transition-colors disabled:opacity-50',
        danger ? 'text-sys-red' : 'text-sys-blue'
      )}
    >
      <span className="flex-1">{label}</span>
      {value && !busy && <span className="text-label-2 tabular-nums">{value}</span>}
      {busy && <Loader2 className="h-4 w-4 animate-spin" aria-hidden />}
    </button>
  );
}

/** Page dont le contenu n'est pas encore lu, illisible, ou vide (`note`) : jamais un écran sans rien. */
export function Waiting({ error, note }: { error?: string; note?: string }) {
  return (
    <p
      role="status"
      className={cx(
        'cell rounded-card text-subhead px-4 py-3.5',
        error ? 'text-sys-red' : 'text-label-2'
      )}
    >
      {error || note || 'Lecture…'}
    </p>
  );
}
