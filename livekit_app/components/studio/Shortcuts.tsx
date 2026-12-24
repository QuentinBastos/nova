'use client';

// Raccourcis clavier du Studio (Mac surtout) et leur aide, ouverte par la touche « ? ».
// Les touches seules (« / », « ? ») ne valent que hors d'un champ de saisie ; les combinaisons
// avec ⌘ (Ctrl ailleurs) marchent partout, sauf quand une fenêtre modale est ouverte.
import { useEffect, useRef } from 'react';
import { type CloseSheet, Sheet } from './Sheet';
import { COMMANDS } from './commands';
import { SectionHeader } from './ui';

export type ShortcutHandlers = {
  /** Rang de la vue dans la barre latérale (les Tickets n'y sont que si un dépôt est configuré). */
  view: (index: number) => void;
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

function Rows({ tickets, close }: { tickets: boolean; close: CloseSheet }) {
  useEffect(() => {
    // « ? » ouvre l'aide, et la referme.
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== '?' || e.defaultPrevented) return;
      e.preventDefault();
      close();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [close]);
  const cmd = isMac() ? '⌘' : 'Ctrl';
  const views = [
    "Aujourd'hui",
    'Chat',
    ...(tickets ? ['Tickets'] : []),
    'Todo',
    'Notes',
    ...(tickets ? [] : ['Sessions des IA']),
  ];
  const rows: [string, string[]][] = [
    ...views.map((v, i): [string, string[]] => [v, [cmd, String(i + 1)]]),
    ['Rechercher partout', [cmd, 'K']],
    ['Nouvelle conversation', [cmd, '⇧', 'O']],
    ...(tickets
      ? ([
          ['Rechercher un ticket', ['/']],
          ['Nouveau ticket', ['N']],
        ] as [string, string[]][])
      : []),
    ['Nouvelle tâche', ['T']],
    ['Menu d’une carte', ['clic droit']],
    ['Fermer une fiche ou un menu', ['Échap']],
    ['Cette aide', ['?']],
  ];
  return (
    <>
      {/* Atteinte par Tab : les flèches font défiler la feuille quand la fenêtre est basse. */}
      <ul
        tabIndex={0}
        aria-label="Raccourcis"
        className="cell rounded-card divide-inset overflow-hidden"
      >
        {rows.map(([label, keys]) => (
          <li
            key={label}
            className="flex min-h-11 items-center justify-between gap-4 px-4 py-2 lg:min-h-9 lg:py-1"
          >
            <span className="text-label text-body lg:text-subhead">{label}</span>
            <Keys keys={keys} />
          </li>
        ))}
      </ul>
      <SectionHeader>Dans le Chat</SectionHeader>
      <ul aria-label="Commandes du Chat" className="cell rounded-card divide-inset overflow-hidden">
        {COMMANDS.map((c) => (
          <li key={c.id} className="flex min-h-11 items-center gap-4 px-4 py-2 lg:min-h-9 lg:py-1">
            <span className="text-label text-body lg:text-subhead w-28 shrink-0 font-medium">
              /{c.id}
            </span>
            <span className="text-label-2 text-footnote min-w-0 flex-1">{c.label}</span>
          </li>
        ))}
      </ul>
    </>
  );
}

export function ShortcutsDialog({ tickets, onClose }: { tickets: boolean; onClose: () => void }) {
  return (
    <Sheet label="Raccourcis clavier" title="Raccourcis clavier" onClose={onClose}>
      {(close) => <Rows tickets={tickets} close={close} />}
    </Sheet>
  );
}
