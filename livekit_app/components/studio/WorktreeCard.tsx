'use client';

// Copie de travail d'une conversation (« /worktree ») dans le panneau Session : où elle en est, et ce qu'on en fait.
// Jeter se rattrape : Nova garde le travail dans git, « Annuler » ou « Reprendre » le remet.
import { useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import { errorText, httpMessage } from './http';

export interface WorktreeInfo {
  project: string;
  branch: string;
  /** Branche d'où elle part, et où elle sera fusionnée. */
  from: string;
  state: 'open' | 'merged' | 'discarded';
  missing?: boolean;
  commits?: number;
  uncommitted?: number;
  /** Commits faits dans le projet depuis. */
  behind?: number;
}

type Action = 'merge' | 'discard' | 'restore';

class Conflict extends Error {
  constructor(
    message: string,
    readonly files: string[]
  ) {
    super(message);
  }
}

async function act(cid: string, action: Action) {
  const r = await fetch(`/backend/api/conversations/${encodeURIComponent(cid)}/worktree`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action }),
  });
  if (r.ok) return (await r.json()) as { merged?: boolean };
  const detail = (
    (await r.json().catch(() => null)) as {
      detail?: string | { message: string; files: string[] };
    } | null
  )?.detail;
  if (detail && typeof detail === 'object' && Array.isArray(detail.files))
    throw new Conflict(detail.message, detail.files);
  throw new Error(typeof detail === 'string' ? detail : httpMessage(r.status, true));
}

const count = (n: number, one: string, many = `${one}s`) => `${n} ${n > 1 ? many : one}`;
const button =
  'text-footnote hit-44 relative flex h-9 items-center rounded-full px-3.5 font-medium transition-colors disabled:opacity-50';

export function WorktreeCard({
  cid,
  info,
  busy,
  onAsk,
  onChanged,
}: {
  cid: string;
  info: WorktreeInfo;
  /** Nova travaille dans cette copie. */
  busy: boolean;
  onAsk: (text: string) => void;
  onChanged: () => void;
}) {
  const [doing, setDoing] = useState<Action | null>(null);
  const [conflict, setConflict] = useState<string[]>([]);
  // Feuille refermée ou autre conversation pendant la fusion : le refus se dit en message passager.
  const shown = useRef(true);
  useEffect(() => {
    shown.current = true;
    return () => {
      shown.current = false;
    };
  }, []);
  const run = async (action: Action) => {
    setDoing(action);
    setConflict([]);
    try {
      const done = await act(cid, action);
      // Dit tout de suite à cet écran : l'évènement de Nova, pour les autres, peut se perdre si la connexion coupe.
      window.dispatchEvent(new CustomEvent('nova:worktree', { detail: cid }));
      if (action === 'merge')
        toast.success(done.merged ? `Fusionné dans ${info.from}` : 'Rien de nouveau à fusionner');
      else if (action === 'discard')
        toast('Copie jetée', {
          duration: 10_000,
          action: { label: 'Annuler', onClick: () => void run('restore') },
        });
      else toast.success('Copie reprise');
    } catch (e) {
      if (e instanceof Conflict && shown.current) setConflict(e.files);
      else toast.error(errorText(e, true));
    } finally {
      setDoing(null);
      onChanged();
    }
  };
  const { commits = 0, uncommitted = 0, behind = 0 } = info;
  const off = busy || doing !== null;

  if (info.state !== 'open')
    return (
      <div className="cell rounded-card flex flex-wrap items-center gap-x-3 gap-y-2 px-4 py-3">
        <p className="text-label-2 text-footnote min-w-0 flex-1">
          {info.state === 'merged'
            ? `Fusionnée dans ${info.from}. La suite travaille dans le projet.`
            : 'Jetée. Son travail reste dans git.'}
        </p>
        {info.state === 'discarded' && (
          <button
            type="button"
            disabled={off}
            onClick={() => void run('restore')}
            className={`${button} bg-fill-2 text-label hover:bg-fill-3`}
          >
            Reprendre
          </button>
        )}
      </div>
    );
  return (
    <div className="cell rounded-card space-y-3 px-4 py-3">
      <div className="space-y-1">
        <p className="text-label text-footnote font-medium">
          {info.missing
            ? 'La copie ou son projet n’est plus à sa place'
            : commits || uncommitted
              ? [
                  commits && count(commits, 'commit'),
                  uncommitted && `${count(uncommitted, 'fichier')} à commiter`,
                ]
                  .filter(Boolean)
                  .join(', ')
              : 'Aucune modification pour l’instant'}
        </p>
        <p className="text-label-2 text-footnote [overflow-wrap:anywhere]">
          <span className="font-mono text-[12px]">{info.branch}</span>
          {behind > 0
            ? `, ${info.from} a avancé de ${count(behind, 'commit')}`
            : `, depuis ${info.from}`}
        </p>
      </div>
      {conflict.length > 0 && (
        <div role="alert" className="bg-fill-3 space-y-2 rounded-[14px] px-3 py-2.5">
          <p className="text-label text-footnote">
            Rien n’a été fusionné : {info.from} et la copie se contredisent dans ces fichiers.
          </p>
          <ul className="text-label-2 space-y-0.5 font-mono text-[12px] [overflow-wrap:anywhere]">
            {conflict.slice(0, 8).map((f) => (
              <li key={f}>{f}</li>
            ))}
            {conflict.length > 8 && <li>et {conflict.length - 8} de plus</li>}
          </ul>
          <button
            type="button"
            disabled={off}
            onClick={() => {
              setConflict([]);
              onAsk(
                `Dans ta copie de travail, fusionne la branche ${info.from} dans la tienne si ce n’est pas déjà en cours, et règle les conflits (${conflict.slice(0, 20).join(', ')}). Garde l’intention des deux côtés, lance les tests s’il y en a, puis commite.`
              );
            }}
            className={`${button} bg-fill-2 text-label hover:bg-fill-3`}
          >
            Demander à l’IA de les régler
          </button>
        </div>
      )}
      <div className="flex flex-wrap gap-2">
        {!info.missing && (
          <button
            type="button"
            disabled={off || (!commits && !uncommitted)}
            onClick={() => void run('merge')}
            className={`${button} btn-tint`}
          >
            {doing === 'merge' ? 'Fusion…' : `Fusionner dans ${info.from}`}
          </button>
        )}
        <button
          type="button"
          disabled={off}
          onClick={() => void run('discard')}
          className={`${button} bg-fill-2 text-label hover:bg-fill-3`}
        >
          {doing === 'discard' ? 'Rangement…' : 'Jeter'}
        </button>
      </div>
      {busy && <p className="text-label-2 text-caption">Possible quand Nova aura fini.</p>}
    </div>
  );
}
