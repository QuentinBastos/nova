'use client';

// Réglages : ce que la machine maison sait faire sur son système (et pourquoi une fonction est
// désactivée), les appareils appairés, le guide de l'IA locale, et l'assistant de configuration.
import { useCallback, useEffect, useRef, useState } from 'react';
import { Check, Minus, RotateCcw, X } from 'lucide-react';
import { SectionHeader, cx, openLayer } from './ui';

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
      if (!r.ok) throw new Error(`Erreur ${r.status}`);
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
    <ul className="cell rounded-card divide-separator divide-y overflow-hidden">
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

export function SettingsSheet({
  open,
  onClose,
  children,
}: {
  open: boolean;
  onClose: () => void;
  /** Sections ajoutées par les autres parties (appareils, IA locale). */
  children?: React.ReactNode;
}) {
  const { info, error } = useSystemInfo(open);
  const closeRef = useRef<HTMLButtonElement | null>(null);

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
    };
    window.addEventListener('keydown', onKey, true);
    return () => {
      window.removeEventListener('keydown', onKey, true);
      layer.close();
      prev?.focus?.();
    };
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-black/60 lg:items-center"
      onClick={(e) => e.target === e.currentTarget && onClose()}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="settings-title"
        className="glass-thick flex max-h-[92dvh] w-full max-w-xl flex-col overflow-hidden rounded-t-[28px] lg:rounded-[28px]"
      >
        <div className="flex items-center gap-3 px-5 pt-4 pb-3">
          <h2 id="settings-title" className="text-label text-title3 flex-1 font-bold">
            Réglages
          </h2>
          <button
            ref={closeRef}
            type="button"
            onClick={onClose}
            aria-label="Fermer les réglages"
            className="bg-fill-2 text-label-2 hit-44 relative flex h-8 w-8 items-center justify-center rounded-full"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="space-y-6 overflow-y-auto px-4 pb-[max(env(safe-area-inset-bottom),20px)]">
          {children}

          <section aria-labelledby="settings-system">
            <SectionHeader>
              <span
                id="settings-system"
                className="text-label-2 text-footnote font-semibold uppercase"
              >
                Cette machine{info ? ` · ${info.os_label}` : ''}
              </span>
            </SectionHeader>
            {info ? (
              <SystemSection info={info} />
            ) : (
              <p className="cell rounded-card text-label-2 text-subhead px-4 py-3.5">
                {error ? `Machine maison injoignable : ${error}` : 'Lecture…'}
              </p>
            )}
          </section>

          <section aria-labelledby="settings-config">
            <SectionHeader>
              <span
                id="settings-config"
                className="text-label-2 text-footnote font-semibold uppercase"
              >
                Configuration
              </span>
            </SectionHeader>
            <button
              type="button"
              onClick={() => {
                onClose();
                window.dispatchEvent(new Event('nova:reconfigure'));
              }}
              className="cell cell-press rounded-card text-label text-body lg:text-subhead flex min-h-11 w-full items-center gap-3 px-4 py-3 text-left"
            >
              <RotateCcw className="text-sys-blue h-4 w-4" />
              <span className="flex-1">Relancer l’assistant de configuration</span>
            </button>
          </section>
        </div>
      </div>
    </div>
  );
}
