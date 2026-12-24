'use client';

// Feuille du bas au téléphone, fenêtre centrée sur grand écran : la fiche d'une tâche, et toute page qui s'ouvre
// par-dessus une vue. Croix à droite, tirée vers le bas, voile, Échap ou Retour (Android) la ferment ; le clavier y
// reste, et le focus revient à ce qui l'a ouverte.
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { type LucideIcon, X } from 'lucide-react';
import { cx, openLayer, trapTab, useSheetDrag } from './ui';

// Feuilles ouvertes : une demande de validation passe devant elles (NovaStudio).
let openSheets = 0;
const watchers = new Set<() => void>();
const countSheet = (d: 1 | -1) => {
  openSheets += d;
  for (const fn of watchers) fn();
};
export const useSheetOpen = () =>
  useSyncExternalStore(
    (fn) => {
      watchers.add(fn);
      return () => watchers.delete(fn);
    },
    () => openSheets > 0,
    () => false
  );

/** `close(then)` : ferme la feuille, retire son entrée d'historique, puis lance `then` (ouvrir un ticket…). */
export type CloseSheet = (then?: () => void) => void;

export function Sheet({
  label,
  title,
  closeLabel = 'Fermer',
  closeIcon: CloseIcon = X,
  onClose,
  children,
}: {
  /** Nom de la fenêtre pour les lecteurs d'écran. */
  label: string;
  /** Titre au centre de l'en-tête (la fiche d'une tâche n'en a pas : son titre s'écrit). */
  title?: string;
  /** Quand fermer ne fait que ranger la feuille (« Réduire »). */
  closeLabel?: string;
  closeIcon?: LucideIcon;
  onClose: () => void;
  children: (close: CloseSheet) => React.ReactNode;
}) {
  const panel = useRef<HTMLDivElement | null>(null);
  const onCloseRef = useRef(onClose);
  useEffect(() => {
    onCloseRef.current = onClose;
  });
  const [token] = useState(() => `sheet-${Math.random().toString(36).slice(2)}`);
  const closing = useRef(false);
  const owns = useCallback(
    () => (window.history.state as { sheet?: string } | null)?.sheet === token,
    [token]
  );
  const close = useCallback<CloseSheet>(
    (then) => {
      if (closing.current) return;
      closing.current = true;
      // Un champ en cours d'écriture s'enregistre en perdant le focus.
      if (panel.current?.contains(document.activeElement))
        (document.activeElement as HTMLElement).blur();
      const finish = () => {
        onCloseRef.current();
        then?.();
      };
      if (!owns()) return finish();
      // La suite pose parfois sa propre entrée (une fiche, une autre vue) : elle attend que celle-ci soit partie.
      const fallback = window.setTimeout(go, 300);
      function go() {
        window.clearTimeout(fallback);
        window.removeEventListener('popstate', go);
        finish();
      }
      window.addEventListener('popstate', go);
      window.history.back();
    },
    [owns]
  );
  useEffect(() => {
    window.history.pushState({ ...(window.history.state ?? {}), sheet: token }, '');
    const onPop = () => {
      if (closing.current || owns()) return;
      closing.current = true;
      if (panel.current?.contains(document.activeElement))
        (document.activeElement as HTMLElement).blur();
      onCloseRef.current();
    };
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, [token, owns]);

  const [opener] = useState(() =>
    typeof document === 'undefined' ? null : (document.activeElement as HTMLElement | null)
  );
  useEffect(() => {
    // Un champ qui a déjà pris le focus (recherche) le garde.
    if (!panel.current?.contains(document.activeElement)) panel.current?.focus();
    const layer = openLayer();
    // Pas en capture : un champ peut garder Échap pour lui (titre modifié : le premier Échap l'annule).
    const onKey = (e: KeyboardEvent) => {
      if (!layer.top()) return;
      if (e.key === 'Escape' && !e.defaultPrevented) {
        e.preventDefault();
        close();
      }
      if (e.key === 'Tab') trapTab(e, panel.current);
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onKey);
      layer.close();
      if (opener?.isConnected && document.activeElement === document.body)
        opener.focus({ preventScroll: true });
    };
  }, [close, opener]);

  const mounted = useRef(0);
  useEffect(() => {
    countSheet(1);
    mounted.current++;
    return () => {
      countSheet(-1);
      mounted.current--;
      // Retirée par l'action choisie (un morceau lancé), sans passer par `close` : son entrée d'historique part aussi.
      // Différé : un remontage immédiat (mode strict) la garde.
      setTimeout(() => {
        // eslint-disable-next-line react-hooks/exhaustive-deps
        if (mounted.current === 0 && !closing.current && owns()) window.history.back();
      }, 0);
    };
  }, [owns]);

  const drag = useSheetDrag(panel, close);
  return (
    <div
      className="animate-fade fixed inset-0 z-50 flex items-end justify-center bg-black/60 lg:items-center"
      onClick={(e) => e.target === e.currentTarget && close()}
    >
      <div
        ref={panel}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-label={label}
        className="glass-thick settings-sheet animate-sheet-up lg:animate-rise flex max-h-[92dvh] w-full max-w-xl flex-col overflow-hidden rounded-t-[28px] outline-none lg:max-h-[80dvh] lg:rounded-[28px]"
      >
        <div {...drag} className="shrink-0 touch-none lg:touch-auto">
          <div aria-hidden className="bg-fill mx-auto mt-2 h-[5px] w-9 rounded-full lg:hidden" />
          <div
            className={cx(
              'grid grid-cols-[minmax(max-content,1fr)_minmax(0,auto)_minmax(max-content,1fr)] items-center gap-2 px-4 pt-2 lg:pt-3',
              title ? 'pb-3' : 'pb-1'
            )}
          >
            <span />
            {title ? (
              <h2 className="text-label text-headline lg:text-subhead min-w-0 truncate font-semibold">
                {title}
              </h2>
            ) : (
              <span />
            )}
            <button
              type="button"
              onClick={() => close()}
              aria-label={closeLabel}
              className="glass glass-press text-label hit-44 relative flex h-10 w-10 items-center justify-center justify-self-end rounded-full lg:h-9 lg:w-9"
            >
              <CloseIcon className="h-[18px] w-[18px]" aria-hidden />
            </button>
          </div>
        </div>
        <div
          data-sheet-body
          className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 pb-[max(env(safe-area-inset-bottom),20px)]"
        >
          {children(close)}
        </div>
      </div>
    </div>
  );
}
