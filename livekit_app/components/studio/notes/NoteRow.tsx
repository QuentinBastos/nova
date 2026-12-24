'use client';

// Une page dans une liste, comme dans Notes d'iOS : son titre, sa date et deux lignes de texte.
import { cx } from '../ui';

export type NoteStep = 'recording' | 'queued' | 'transcribing' | 'writing' | 'done' | 'error';
type RowNote = {
  title: string;
  icon: string;
  step: NoteStep;
  progress: number;
  created: number;
  updated?: number;
  excerpt: string;
};

/** « 9 h 12 » aujourd'hui, « hier », « 21 déc. », avec l'année si ce n'est pas celle-ci. */
export function noteDay(ts: number, now = new Date()): string {
  const d = new Date(ts * 1000);
  const midnight = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((midnight(now) - midnight(d)) / 86400000);
  if (days <= 0)
    return `${d.getHours()}\u00a0h${d.getMinutes() ? `\u00a0${String(d.getMinutes()).padStart(2, '0')}` : ''}`;
  if (days === 1) return 'hier';
  return d.toLocaleDateString('fr-FR', {
    day: 'numeric',
    month: 'short',
    ...(d.getFullYear() === now.getFullYear() ? {} : { year: 'numeric' }),
  });
}

/** Ce que Nova fait de la note, à la place de son texte. */
function working(n: Pick<RowNote, 'step' | 'progress'>): string {
  if (n.step === 'recording') return 'Enregistrement…';
  if (n.step === 'queued') return 'En attente de transcription…';
  if (n.step === 'transcribing')
    return `Transcription en cours…${n.progress > 0 ? ` ${Math.round(n.progress * 100)}\u00a0%` : ''}`;
  if (n.step === 'writing') return 'Rédaction en cours…';
  return '';
}

export function NoteRow({
  note,
  pages = 0,
  text,
  current = false,
  onOpen,
}: {
  note: RowNote;
  /** Nombre de sous-pages. */
  pages?: number;
  /** Passage trouvé par la recherche, au lieu du début de la page. */
  text?: string;
  current?: boolean;
  onOpen: () => void;
}) {
  const busy = working(note);
  return (
    <button
      type="button"
      onClick={onOpen}
      className={cx(
        'cell-press hover:bg-cell-hover flex w-full items-start gap-3 px-4 py-2.5 text-left transition-colors',
        current && 'bg-white/[0.1]'
      )}
    >
      <span className="min-w-0 flex-1">
        <span className="text-label text-body lg:text-subhead block truncate font-semibold">
          {note.icon ? `${note.icon} ` : ''}
          {note.title}
        </span>
        <span className="text-label-2 text-subhead lg:text-footnote mt-0.5 line-clamp-2 [overflow-wrap:anywhere]">
          <span className="text-label">{noteDay(note.updated ?? note.created)}</span>
          {'\u2002'}
          {note.step === 'error' ? (
            <span className="text-sys-red">Traitement interrompu</span>
          ) : (
            busy || text || note.excerpt
          )}
        </span>
      </span>
      {pages > 0 && (
        <span className="text-label-2 text-footnote mt-0.5 shrink-0 tabular-nums">
          {pages} page{pages > 1 ? 's' : ''}
        </span>
      )}
    </button>
  );
}
