'use client';

import { Container } from 'lucide-react';

// Alerte « Docker tourne déjà » : texte en haut, jauge de RAM, choix en bas.
// Rendue par toast.custom, donc sans le gabarit de sonner (titre et bouton sur une ligne).

const TOTAL_GB = 16;
const LOCAL_AI_GB = 8;

export function DockerWarning({
  dockerGb,
  onKeepOff,
  onForce,
}: {
  dockerGb: number | null;
  onKeepOff: () => void;
  onForce: () => void;
}) {
  const docker = dockerGb ?? 8;
  const dockerPct = Math.min(100, (docker / TOTAL_GB) * 100);
  const aiPct = Math.min(100 - dockerPct, (LOCAL_AI_GB / TOTAL_GB) * 100);
  const overflow = docker + LOCAL_AI_GB >= TOTAL_GB;

  return (
    <div className="w-[min(380px,calc(100vw-2rem))] rounded-2xl bg-zinc-950 p-4 text-zinc-100 shadow-2xl ring-1 ring-amber-500/30">
      <div className="flex items-start gap-3">
        <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-amber-500/15 ring-1 ring-amber-500/30">
          <Container className="h-4.5 w-4.5 text-amber-400" />
        </div>
        <div className="min-w-0">
          <p className="text-sm font-semibold">Docker tourne déjà</p>
          <p className="mt-1 text-xs leading-relaxed text-zinc-400">
            Il garde {docker} Go de RAM. L’IA Mac en demande {LOCAL_AI_GB} de plus : le Mac va
            saturer et tout ralentir. Laisse-la coupée, Nova passe par Claude en attendant.
          </p>
        </div>
      </div>

      <div className="mt-3.5">
        <div className="flex h-2 overflow-hidden rounded-full bg-white/8">
          <div className="bg-amber-500" style={{ width: `${dockerPct}%` }} />
          <div className="bg-fuchsia-500" style={{ width: `${aiPct}%` }} />
        </div>
        <div className="mt-1.5 flex items-center justify-between text-[10px] text-zinc-500">
          <span className="flex items-center gap-3">
            <span className="flex items-center gap-1">
              <span className="h-1.5 w-1.5 rounded-full bg-amber-500" />
              Docker {docker} Go
            </span>
            <span className="flex items-center gap-1">
              <span className="h-1.5 w-1.5 rounded-full bg-fuchsia-500" />
              IA Mac ~{LOCAL_AI_GB} Go
            </span>
          </span>
          <span className={overflow ? 'font-medium text-amber-400' : ''}>
            {docker + LOCAL_AI_GB} / {TOTAL_GB} Go
          </span>
        </div>
      </div>

      <div className="mt-4 grid grid-cols-2 gap-2">
        <button
          onClick={onKeepOff}
          className="rounded-lg bg-white/8 px-3 py-2 text-xs font-medium text-zinc-100 ring-1 ring-white/10 transition hover:bg-white/12"
        >
          Laisser coupée
        </button>
        <button
          onClick={onForce}
          className="rounded-lg bg-amber-500 px-3 py-2 text-xs font-semibold text-zinc-950 transition hover:bg-amber-400"
        >
          Allumer quand même
        </button>
      </div>
    </div>
  );
}
