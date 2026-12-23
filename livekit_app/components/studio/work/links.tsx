'use client';

// Liens entre les modules du Studio : une tâche liée à une page de notes ou à une conversation du chat (en plus du
// ticket). Les pastilles ouvrent la page ou la conversation, où qu'on soit dans le Studio (NovaStudio écoute
// « nova:goto »).
import { useEffect, useState } from 'react';
import { FileText, Link2, MessageSquare, X } from 'lucide-react';
import { GlassMenu, cx } from '../ui';
import { fold, requestTodoFocus } from './api';

export type PageLite = { id: string; title: string; icon: string; parent: string | null };

/** Ouvre une page de notes (vue Notes). */
export function gotoNote(id: string) {
  window.dispatchEvent(new CustomEvent('nova:goto', { detail: { view: 'notes', note: id } }));
}

/** Ouvre une conversation du chat. */
export function gotoConversation(id: string) {
  window.dispatchEvent(
    new CustomEvent('nova:goto', { detail: { view: 'chat', conversation: id } })
  );
}

/** Ouvre la Todo sur cette tâche (dépliée et montrée). */
export function gotoTodo(id: number) {
  requestTodoFocus(id);
  window.dispatchEvent(new CustomEvent('nova:goto', { detail: { view: 'todo' } }));
}

let cache: PageLite[] | null = null;
let loading: Promise<PageLite[]> | null = null;

async function fetchPages(): Promise<PageLite[]> {
  loading ??= fetch('/backend/api/notes')
    .then((r) => (r.ok ? r.json() : { notes: [] }))
    .then((d: { notes: PageLite[] }) => {
      cache = (d.notes ?? []).map((n) => ({
        id: n.id,
        title: n.title,
        icon: n.icon ?? '',
        parent: n.parent ?? null,
      }));
      return cache;
    })
    .catch(() => cache ?? [])
    .finally(() => {
      loading = null;
    });
  return loading;
}

/** Pages de notes (pour lier une tâche), relues à chaque ouverture du choix. */
export function usePages(active: boolean): PageLite[] {
  const [pages, setPages] = useState<PageLite[]>(cache ?? []);
  useEffect(() => {
    if (!active) return;
    let alive = true;
    void fetchPages().then((p) => alive && setPages(p));
    return () => {
      alive = false;
    };
  }, [active]);
  return pages;
}

/** Pastille cliquable d'une page ou d'une conversation liée. */
export function LinkChip({
  kind,
  label,
  icon,
  onOpen,
  className,
}: {
  kind: 'note' | 'conversation';
  label: string;
  icon?: string;
  onOpen: () => void;
  className?: string;
}) {
  const Icon = kind === 'note' ? FileText : MessageSquare;
  return (
    <button
      type="button"
      onClick={onOpen}
      title={
        kind === 'note' ? `Ouvrir la page « ${label} »` : `Ouvrir la conversation « ${label} »`
      }
      aria-label={kind === 'note' ? `Ouvrir la page ${label}` : `Ouvrir la conversation ${label}`}
      className={cx(
        'bg-fill-3 text-label-2 hover:bg-fill-2 hover:text-label text-footnote lg:text-caption hit-44 relative z-10 inline-flex h-7 max-w-[11rem] shrink-0 items-center gap-1 rounded-full px-2 transition-colors lg:h-6',
        className
      )}
    >
      {icon ? (
        <span className="leading-none">{icon}</span>
      ) : (
        <Icon className="h-3.5 w-3.5 shrink-0 lg:h-3 lg:w-3" />
      )}
      <span className="truncate">{label}</span>
    </button>
  );
}

/** Liste des pages du menu : montée à chaque ouverture (pages relues, recherche remise à zéro). */
function PageList({ onPick }: { onPick: (p: PageLite) => void }) {
  const [q, setQ] = useState('');
  const pages = usePages(true);
  const shown = pages
    .filter((p) => !q.trim() || fold(p.title).includes(fold(q.trim())))
    .slice(0, 30);
  return (
    <div className="p-1">
      <input
        autoFocus
        value={q}
        onChange={(e) => setQ(e.target.value)}
        onKeyDown={(e) => {
          // Entrée choisit la première page (sans envoyer le formulaire autour : la tâche n'est pas encore prête).
          if (e.key === 'Enter') {
            e.preventDefault();
            e.stopPropagation();
            if (shown[0]) onPick(shown[0]);
          }
        }}
        placeholder="Chercher une page"
        aria-label="Chercher une page"
        className="bg-fill-3 text-label text-callout lg:text-footnote mb-1 w-full rounded-[10px] px-2.5 py-2 outline-none"
      />
      <div className="max-h-64 overflow-y-auto">
        {shown.map((p) => (
          <button
            key={p.id}
            type="button"
            onClick={() => onPick(p)}
            className="flex w-full items-center gap-2 rounded-[10px] px-2.5 py-2 text-left hover:bg-white/[0.08]"
          >
            <span className="w-5 shrink-0 text-center">
              {p.icon || <FileText className="text-label-3 inline h-4 w-4" />}
            </span>
            <span className="text-label truncate text-[13px]">{p.title}</span>
          </button>
        ))}
        {!shown.length && (
          <p className="text-label-3 px-2.5 py-2 text-[13px]">
            {pages.length ? 'Aucune page' : 'Pas encore de page de notes'}
          </p>
        )}
      </div>
    </div>
  );
}

/** Choix d'une page à lier (pastille « Page » qui ouvre une liste avec recherche). `side="top"` dans une liste qui
 *  coupe ce qui dépasse (réglages d'une tâche). */
export function PageLinkPicker({
  value,
  onChange,
  className,
  side = 'bottom',
  align = 'start',
  empty = 'Page',
}: {
  value: PageLite | null;
  onChange: (p: PageLite | null) => void;
  className?: string;
  /** « auto » : vers le haut au téléphone (le champ est en bas), vers le bas sur grand écran (il est en haut). */
  side?: 'top' | 'bottom' | 'auto';
  align?: 'start' | 'end';
  /** Texte sans page liée. */
  empty?: string;
}) {
  return (
    <GlassMenu
      label="Lier à une page de notes"
      className="w-72"
      side={side}
      align={align}
      trigger={(isOpen, toggle) => (
        <span
          className={cx(
            'text-footnote lg:text-caption inline-flex h-9 max-w-full items-center rounded-full transition-colors lg:h-8',
            value ? 'bg-sys-blue/15 text-sys-blue' : 'text-label-2 hover:bg-fill-3',
            className
          )}
        >
          <button
            type="button"
            aria-haspopup="menu"
            aria-expanded={isOpen}
            onClick={toggle}
            className={cx(
              'inline-flex h-full min-w-0 items-center gap-1.5 pl-3',
              value ? 'pr-1' : 'pr-3'
            )}
          >
            {value?.icon ? (
              <span className="leading-none">{value.icon}</span>
            ) : (
              <Link2 className="h-3.5 w-3.5 shrink-0" />
            )}
            <span className="truncate">{value ? value.title : empty}</span>
          </button>
          {value && (
            <button
              type="button"
              onClick={() => onChange(null)}
              aria-label="Retirer la page liée"
              className="flex h-full w-8 shrink-0 items-center justify-center"
            >
              <X className="h-3.5 w-3.5 opacity-80" />
            </button>
          )}
        </span>
      )}
    >
      {(close) => (
        <PageList
          onPick={(p) => {
            onChange(p);
            close();
          }}
        />
      )}
    </GlassMenu>
  );
}
