'use client';

import { useCallback, useEffect, useState } from 'react';
import { ChevronRight, Lock, X } from 'lucide-react';
import { toast } from 'sonner';
import { Group } from './SettingsRows';
import { errorText } from './http';
import { cx } from './ui';

// Mémoire de la machine maison, dans la feuille Machines : RAM utilisée, swap, et au toucher les applications qui la
// tiennent, fermables d'un clic (deuxième clic pour confirmer). Claude et Nova restent protégés.

type AppRow = {
  name: string;
  gb: number;
  kind: string;
  processes: number;
  protected: string | null;
};
type Usage = {
  /** Faux quand le système ne permet pas le relevé : le panneau se masque. */
  available?: boolean;
  total_gb: number | null;
  used_gb: number | null;
  swap_gb: number | null;
  apps: AppRow[];
};

const SHOWN = 6;

/** « 11,2 » : une décimale au plus, avec une virgule. */
const go = (n: number) => n.toLocaleString('fr-FR', { maximumFractionDigits: 1 });

export function MemoryPanel({ title }: { title: string }) {
  const [open, setOpen] = useState(false);
  const [data, setData] = useState<Usage | null>(null);
  const [armed, setArmed] = useState<string | null>(null);
  const [closing, setClosing] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const r = await fetch('/backend/api/apps/memory');
      if (r.ok) setData(await r.json());
    } catch {
      /* backend coupé : le panneau garde la dernière mesure */
    }
  }, []);

  // Relevé toutes les 10 s, sauf appli en arrière-plan (la feuille fermée, ce panneau n'existe pas).
  useEffect(() => {
    void load();
    const timer = setInterval(() => {
      if (document.visibilityState === 'visible') void load();
    }, 10000);
    return () => clearInterval(timer);
  }, [load]);

  // Le bouton armé se désarme seul : un clic distrait plus tard ne ferme rien.
  useEffect(() => {
    if (!armed) return;
    const t = setTimeout(() => setArmed(null), 4000);
    return () => clearTimeout(t);
  }, [armed]);

  const quit = async (app: AppRow) => {
    if (armed !== app.name) {
      setArmed(app.name);
      return;
    }
    setArmed(null);
    setClosing(app.name);
    try {
      const r = await fetch('/backend/api/apps/quit', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: app.name }),
      });
      const res = await r.json();
      if (res.ok)
        toast.success(`${res.closed} fermé`, {
          description: `${res.detail ? `${res.detail}, ` : ''}~${res.freed_gb} Go libérés`,
        });
      else toast.error(res.error || `Impossible de fermer ${app.name}`);
    } catch (e) {
      toast.error(errorText(e, true));
    } finally {
      setClosing(null);
      setTimeout(() => void load(), 1500);
    }
  };

  if (!data || data.available === false || !data.total_gb) return null;
  // RAM utilisée inconnue (relevé indisponible) : pas de compteur ni de barre plutôt qu'un faux « 0 Go ».
  const used = data.used_gb;
  const pct = used == null ? null : Math.min(100, (used / data.total_gb) * 100);
  const tight = (pct ?? 0) >= 85 || (data.swap_gb ?? 0) >= 4;

  return (
    <Group title={title}>
      <div className="px-4 py-3">
        <div className="text-body lg:text-subhead flex items-baseline justify-between gap-3">
          <span className="text-label">Mémoire</span>
          <span
            className={cx(
              'shrink-0 whitespace-nowrap tabular-nums',
              tight ? 'text-sys-orange' : 'text-label-2'
            )}
          >
            {used == null ? `${go(data.total_gb)} Go` : `${go(used)} Go sur ${go(data.total_gb)}`}
          </span>
        </div>
        {pct != null && (
          <div className="bg-fill-2 mt-3 h-1 overflow-hidden rounded-full">
            <div
              className={cx(
                'h-full rounded-full transition-[width] duration-500',
                tight ? 'bg-sys-orange' : 'bg-label'
              )}
              style={{ width: `${pct}%` }}
            />
          </div>
        )}
        {(data.swap_gb ?? 0) >= 1 && (
          <p className="text-label-2 text-footnote mt-2.5">
            {go(data.swap_gb!)} Go déportés sur le disque : la machine ralentit
          </p>
        )}
      </div>
      {data.apps.length > 0 && (
        <div>
          <button
            type="button"
            onClick={() => setOpen((v) => !v)}
            aria-expanded={open}
            className="text-label text-body lg:text-subhead hover:bg-cell-hover flex min-h-11 w-full items-center gap-3 px-4 text-left transition-colors lg:min-h-10"
          >
            <span className="flex-1">Applis les plus lourdes</span>
            <ChevronRight
              aria-hidden
              className={cx(
                'text-label-3 h-4 w-4 transition-transform duration-200 motion-reduce:transition-none',
                open && 'rotate-90'
              )}
            />
          </button>
          {open && (
            <ul className="border-separator divide-inset ml-4 border-t pr-4 [--sep-inset:0px]">
              {data.apps.slice(0, SHOWN).map((app) => (
                <li
                  key={app.name}
                  className="text-subhead lg:text-footnote flex min-h-11 items-center gap-2.5 py-1 lg:min-h-9"
                >
                  <span className="text-label min-w-0 flex-1 leading-snug [overflow-wrap:anywhere]">
                    {app.name}
                  </span>
                  <span className="text-label-2 text-footnote lg:text-caption shrink-0 tabular-nums">
                    {go(app.gb)} Go
                  </span>
                  {app.protected ? (
                    <span
                      title={app.protected}
                      aria-label={`${app.name} protégé : ${app.protected}`}
                      className="text-label-3 flex h-9 w-9 shrink-0 items-center justify-center lg:h-7 lg:w-7"
                    >
                      <Lock className="h-3.5 w-3.5" />
                    </span>
                  ) : armed === app.name ? (
                    <button
                      type="button"
                      onClick={() => void quit(app)}
                      aria-label={`Confirmer la fermeture de ${app.name}`}
                      className="text-footnote lg:text-caption h-9 shrink-0 rounded-full bg-[#d70015] px-3 font-semibold text-white transition hover:brightness-110 active:scale-95 lg:h-7 lg:px-2.5"
                    >
                      Fermer ?
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={() => void quit(app)}
                      disabled={closing === app.name}
                      title={`Fermer ${app.name}`}
                      aria-label={`Fermer ${app.name}`}
                      className="bg-fill-3 text-label-2 hover:bg-sys-red/20 hover:text-sys-red hit-44 relative flex h-9 w-9 shrink-0 items-center justify-center rounded-full transition disabled:opacity-40 lg:h-7 lg:w-7"
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </Group>
  );
}
