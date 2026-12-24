'use client';

// Menu des commandes, au-dessus du champ du Chat quand on écrit « / ». Le champ garde le clavier : les flèches, Entrée,
// Tab et Échap sont lues par lui (Composer), ce menu ne fait que montrer et recevoir la souris ou le doigt.
import { useEffect, useRef } from 'react';
import { Check } from 'lucide-react';
import type { MenuRow } from './commands';
import { cx } from './ui';

export const commandOptionId = (menuId: string, i: number) => `${menuId}-${i}`;

export function CommandMenu({
  id,
  rows,
  index,
  onHover,
  onPick,
}: {
  id: string;
  rows: MenuRow[];
  index: number;
  onHover: (i: number) => void;
  onPick: (row: MenuRow) => void;
}) {
  const list = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    list.current?.children[index]?.scrollIntoView({ block: 'nearest' });
  }, [index, rows]);
  return (
    <div
      ref={list}
      id={id}
      role="listbox"
      aria-label="Commandes"
      // Le champ ne perd pas le clavier quand on touche une ligne.
      onMouseDown={(e) => e.preventDefault()}
      className="glass-menu animate-rise absolute inset-x-0 bottom-full z-30 mb-2 max-h-[min(24rem,45dvh)] overflow-y-auto overscroll-contain rounded-[22px] p-1.5"
    >
      {rows.map((r, i) => (
        <div
          key={r.key}
          id={commandOptionId(id, i)}
          role="option"
          aria-selected={i === index}
          onMouseMove={() => i !== index && onHover(i)}
          onClick={() => onPick(r)}
          className={cx(
            'flex min-h-12 cursor-pointer items-center gap-3 rounded-[14px] px-3 py-1.5 lg:min-h-9 lg:py-1',
            i === index && 'bg-white/[0.1]'
          )}
        >
          <r.icon className="text-label-2 h-4 w-4 shrink-0" aria-hidden />
          <span className="min-w-0 flex-1 lg:flex lg:items-baseline lg:gap-3">
            <span className="text-label text-subhead block shrink-0 font-medium lg:w-28">
              {r.name}
            </span>
            <span className="text-label-2 text-footnote block min-w-0 lg:truncate">{r.label}</span>
          </span>
          {r.argHint && (
            <span className="text-label-3 text-footnote hidden shrink-0 lg:block">{r.argHint}</span>
          )}
          {r.checked && (
            <>
              <Check className="text-sys-blue h-4 w-4 shrink-0" aria-hidden />
              <span className="sr-only">choisi</span>
            </>
          )}
        </div>
      ))}
    </div>
  );
}
