'use client';

// Ligne d'une liste qui se balaie vers la gauche, au doigt, pour découvrir « Supprimer », comme dans iOS. À la souris,
// rien ne change : la page montre son propre bouton au survol. Au clavier et au lecteur d'écran, le bouton existe
// toujours : le focus découvre la ligne.
import { useEffect, useRef, useState } from 'react';
import { cx } from './ui';

/** Largeur découverte. */
const OPEN_PX = 96;

export function SwipeRow({
  label,
  onDelete,
  children,
  className,
}: {
  /** Nom du bouton pour les lecteurs d'écran (« Supprimer Rappeler le garage »). */
  label: string;
  onDelete: () => void;
  children: React.ReactNode;
  /** Forme de la ligne (coins arrondis). */
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement | null>(null);
  const row = useRef<HTMLDivElement | null>(null);
  const button = useRef<HTMLButtonElement | null>(null);
  const start = useRef<{ x: number; y: number; from: number; on: boolean } | null>(null);
  // Le toucher qui finit un balayage n'est pas un appui sur la ligne.
  const swiped = useRef(false);

  const move = (x: number, animated: boolean) => {
    const el = row.current;
    if (!el) return;
    el.style.transition = animated ? 'transform 220ms cubic-bezier(.32,.72,0,1)' : 'none';
    el.style.transform = x ? `translate3d(${x}px,0,0)` : '';
  };
  useEffect(() => move(open ? -OPEN_PX : 0, true), [open]);
  // Un toucher ailleurs referme la ligne.
  useEffect(() => {
    if (!open) return;
    const away = (e: PointerEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('pointerdown', away);
    return () => document.removeEventListener('pointerdown', away);
  }, [open]);

  const end = () => {
    const s = start.current;
    start.current = null;
    if (!s?.on) return;
    const at = new DOMMatrixReadOnly(getComputedStyle(row.current!).transform).m41;
    const next = at < -OPEN_PX / 2;
    if (next === open) move(next ? -OPEN_PX : 0, true);
    setOpen(next);
  };

  return (
    <div
      ref={root}
      className={cx('relative overflow-hidden', className)}
      // « clip » : le focus posé sur le bouton caché ferait défiler la ligne avec « hidden » seul.
      style={{ overflow: 'clip' }}
    >
      <div
        ref={row}
        onTouchStart={(e) => {
          const t = e.touches[0];
          swiped.current = false;
          start.current = { x: t.clientX, y: t.clientY, from: open ? -OPEN_PX : 0, on: false };
        }}
        onTouchMove={(e) => {
          const s = start.current;
          if (!s) return;
          const dx = e.touches[0].clientX - s.x;
          const dy = e.touches[0].clientY - s.y;
          if (!s.on) {
            // Mouvement surtout vertical : c'est un défilement, la ligne n'y touche plus.
            if (Math.abs(dy) > 8 && Math.abs(dy) >= Math.abs(dx)) start.current = null;
            if (Math.abs(dx) < 8 || Math.abs(dx) <= Math.abs(dy)) return;
            s.on = true;
            swiped.current = true;
          }
          const x = Math.min(0, s.from + dx);
          // Au-delà du bouton, la ligne résiste.
          move(x < -OPEN_PX ? -OPEN_PX + (x + OPEN_PX) / 4 : x, false);
        }}
        onTouchEnd={end}
        onTouchCancel={end}
        onClickCapture={(e) => {
          if (button.current?.contains(e.target as Node) || (!swiped.current && !open)) return;
          e.preventDefault();
          e.stopPropagation();
          if (!swiped.current) setOpen(false);
          swiped.current = false;
        }}
        className="relative touch-pan-y"
      >
        {children}
        {/* Après la ligne : la tâche se lit et s'atteint d'abord, l'action qui l'efface ensuite. Collé à son bord droit,
            il avance avec elle ; son rouge continue au-delà, pour quand la ligne résiste. */}
        <button
          ref={button}
          type="button"
          aria-label={label}
          onClick={onDelete}
          onFocus={(e) => e.currentTarget.matches(':focus-visible') && setOpen(true)}
          onBlur={() => setOpen(false)}
          style={{ width: OPEN_PX }}
          className="text-subhead absolute inset-y-0 left-full hidden bg-[#d70015] font-semibold text-white after:absolute after:inset-y-0 after:left-full after:w-40 after:bg-[#d70015] [@media(any-pointer:coarse)]:block"
        >
          Supprimer
        </button>
      </div>
    </div>
  );
}
