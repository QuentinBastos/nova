'use client';

// Réglages : ce que la machine maison sait faire sur son système (et pourquoi une fonction est
// désactivée), les appareils appairés, le guide de l'IA locale, et l'assistant de configuration.
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Check,
  ChevronLeft,
  ChevronRight,
  type LucideIcon,
  Minus,
  Monitor,
  RotateCcw,
  X,
} from 'lucide-react';
import { httpMessage } from './http';
import { cx, openLayer, trapTab } from './ui';

export interface Capability {
  available: boolean;
  detail: string;
}

export interface SystemInfo {
  os: 'macos' | 'linux' | 'windows';
  os_label: string;
  notifications: Capability;
  services: Capability & { manager: string | null; installed: Record<string, boolean> };
  shell_sandbox: Capability & { tool: string | null };
  memory: Capability;
  wake: Capability;
  sleep: Capability;
  spotlight: Capability;
}

const ROWS: { key: keyof SystemInfo; label: string; off: string }[] = [
  {
    key: 'notifications',
    label: 'Notifications sur la machine',
    off: 'Rappels seulement dans le Studio et sur le téléphone',
  },
  { key: 'services', label: 'Interrupteurs des services', off: 'Services à démarrer à la main' },
  {
    key: 'shell_sandbox',
    label: 'Bac à sable du shell',
    off: 'Commandes de lecture sans bac à sable',
  },
  { key: 'memory', label: 'Relevé de la mémoire', off: 'Panneau Mémoire masqué' },
  { key: 'wake', label: 'Réveil du PC à GPU', off: 'Réveil indisponible' },
  { key: 'sleep', label: 'Mise en veille du PC à GPU', off: 'Veille indisponible' },
];

export function useSystemInfo(open: boolean) {
  const [info, setInfo] = useState<SystemInfo | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(async () => {
    try {
      const r = await fetch('/backend/api/system', { cache: 'no-store' });
      if (!r.ok) throw new Error(httpMessage(r.status));
      setInfo((await r.json()) as SystemInfo);
      setError(null);
    } catch (e) {
      setError(e instanceof TypeError ? 'vérifie la connexion (Tailscale)' : (e as Error).message);
    }
  }, []);
  useEffect(() => {
    if (open) void load();
  }, [open, load]);
  return { info, error, reload: load };
}

export function SystemSection({ info }: { info: SystemInfo }) {
  return (
    <ul className="cell rounded-card divide-inset overflow-hidden [--sep-inset:48px]">
      {ROWS.map(({ key, label, off }) => {
        const cap = info[key] as Capability;
        const detail =
          key === 'services' && cap.available
            ? `${info.services.manager}`
            : key === 'shell_sandbox' && cap.available
              ? `${info.shell_sandbox.tool} (commandes de lecture enfermées)`
              : cap.detail;
        return (
          <li key={key} className="flex items-start gap-3 px-4 py-3">
            <span
              className={cx(
                'mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full',
                cap.available ? 'bg-sys-green/20 text-sys-green' : 'bg-fill-2 text-label-3'
              )}
              aria-hidden
            >
              {cap.available ? <Check className="h-3 w-3" /> : <Minus className="h-3 w-3" />}
            </span>
            <div className="min-w-0 flex-1">
              <p className="text-label text-subhead">
                {label}
                <span className="sr-only">{cap.available ? ' : disponible' : ' : désactivé'}</span>
              </p>
              <p className="text-label-2 text-footnote break-words">
                {cap.available
                  ? detail
                  : `${off}. ${detail.charAt(0).toUpperCase()}${detail.slice(1)}`}
              </p>
            </div>
          </li>
        );
      })}
    </ul>
  );
}

/** Page des Réglages : une ligne de la liste (icône sur pastille de couleur, comme iOS), et ce qu'elle ouvre. */
export type SettingsPage = {
  id: string;
  label: string;
  /** Titre de la page ouverte, s'il est plus court que le libellé de la liste (comme iOS). */
  title?: string;
  icon: LucideIcon;
  /** Couleur de la pastille (classe Tailwind, ex. bg-sys-blue). */
  tint: string;
  render: React.ReactNode;
};

/**
 * Réglages façon iOS : une courte liste de rubriques groupées ; chacune s'ouvre seule, avec « ‹ Réglages » pour
 * revenir. `groups` : les rubriques par groupe ; « Cette machine » et « Relancer l'assistant » s'ajoutent à la fin.
 * `page` : la rubrique ouverte (null : la liste), réglée de l'extérieur pour les liens (?settings=maintenance).
 */
export function SettingsSheet({
  open,
  onClose,
  groups,
  page,
  onPage,
}: {
  open: boolean;
  onClose: () => void;
  groups: SettingsPage[][];
  page: string | null;
  onPage: (id: string | null) => void;
}) {
  const { info, error } = useSystemInfo(open);
  const closeRef = useRef<HTMLButtonElement | null>(null);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const dialogRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const prev = document.activeElement as HTMLElement | null;
    closeRef.current?.focus();
    // Une fenêtre de choix ouverte par-dessus (mise à jour, dictée en cours) garde Échap pour elle.
    const layer = openLayer();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && layer.top()) {
        e.stopPropagation();
        onClose();
      }
      // Fenêtre modale : le clavier reste dedans (il passait à la recherche et aux conversations derrière).
      if (e.key === 'Tab' && layer.top()) trapTab(e, dialogRef.current);
    };
    window.addEventListener('keydown', onKey, true);
    return () => {
      window.removeEventListener('keydown', onKey, true);
      layer.close();
      prev?.focus?.();
    };
  }, [open, onClose]);
  // Nouvelle page : en haut.
  useEffect(() => {
    scrollRef.current?.scrollTo({ top: 0 });
  }, [page]);

  if (!open) return null;

  const system: SettingsPage = {
    id: 'system',
    label: info ? `Cette machine · ${info.os_label}` : 'Cette machine',
    title: 'Cette machine',
    icon: Monitor,
    tint: 'bg-sys-gray',
    render: info ? (
      <section>
        <SystemSection info={info} />
      </section>
    ) : (
      <p className="cell rounded-card text-label-2 text-subhead px-4 py-3.5">
        {error ? `Lecture impossible : ${error}` : 'Lecture…'}
      </p>
    ),
  };
  const all = [...groups.flat(), system];
  const current = page ? all.find((p) => p.id === page) : undefined;

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-black/60 lg:items-center"
      onClick={(e) => e.target === e.currentTarget && onClose()}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="settings-title"
        className="glass-thick settings-sheet flex max-h-[92dvh] min-h-[50dvh] w-full max-w-xl flex-col overflow-hidden rounded-t-[28px] lg:max-h-[80dvh] lg:rounded-[28px]"
      >
        <div className="relative flex h-12 shrink-0 items-center px-3">
          {current ? (
            <button
              type="button"
              onClick={() => onPage(null)}
              className="text-sys-blue text-body hit-44 relative z-10 flex items-center gap-0.5 pr-2"
            >
              <ChevronLeft className="h-5 w-5" />
              {/* Au téléphone, le chevron seul (comme iOS quand la place manque) : le titre garde la sienne. */}
              <span className="max-sm:sr-only">Réglages</span>
            </button>
          ) : null}
          {/* Marge de chaque côté plus large que le bouton retour (chevron seul au téléphone, « ‹ Réglages » de
              ~110 px ailleurs) : un titre long se coupe avant lui. */}
          <h2
            id="settings-title"
            className="text-label text-headline pointer-events-none absolute inset-x-0 truncate px-14 text-center font-semibold sm:px-[7.5rem]"
          >
            {current ? (current.title ?? current.label) : 'Réglages'}
          </h2>
          <button
            ref={closeRef}
            type="button"
            onClick={onClose}
            aria-label="Fermer les réglages"
            className="bg-fill-2 text-label-2 hit-44 relative z-10 ml-auto flex h-7 w-7 items-center justify-center rounded-full"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
        <div
          ref={scrollRef}
          className="overflow-y-auto px-4 pt-1 pb-[max(env(safe-area-inset-bottom),20px)]"
        >
          {current ? (
            <div className="settings-page space-y-6">{current.render}</div>
          ) : (
            <div className="space-y-5">
              {[...groups, [system]].map((group, gi) => (
                <ul key={gi} className="cell rounded-card overflow-hidden">
                  {group.map((p, i) => {
                    const Icon = p.icon;
                    return (
                      <li key={p.id} className="relative">
                        {i > 0 && (
                          <span
                            aria-hidden
                            className="bg-separator absolute top-0 right-0 left-[52px] h-px"
                          />
                        )}
                        <button
                          type="button"
                          onClick={() => onPage(p.id)}
                          className="cell-press flex h-11 w-full items-center gap-3 px-3 text-left"
                        >
                          <span
                            className={cx(
                              'flex h-7 w-7 shrink-0 items-center justify-center rounded-[7px] text-white',
                              p.tint
                            )}
                          >
                            <Icon className="h-4 w-4" />
                          </span>
                          <span className="text-label text-body lg:text-subhead min-w-0 flex-1 truncate">
                            {p.label}
                          </span>
                          <ChevronRight className="text-label-4 h-4 w-4 shrink-0" />
                        </button>
                      </li>
                    );
                  })}
                </ul>
              ))}
              <ul className="cell rounded-card overflow-hidden">
                <li>
                  <button
                    type="button"
                    onClick={() => {
                      onClose();
                      window.dispatchEvent(new Event('nova:reconfigure'));
                    }}
                    className="cell-press flex h-11 w-full items-center gap-3 px-3 text-left"
                  >
                    <span className="bg-sys-blue flex h-7 w-7 shrink-0 items-center justify-center rounded-[7px] text-white">
                      <RotateCcw className="h-4 w-4" />
                    </span>
                    <span className="text-sys-blue text-body lg:text-subhead flex-1">
                      Relancer l’assistant de configuration
                    </span>
                  </button>
                </li>
              </ul>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
