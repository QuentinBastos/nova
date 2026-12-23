'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { Lock, X } from 'lucide-react';
import { toast } from 'sonner';
import { errorText } from './http';
import { cx } from './ui';

// Panneau « Mémoire de la machine » : RAM utilisée, swap, et les applications qui la tiennent,
// fermables d'un clic (deuxième clic pour confirmer). Claude et Nova restent protégés.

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

export function MemoryPanel() {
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

  // Relevé toutes les 10 s seulement quand le panneau se voit : pas tiroir fermé au téléphone
  // (tiroir inerte), pas appli en arrière-plan.
  const rootRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    void load();
    const timer = setInterval(() => {
      const el = rootRef.current;
      const hidden = el ? Boolean(el.closest('[inert]')) || el.offsetParent === null : false;
      if (document.visibilityState === 'visible' && !hidden) void load();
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
    <div ref={rootRef} className="cell rounded-card px-3.5 py-3.5">
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-label text-subhead lg:text-footnote font-semibold">
          Mémoire de la machine
        </span>
        <span
          className={cx(
            'text-footnote lg:text-caption shrink-0 whitespace-nowrap tabular-nums',
            tight ? 'text-sys-orange font-semibold' : 'text-label-2'
          )}
        >
          {used == null ? `${data.total_gb} Go` : `${used} / ${data.total_gb} Go`}
        </span>
      </div>
      {pct != null && (
        <div className="bg-fill-2 mt-2.5 h-1.5 overflow-hidden rounded-full">
          <div
            className={cx(
              'h-full rounded-full transition-[width] duration-500',
              tight ? 'bg-sys-orange' : 'bg-sys-green'
            )}
            style={{ width: `${pct}%` }}
          />
        </div>
      )}
      {(data.swap_gb ?? 0) >= 1 && (
        <p className="text-label-2 text-footnote lg:text-caption mt-1.5">
          {data.swap_gb} Go déportés sur le disque (swap) : la machine ralentit
        </p>
      )}

      <ul className="divide-separator mt-2.5 divide-y">
        {data.apps.slice(0, SHOWN).map((app) => (
          <li
            key={app.name}
            className="text-subhead lg:text-footnote flex min-h-11 items-center gap-2.5 py-1 lg:min-h-9"
          >
            <span className="text-label min-w-0 flex-1 leading-snug [overflow-wrap:anywhere]">
              {app.name}
            </span>
            <span className="text-label-2 text-footnote lg:text-caption shrink-0 tabular-nums">
              {app.gb.toFixed(1)} Go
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
                className="bg-sys-red text-footnote lg:text-caption h-9 shrink-0 rounded-full px-3 font-semibold text-white transition hover:brightness-110 active:scale-95 lg:h-7 lg:px-2.5"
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
    </div>
  );
}
