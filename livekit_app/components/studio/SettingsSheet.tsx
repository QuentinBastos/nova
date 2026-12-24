'use client';

// Réglages : ce que la machine maison sait faire sur son système (et pourquoi une fonction est
// désactivée), les appareils appairés, le guide de l'IA locale, et l'assistant de configuration.
import { useCallback, useEffect, useRef, useState } from 'react';
import { Check, ChevronLeft, ChevronRight, type LucideIcon, Minus, Monitor, X } from 'lucide-react';
import { httpMessage } from './http';
import { type SettingsSummary, useSettingsSummary } from './settingsSummary';
import { SectionHeader, cx, openLayer, trapTab, useSheetDrag } from './ui';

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
  { key: 'memory', label: 'Relevé de la mémoire', off: 'Mémoire absente de Machines' },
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
  /** À droite dans la liste : seulement ce qui mérite d'être su sans ouvrir. */
  value?: (s: SettingsSummary) => React.ReactNode;
  /** Contenu de la page. `sub` : page intérieure ouverte (un connecteur, la copie des sauvegardes…). */
  render: React.ReactNode | ((sub: string | null, open: (sub: string) => void) => React.ReactNode);
  /** Titre d'une page intérieure (par défaut, son nom). */
  subTitle?: (sub: string) => string;
};

/** Ce que les Réglages retiennent dans l'historique. */
type SettingsEntry = {
  settings?: string;
  settingsPage?: string | null;
  settingsDepth?: number;
  /** Page d'où l'on vient : « ‹ » n'y recule que si c'est bien là qu'il mène. */
  settingsParent?: string | null;
};

export type SettingsGroup = { title: string; pages: SettingsPage[] };

/**
 * Réglages façon iOS : une courte liste de rubriques groupées ; chacune s'ouvre seule, avec « ‹ Réglages » pour
 * revenir. `groups` : les rubriques par groupe ; « Cette machine » s'ajoute au dernier, « Relancer l'assistant » après.
 * `page` : la rubrique ouverte (null : la liste), réglée de l'extérieur pour les liens (?settings=maintenance) ;
 * « rubrique:page » ouvre une page intérieure.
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
  groups: SettingsGroup[];
  page: string | null;
  onPage: (id: string | null) => void;
}) {
  const { info, error } = useSystemInfo(open);
  // Relu au retour à la liste : un coffre déverrouillé ou un appareil retiré s'y voit aussitôt.
  const summary = useSettingsSummary(open && page === null);
  const closeRef = useRef<HTMLButtonElement | null>(null);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const titleRef = useRef<HTMLHeadingElement | null>(null);
  const drag = useSheetDrag(dialogRef, onClose);

  // Retour (Android, navigateur) : une rubrique revient à la liste, la liste se ferme. Une entrée d'historique à
  // l'ouverture, une de plus par page touchée ; fermés autrement, les Réglages les retirent toutes.
  const [token] = useState(() => `settings-${Math.random().toString(36).slice(2)}`);
  const entry = useCallback(() => {
    const s = window.history.state as SettingsEntry | null;
    return s?.settings === token ? s : null;
  }, [token]);
  const live = useRef({ onClose, onPage, page });
  useEffect(() => {
    live.current = { onClose, onPage, page };
  });
  const opened = useRef(0);
  useEffect(() => {
    if (!open) return;
    const count = opened;
    count.current++;
    if (!entry())
      window.history.pushState(
        {
          ...(window.history.state ?? {}),
          settings: token,
          settingsPage: live.current.page,
          settingsDepth: 0,
        },
        ''
      );
    const onPop = () => {
      const s = entry();
      if (s) live.current.onPage(s.settingsPage ?? null);
      else live.current.onClose();
    };
    window.addEventListener('popstate', onPop);
    return () => {
      window.removeEventListener('popstate', onPop);
      count.current--;
      setTimeout(() => {
        const s = count.current === 0 ? entry() : null;
        if (s) window.history.go(-(s.settingsDepth ?? 0) - 1);
      }, 0);
    };
  }, [open, entry, token]);
  // Page changée d'ailleurs (lien d'une notification) : l'entrée du moment la retient.
  useEffect(() => {
    const s = open ? entry() : null;
    if (s && (s.settingsPage ?? null) !== page)
      window.history.replaceState({ ...s, settingsPage: page }, '');
  }, [open, page, entry]);
  const go = (to: string) => {
    const s = entry();
    if (s)
      window.history.pushState(
        {
          ...s,
          settingsPage: to,
          settingsParent: page,
          settingsDepth: (s.settingsDepth ?? 0) + 1,
        },
        ''
      );
    onPage(to);
  };
  const up = (to: string | null) => {
    const s = entry();
    if (s?.settingsDepth && (s.settingsParent ?? null) === to) window.history.back();
    else onPage(to);
  };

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
    // La ligne touchée est partie avec la page d'avant : le focus va au titre de la nouvelle, qui est lu.
    if (open && document.activeElement === document.body) titleRef.current?.focus();
  }, [page, open]);

  if (!open) return null;

  const system: SettingsPage = {
    id: 'system',
    label: 'Cette machine',
    value: () => info?.os_label,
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
  const shown = groups.map((g, i) =>
    i === groups.length - 1 ? { ...g, pages: [...g.pages, system] } : g
  );
  const cut = page ? page.indexOf(':') : -1;
  const id = cut < 0 ? page : page!.slice(0, cut);
  const sub = cut < 0 ? null : page!.slice(cut + 1);
  const current = shown.flatMap((g) => g.pages).find((p) => p.id === id);
  const back = current ? (sub ? (current.title ?? current.label) : 'Réglages') : '';
  const title = !current
    ? 'Réglages'
    : sub
      ? (current.subTitle?.(sub) ?? sub)
      : (current.title ?? current.label);

  return (
    <div
      className="animate-fade fixed inset-0 z-50 flex items-end justify-center bg-black/60 lg:items-center"
      onClick={(e) => e.target === e.currentTarget && onClose()}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="settings-title"
        className="glass-thick settings-sheet animate-sheet-up lg:animate-rise flex h-[92dvh] w-full max-w-xl flex-col overflow-hidden rounded-t-[28px] lg:h-[min(80dvh,760px)] lg:rounded-[28px]"
      >
        <div {...drag} className="shrink-0 touch-none lg:touch-auto">
          <div aria-hidden className="bg-fill mx-auto mt-2 h-[5px] w-9 rounded-full lg:hidden" />
          <div className="grid grid-cols-[40px_minmax(0,1fr)_40px] items-center gap-2 px-4 pt-2 pb-3 lg:pt-3">
            {current ? (
              <button
                type="button"
                onClick={() => up(sub ? current.id : null)}
                aria-label={back}
                title={back}
                className="glass glass-press text-label hit-44 relative flex h-10 w-10 items-center justify-center rounded-full lg:h-9 lg:w-9"
              >
                <ChevronLeft className="h-5 w-5" aria-hidden />
              </button>
            ) : (
              <span />
            )}
            <h2
              ref={titleRef}
              tabIndex={-1}
              id="settings-title"
              className="text-label text-headline lg:text-subhead truncate text-center font-semibold outline-none"
            >
              {title}
            </h2>
            <button
              ref={closeRef}
              type="button"
              onClick={onClose}
              aria-label="Fermer les réglages"
              className="glass glass-press text-label hit-44 relative flex h-10 w-10 items-center justify-center rounded-full lg:h-9 lg:w-9"
            >
              <X className="h-[18px] w-[18px]" aria-hidden />
            </button>
          </div>
        </div>
        <div
          ref={scrollRef}
          className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 pt-1 pb-[max(env(safe-area-inset-bottom),20px)]"
        >
          {current ? (
            <div className="settings-page space-y-6">
              {typeof current.render === 'function'
                ? current.render(sub, (s) => go(`${current.id}:${s}`))
                : current.render}
            </div>
          ) : (
            <div className="space-y-6">
              {shown.map((g) => (
                <div key={g.title}>
                  <SectionHeader>{g.title}</SectionHeader>
                  <ul className="cell rounded-card divide-inset overflow-hidden [--sep-inset:56px]">
                    {g.pages.map((p) => {
                      const Icon = p.icon;
                      const value = p.value?.(summary);
                      return (
                        <li key={p.id}>
                          <button
                            type="button"
                            onClick={() => go(p.id)}
                            className="hover:bg-cell-hover text-body lg:text-subhead flex min-h-[50px] w-full items-center gap-3 px-4 text-left transition-colors lg:min-h-11"
                          >
                            <span
                              className={cx(
                                'flex h-7 w-7 shrink-0 items-center justify-center rounded-[7px] text-white',
                                p.tint
                              )}
                            >
                              <Icon className="h-4 w-4" aria-hidden />
                            </span>
                            <span className="text-label min-w-0 flex-1">{p.label}</span>
                            {value && (
                              <span className="text-label-2 max-w-[45%] shrink-0 truncate">
                                {value}
                              </span>
                            )}
                            <ChevronRight className="text-label-4 h-4 w-4 shrink-0" aria-hidden />
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                </div>
              ))}
              <div className="cell rounded-card overflow-hidden">
                <button
                  type="button"
                  onClick={() => {
                    onClose();
                    window.dispatchEvent(new Event('nova:reconfigure'));
                  }}
                  className="hover:bg-cell-hover text-sys-blue text-body lg:text-subhead flex min-h-[50px] w-full items-center px-4 text-left transition-colors lg:min-h-11"
                >
                  Relancer l’assistant de configuration
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
