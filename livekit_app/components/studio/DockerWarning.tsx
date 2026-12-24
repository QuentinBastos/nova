'use client';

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
    <div className="glass-thick w-[min(380px,calc(100vw-2rem))] rounded-[22px] p-4">
      <p className="text-label text-headline lg:text-subhead font-semibold">Docker tourne déjà</p>
      <p className="text-label-2 text-subhead lg:text-footnote mt-1">
        Il garde {docker} Go de RAM. L’IA Mac en demande {LOCAL_AI_GB} de plus : le Mac va saturer
        et tout ralentir. Laisse-la coupée, Nova passe par Claude en attendant.
      </p>

      <div className="bg-fill-2 mt-3.5 flex h-1.5 overflow-hidden rounded-full" aria-hidden>
        <div className="bg-label-2" style={{ width: `${dockerPct}%` }} />
        <div className="bg-sys-orange" style={{ width: `${aiPct}%` }} />
      </div>
      <p className="text-label-2 text-footnote mt-1.5 flex justify-between gap-3 tabular-nums">
        <span>
          Docker {docker} Go, IA Mac ~{LOCAL_AI_GB} Go
        </span>
        <span className={overflow ? 'text-sys-orange font-medium' : ''}>
          {docker + LOCAL_AI_GB} / {TOTAL_GB} Go
        </span>
      </p>

      <div className="mt-4 flex flex-col gap-2">
        <button
          type="button"
          onClick={onKeepOff}
          className="btn-tint text-headline h-11 rounded-full font-semibold lg:h-9 lg:text-[14px]"
        >
          Laisser coupée
        </button>
        <button
          type="button"
          onClick={onForce}
          className="text-label-2 text-subhead hover:text-label hit-44 relative mx-auto min-h-9 px-4 transition-colors"
        >
          Allumer quand même
        </button>
      </div>
    </div>
  );
}
