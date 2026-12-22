'use client';

import { useCallback, useEffect, useState } from 'react';
import { Download } from 'lucide-react';

// Modèles de l'IA locale absents de l'Ollama de la machine maison (premier lancement, modèle changé dans la
// configuration) : la carte le dit avant le premier message, et les télécharge d'un clic (POST /api/models/pull)
// au lieu d'un « ollama pull » à taper dans un terminal.

export type PullState = {
  running: boolean;
  models: string[];
  current: string;
  completed: number;
  total: number;
  error: string;
  done: boolean;
};

const gb = (bytes: number) =>
  (bytes / 1e9).toLocaleString('fr-FR', { minimumFractionDigits: 1, maximumFractionDigits: 1 });

/** Avancement du téléchargement, relu toutes les 1,5 s tant qu'il tourne (aussi lancé depuis un autre écran). */
export function useModelPull(active: boolean) {
  const [pull, setPull] = useState<PullState | null>(null);
  const [starting, setStarting] = useState(false);

  const read = useCallback(async () => {
    try {
      const r = await fetch('/backend/api/models/pull');
      if (r.ok) setPull((await r.json()) as PullState);
    } catch {
      /* Nova injoignable : le bandeau « Hors connexion » le dit déjà */
    }
  }, []);

  useEffect(() => {
    if (active) void read();
  }, [active, read]);

  useEffect(() => {
    if (!pull?.running) return;
    const t = setInterval(() => void read(), 1500);
    return () => clearInterval(t);
  }, [pull?.running, read]);

  const start = useCallback(async () => {
    setStarting(true);
    try {
      const r = await fetch('/backend/api/models/pull', { method: 'POST' });
      const data = await r.json().catch(() => ({}));
      if (r.ok) setPull(data as PullState);
      else
        setPull((p) => ({
          ...(p ?? { models: [], current: '', completed: 0, total: 0, done: false }),
          running: false,
          error: (data as { detail?: string }).detail || 'Téléchargement impossible',
        }));
    } catch {
      setPull((p) => ({
        ...(p ?? { models: [], current: '', completed: 0, total: 0, done: false }),
        running: false,
        error: 'Nova injoignable : réessaie dans un instant',
      }));
    } finally {
      setStarting(false);
    }
  }, []);

  return { pull, starting, start };
}

export function LocalModelCard({
  model,
  embedModel,
  chatMissing,
  embedMissing,
}: {
  model: string;
  embedModel?: string;
  chatMissing: boolean;
  embedMissing: boolean;
}) {
  const { pull, starting, start } = useModelPull(true);
  const running = Boolean(pull?.running) || starting;
  const pct = pull && pull.total > 0 ? Math.round((pull.completed / pull.total) * 100) : 0;

  return (
    <div className="glass-thin rounded-card mb-6 px-4 py-3.5" role="status">
      <p className="text-subhead lg:text-footnote text-label font-semibold">
        {chatMissing
          ? 'Le modèle de l’IA locale n’est pas encore téléchargé'
          : 'Le modèle de la mémoire n’est pas encore téléchargé'}
      </p>
      <p className="text-footnote text-label-2 mt-1 [overflow-wrap:anywhere]">
        {chatMissing
          ? `Sans ${model}, Nova ne peut pas répondre avec l’IA locale. Il pèse plusieurs Go : compte quelques minutes.`
          : `Sans ${embedModel || 'lui'}, Nova ne retrouve pas tes notes et tes fichiers dans sa mémoire.`}
        {chatMissing && embedMissing && embedModel
          ? ` Le modèle de la mémoire (${embedModel}) sera téléchargé avec.`
          : ''}
      </p>

      {running ? (
        <div className="mt-3">
          <div
            className="bg-fill-2 h-1 w-full overflow-hidden rounded-full"
            role="progressbar"
            aria-label="Téléchargement du modèle"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={pct}
          >
            <div
              className="bg-sys-blue h-full rounded-full transition-all"
              style={{ width: `${Math.max(pct, 3)}%` }}
            />
          </div>
          <p className="text-label-2 mt-2 text-[12px] leading-snug [overflow-wrap:anywhere]">
            {pull?.current ? `Téléchargement de ${pull.current}` : 'Préparation du téléchargement'}
            {pull && pull.total > 0 ? ` : ${gb(pull.completed)} / ${gb(pull.total)} Go` : '…'}
          </p>
        </div>
      ) : (
        <>
          {pull?.error && (
            <p className="text-sys-red text-footnote mt-2 [overflow-wrap:anywhere]">{pull.error}</p>
          )}
          <button
            type="button"
            onClick={() => void start()}
            className="bg-sys-blue-fill mt-3 flex min-h-11 items-center gap-1.5 rounded-full px-4 text-[14px] font-semibold text-white lg:min-h-8 lg:text-[13px]"
          >
            <Download className="h-3.5 w-3.5" aria-hidden />
            {pull?.error ? 'Réessayer' : 'Télécharger'}
          </button>
        </>
      )}
    </div>
  );
}
