'use client';

// Bas de la barre latérale et du tiroir : les machines en une ligne (au toucher, leur feuille) et les Réglages.
import { Server, Settings } from 'lucide-react';
import { UpdateBanner } from './UpdateFlow';

const ROW =
  'text-label flex items-center gap-3 rounded-[13px] px-3 text-left transition-colors hover:bg-white/[0.06]';

export function SidebarFooter({
  machines,
  onMachines,
  onSettings,
  updateCount,
}: {
  /** État des machines en une ligne (machinesSummary). */
  machines: string;
  onMachines: () => void;
  onSettings: () => void;
  updateCount: number;
}) {
  const news = `${updateCount} nouveauté${updateCount > 1 ? 's' : ''} de Nova à installer`;
  return (
    <div className="border-separator border-t p-2">
      <div className="flex items-center gap-2 pr-2 lg:block lg:pr-0">
        <button
          type="button"
          onClick={onMachines}
          aria-haspopup="dialog"
          className={`${ROW} min-h-[52px] min-w-0 flex-1 lg:min-h-9 lg:w-full`}
        >
          <Server className="text-label-2 h-[18px] w-[18px] shrink-0" aria-hidden />
          <span className="min-w-0 flex-1 lg:flex lg:items-baseline lg:gap-2">
            <span className="text-body block lg:text-[13px]">Machines</span>
            <span className="text-label-2 text-footnote lg:text-caption block truncate lg:ml-auto">
              {machines}
            </span>
          </span>
        </button>
        {/* Un seul bouton : rond au téléphone, ligne sur grand écran. */}
        <button
          type="button"
          onClick={onSettings}
          aria-haspopup="dialog"
          className="glass glass-press text-label relative flex h-11 w-11 shrink-0 items-center justify-center rounded-full lg:h-9 lg:w-full lg:justify-start lg:gap-3 lg:rounded-[13px] lg:border-transparent lg:bg-transparent lg:px-3 lg:shadow-none lg:[backdrop-filter:none] lg:hover:bg-white/[0.06]"
        >
          <Settings className="lg:text-label-2 h-[18px] w-[18px] shrink-0" aria-hidden />
          <span className="sr-only lg:not-sr-only lg:flex-1 lg:text-left lg:text-[13px]">
            Réglages
          </span>
          {updateCount > 0 && (
            <span
              className="bg-sys-blue-fill absolute -top-1 -right-1 rounded-full px-1.5 text-[11px] leading-[18px] font-semibold text-white lg:static"
              role="img"
              aria-label={news}
              title="Mise à jour de Nova disponible"
            >
              {updateCount}
            </span>
          )}
        </button>
      </div>
      {/* Au téléphone, ce bandeau est dans la page. */}
      <UpdateBanner available={updateCount > 0} className="mt-1.5 hidden lg:block" />
    </div>
  );
}
