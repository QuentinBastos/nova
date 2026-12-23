'use client';

// Recherche globale (⌘K ou Ctrl+K, et la loupe de la barre latérale) : tâches, pages de notes, conversations et
// tickets en un seul champ, sans accents ni majuscules. Flèches pour choisir, Entrée pour ouvrir.
import { useEffect, useMemo, useRef, useState } from 'react';
import { CheckCircle2, Circle, FileText, MessageSquare, Search, Ticket } from 'lucide-react';
import { httpMessage } from './http';
import { ModalDialog, cx } from './ui';
import { shortDate } from './work/api';

export type SearchHit =
  | { kind: 'todo'; id: number; title: string; done: boolean; remind_at: string; due: string }
  | { kind: 'note'; id: string; title: string; icon: string; snippet: string }
  | { kind: 'conversation'; id: string; title: string }
  | { kind: 'ticket'; number: number; title: string; status: string };

type Results = {
  todos: Omit<Extract<SearchHit, { kind: 'todo' }>, 'kind'>[];
  notes: Omit<Extract<SearchHit, { kind: 'note' }>, 'kind'>[];
  conversations: Omit<Extract<SearchHit, { kind: 'conversation' }>, 'kind'>[];
  tickets: Omit<Extract<SearchHit, { kind: 'ticket' }>, 'kind'>[];
};

const GROUPS: { key: keyof Results; label: string; kind: SearchHit['kind'] }[] = [
  { key: 'todos', label: 'Tâches', kind: 'todo' },
  { key: 'notes', label: 'Pages', kind: 'note' },
  { key: 'conversations', label: 'Conversations', kind: 'conversation' },
  { key: 'tickets', label: 'Tickets', kind: 'ticket' },
];

export function SearchPalette({
  onClose,
  onPick,
}: {
  onClose: () => void;
  onPick: (hit: SearchHit) => void;
}) {
  const [q, setQ] = useState('');
  const [res, setRes] = useState<Results | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [active, setActive] = useState(0);
  const seq = useRef(0);
  const listRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const text = q.trim();
    const mine = ++seq.current;
    if (text.length < 2) {
      setRes(null);
      setLoading(false);
      setError(null);
      return;
    }
    setLoading(true);
    const timer = window.setTimeout(async () => {
      try {
        const r = await fetch(`/backend/api/search?q=${encodeURIComponent(text)}`);
        if (!r.ok) throw new Error(httpMessage(r.status, true));
        const body = (await r.json()) as Results;
        if (mine !== seq.current) return; // réponse d'une frappe d'avant
        setRes(body);
        setError(null);
        setActive(0);
      } catch (e) {
        if (mine !== seq.current) return;
        setError((e as Error).name === 'TypeError' ? 'Nova injoignable' : (e as Error).message);
      } finally {
        if (mine === seq.current) setLoading(false);
      }
    }, 180);
    return () => window.clearTimeout(timer);
  }, [q]);

  // Liste à plat, dans l'ordre affiché : la flèche passe d'un groupe à l'autre.
  const flat = useMemo<SearchHit[]>(
    () =>
      res
        ? GROUPS.flatMap((g) =>
            (res[g.key] as Record<string, unknown>[]).map(
              (x) => ({ ...x, kind: g.kind }) as SearchHit
            )
          )
        : [],
    [res]
  );

  useEffect(() => {
    listRef.current
      ?.querySelector<HTMLElement>(`[data-hit="${active}"]`)
      ?.scrollIntoView({ block: 'nearest' });
  }, [active]);

  const pick = (hit: SearchHit | undefined) => {
    if (!hit) return;
    onClose();
    onPick(hit);
  };

  let index = -1;
  return (
    <ModalDialog labelledBy="search-title" onClose={onClose} closeLabel="Fermer la recherche">
      <h2 id="search-title" className="sr-only">
        Rechercher dans Nova
      </h2>
      <label className="bg-fill-3 focus-within:ring-sys-blue/50 flex items-center gap-2 rounded-[14px] px-3 focus-within:ring-2">
        <Search className="text-label-3 h-4 w-4 shrink-0" aria-hidden />
        <input
          autoFocus
          value={q}
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing) return;
            if (e.key === 'ArrowDown') {
              e.preventDefault();
              setActive((a) => Math.min(a + 1, Math.max(flat.length - 1, 0)));
            } else if (e.key === 'ArrowUp') {
              e.preventDefault();
              setActive((a) => Math.max(a - 1, 0));
            } else if (e.key === 'Enter') {
              e.preventDefault();
              pick(flat[active]);
            }
          }}
          placeholder="Tâches, pages, conversations, tickets…"
          aria-label="Rechercher dans Nova"
          role="combobox"
          aria-expanded={flat.length > 0}
          aria-controls="search-results"
          aria-activedescendant={flat.length ? `search-hit-${active}` : undefined}
          className="text-label placeholder:text-label-3 h-11 min-w-0 flex-1 bg-transparent text-[16px] outline-none lg:text-[14px]"
        />
      </label>
      <div
        ref={listRef}
        id="search-results"
        role="listbox"
        aria-label="Résultats"
        className="-mx-2 max-h-[55dvh] overflow-y-auto"
      >
        {q.trim().length < 2 ? (
          <p className="text-label-2 text-footnote px-2 py-3">
            Tape au moins deux lettres. Astuce : ⌘K (ou Ctrl+K) ouvre cette recherche de partout.
          </p>
        ) : error ? (
          <p className="text-sys-red text-footnote px-2 py-3">Recherche impossible : {error}</p>
        ) : res && flat.length === 0 && !loading ? (
          <p className="text-label-2 text-footnote px-2 py-3">Rien trouvé pour « {q.trim()} ».</p>
        ) : (
          GROUPS.map((g) => {
            const items = (res?.[g.key] ?? []) as Record<string, unknown>[];
            if (!items.length) return null;
            return (
              <div key={g.key} role="group" aria-label={g.label} className="py-1">
                <p className="text-label-2 text-caption px-2 py-1 font-semibold">{g.label}</p>
                {items.map((raw) => {
                  index += 1;
                  const i = index;
                  const hit = { ...raw, kind: g.kind } as SearchHit;
                  return (
                    <button
                      key={`${g.kind}-${'id' in hit ? hit.id : hit.number}`}
                      id={`search-hit-${i}`}
                      data-hit={i}
                      type="button"
                      role="option"
                      aria-selected={i === active}
                      onMouseMove={() => setActive(i)}
                      onClick={() => pick(hit)}
                      className={cx(
                        'flex w-full min-w-0 items-start gap-2.5 rounded-[10px] px-2 py-2 text-left',
                        i === active ? 'bg-fill-2' : ''
                      )}
                    >
                      <HitIcon hit={hit} />
                      <span className="min-w-0 flex-1">
                        <span
                          className={cx(
                            'text-subhead block truncate',
                            hit.kind === 'todo' && hit.done
                              ? 'text-label-3 line-through'
                              : 'text-label'
                          )}
                        >
                          {hit.kind === 'ticket' ? `#${hit.number} ` : ''}
                          {hit.title}
                        </span>
                        <HitDetail hit={hit} />
                      </span>
                    </button>
                  );
                })}
              </div>
            );
          })
        )}
      </div>
    </ModalDialog>
  );
}

function HitIcon({ hit }: { hit: SearchHit }) {
  const cls = 'text-label-3 mt-0.5 h-4 w-4 shrink-0';
  if (hit.kind === 'todo')
    return hit.done ? (
      <CheckCircle2 className={cls} aria-hidden />
    ) : (
      <Circle className={cls} aria-hidden />
    );
  if (hit.kind === 'note')
    return hit.icon ? (
      <span className="mt-0.5 w-4 shrink-0 text-center text-[13px] leading-4">{hit.icon}</span>
    ) : (
      <FileText className={cls} aria-hidden />
    );
  if (hit.kind === 'conversation') return <MessageSquare className={cls} aria-hidden />;
  return <Ticket className={cls} aria-hidden />;
}

function HitDetail({ hit }: { hit: SearchHit }) {
  const text =
    hit.kind === 'todo'
      ? shortDate(hit.remind_at || hit.due)
      : hit.kind === 'note'
        ? hit.snippet
        : hit.kind === 'ticket'
          ? hit.status
          : '';
  if (!text) return null;
  return <span className="text-label-2 text-footnote line-clamp-2 block">{text}</span>;
}
