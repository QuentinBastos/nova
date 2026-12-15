'use client';

// Raccourcis clavier du Studio (Mac surtout) et leur aide, ouverte par la touche « ? ».
// Les touches seules (« / », « ? ») ne valent que hors d'un champ de saisie ; les combinaisons
// avec ⌘ (Ctrl ailleurs) marchent partout, sauf quand une fenêtre modale est ouverte.
import { useEffect, useRef } from 'react';
import { X } from 'lucide-react';

export type ShortcutHandlers = {
  view: (index: number) => void; // 0 Aujourd'hui, 1 Chat, 2 Tickets, 3 Todo, 4 Notes
  focusComposer: () => void;
  newChat: () => void;
  search: () => void;
  help: () => void;
  newTicket: () => void;
  newTodo: () => void;
};

const isMac = () => typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform);

function isTyping(el: EventTarget | null): boolean {
  if (!(el instanceof HTMLElement)) return false;
  return el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName);
}

export function useShortcuts(h: ShortcutHandlers) {
  const ref = useRef(h);
  ref.current = h;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.isComposing) return;
      // Une fiche, une feuille ou un menu ouvert : les raccourcis se taisent.
      const modal = document.querySelector('[aria-modal="true"], [aria-modal=""], [role="menu"]');
      const mod = isMac() ? e.metaKey : e.ctrlKey;
      if (mod && !e.altKey) {
        if (modal) return;
        if (!e.shiftKey && /^[1-5]$/.test(e.key)) {
          e.preventDefault();
          ref.current.view(Number(e.key) - 1);
        } else if (!e.shiftKey && e.key.toLowerCase() === 'k') {
          e.preventDefault();
          ref.current.focusComposer();
        } else if (e.shiftKey && e.key.toLowerCase() === 'o') {
          e.preventDefault();
          ref.current.newChat();
        }
        return;
      }
      if (e.metaKey || e.ctrlKey || e.altKey || isTyping(e.target) || modal) return;
      if (e.key === '?') {
        e.preventDefault();
        ref.current.help();
      } else if (e.key === '/') {
        e.preventDefault();
        ref.current.search();
      } else if (e.key === 'n' || e.key === 'N') {
        e.preventDefault();
        ref.current.newTicket();
      } else if (e.key === 't' || e.key === 'T') {
        e.preventDefault();
        ref.current.newTodo();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);
}

function Keys({ keys }: { keys: string[] }) {
  return (
    <span className="flex shrink-0 gap-1">
      {keys.map((k) => (
        <kbd
          key={k}
          className="bg-fill-2 text-label min-w-[26px] rounded-[7px] px-1.5 py-0.5 text-center font-sans text-[13px] font-medium"
        >
          {k}
        </kbd>
      ))}
    </span>
  );
}

export function ShortcutsDialog({ onClose }: { onClose: () => void }) {
  const closeRef = useRef<HTMLButtonElement | null>(null);
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    closeRef.current?.focus();
    // Échap ferme l'aide même si le focus en est sorti (clic sur le texte de la fiche).
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.defaultPrevented) return;
      e.preventDefault();
      close.current();
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onKey);
      previous?.focus?.();
    };
  }, []);
  const cmd = isMac() ? '⌘' : 'Ctrl';
  const rows: [string, string[]][] = [
    ["Aujourd'hui", [cmd, '1']],
    ['Chat', [cmd, '2']],
    ['Tickets', [cmd, '3']],
    ['Todo', [cmd, '4']],
    ['Notes', [cmd, '5']],
    ['Écrire à Nova', [cmd, 'K']],
    ['Nouvelle conversation', [cmd, '⇧', 'O']],
    ['Rechercher un ticket', ['/']],
    ['Nouveau ticket', ['N']],
    ['Nouvelle tâche', ['T']],
    ['Menu d’une carte', ['clic droit']],
    ['Fermer une fiche ou un menu', ['Échap']],
    ['Cette aide', ['?']],
  ];
  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center sm:items-center"
      role="dialog"
      aria-modal="true"
      aria-labelledby="shortcuts-title"
      onKeyDown={(e) => {
        if (e.key === 'Escape' || e.key === '?') {
          e.preventDefault();
          e.stopPropagation();
          onClose();
        }
        if (e.key === 'Tab') {
          e.preventDefault();
          closeRef.current?.focus();
        }
      }}
    >
      <button
        type="button"
        tabIndex={-1}
        className="absolute inset-0 bg-black/50 backdrop-blur-[2px]"
        onClick={onClose}
        aria-label="Fermer"
      />
      <div className="glass-thick animate-rise relative w-full max-w-md rounded-t-[28px] p-5 pb-[max(1.25rem,env(safe-area-inset-bottom))] sm:rounded-[28px]">
        <div className="mb-3 flex items-center justify-between">
          <h2 id="shortcuts-title" className="text-title3 font-semibold">
            Raccourcis clavier
          </h2>
          <button
            ref={closeRef}
            type="button"
            onClick={onClose}
            aria-label="Fermer"
            className="bg-fill-2 text-label-2 hover:text-label focus-visible:ring-sys-blue flex h-8 w-8 items-center justify-center rounded-full outline-none focus-visible:ring-2"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
        <ul className="divide-y divide-white/[0.06]">
          {rows.map(([label, keys]) => (
            <li key={label} className="flex items-center justify-between gap-4 py-2.5">
              <span className="text-callout text-label-2">{label}</span>
              <Keys keys={keys} />
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
