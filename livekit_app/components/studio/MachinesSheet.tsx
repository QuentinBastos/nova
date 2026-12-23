'use client';

// Feuille Machines : une carte par machine, son état en trois mots et son interrupteur, puis la mémoire de la machine
// maison. Ouverte depuis le tiroir (téléphone) ou la barre latérale.
import { AudioLines, Cpu, Globe, type LucideIcon, Monitor } from 'lucide-react';
import { DesktopModelRows } from './DesktopModels';
import { MemoryPanel } from './MemoryPanel';
import { ActionRow } from './SettingsRows';
import { Sheet } from './Sheet';
import { type DesktopNode, desktopState, desktopVram, hasDesktopModel } from './desktopNode';
import type { Profile } from './profile';
import type { StatusPayload } from './types';
import { Switch, cx } from './ui';

export function MachinesSheet({
  busyService,
  claudeOn,
  desk,
  desktopModelAction,
  desktopModelBusy,
  geminiOn,
  macOnline,
  ollamaManaged,
  ollamaOn,
  onClose,
  profile,
  status,
  toggleDesktop,
  toggleMacService,
  voiceAll,
  wanted,
}: {
  busyService: string | null;
  claudeOn: boolean;
  desk: DesktopNode | undefined;
  desktopModelAction: (load: boolean) => Promise<void>;
  desktopModelBusy: boolean;
  geminiOn: boolean;
  macOnline: boolean;
  ollamaManaged: boolean;
  ollamaOn: boolean;
  onClose: () => void;
  profile: Profile;
  status: StatusPayload | null;
  toggleDesktop: () => void;
  toggleMacService: (group: 'ollama' | 'voice', force?: boolean) => Promise<void>;
  voiceAll: boolean;
  wanted: Partial<Record<'ollama' | 'voice' | 'desktop', boolean>>;
}) {
  const mac = status?.nodes.mac;
  const voice = status?.services?.voice;
  const local = macOnline
    ? mac?.model_installed === false
      ? { text: 'Allumée, modèle pas téléchargé', tone: 'warn' as const }
      : { text: 'Allumée' }
    : ollamaOn
      ? { text: 'Démarrage…' }
      : {
          text: ollamaManaged ? 'Coupée' : status?.services?.ollama?.detail || 'Gérée hors de Nova',
        };
  const pc = desk?.configured ? desktopState(desk) : null;
  const loaded = desk ? hasDesktopModel(desk) : false;
  return (
    <Sheet label="Machines" title="Machines" onClose={onClose}>
      {() =>
        !status ? (
          <p className="text-label-2 text-subhead py-10 text-center">
            État inconnu : Nova ne répond pas.
          </p>
        ) : (
          <div className="space-y-3">
            {desk && pc && (
              <Card>
                <MachineRow
                  icon={Monitor}
                  label={profile.desktop_label}
                  state={pc}
                  control={
                    <Switch
                      on={wanted.desktop ?? Boolean(desk.power_on ?? (desk.online || desk.waking))}
                      disabled={busyService === 'desktop' || desk.waking}
                      onChange={toggleDesktop}
                      label={profile.desktop_label}
                    />
                  }
                />
                {desk.waking && (
                  <div className="px-4 py-3" role="status">
                    <div
                      className="bg-fill-2 h-1 w-full overflow-hidden rounded-full"
                      role="progressbar"
                      aria-label={`Réveil de ${profile.desktop_label}`}
                      aria-valuemin={0}
                      aria-valuemax={100}
                      aria-valuenow={desk.wake_progress ?? 0}
                    >
                      <div
                        className="bg-sys-blue h-full rounded-full transition-all"
                        style={{ width: `${Math.max(desk.wake_progress ?? 0, 3)}%` }}
                      />
                    </div>
                    <p className="text-label-2 text-footnote mt-2 flex items-start justify-between gap-3">
                      <span className="min-w-0 [overflow-wrap:anywhere]">
                        {desk.wake_stage || 'Envoi du paquet de réveil…'}
                      </span>
                      <span className="shrink-0 tabular-nums">{desk.wake_progress ?? 0} %</span>
                    </p>
                  </div>
                )}
                {desk.online && !desk.waking && (
                  <ActionRow
                    label={
                      loaded
                        ? desktopModelBusy
                          ? 'Libération…'
                          : 'Libérer la mémoire vidéo'
                        : desktopModelBusy
                          ? 'Chargement…'
                          : 'Charger le modèle'
                    }
                    value={loaded ? desktopVram(desk) : undefined}
                    busy={desktopModelBusy}
                    disabled={desk.busy && loaded}
                    onClick={() => void desktopModelAction(!loaded)}
                  />
                )}
                <DesktopModelRows desk={desk} />
              </Card>
            )}
            <Card>
              <MachineRow
                icon={Cpu}
                label="IA locale"
                state={local}
                title={macOnline ? mac?.model : undefined}
                control={
                  ollamaManaged && (
                    <Switch
                      on={wanted.ollama ?? ollamaOn}
                      disabled={busyService === 'ollama'}
                      onChange={() => void toggleMacService('ollama')}
                      label="IA locale"
                    />
                  )
                }
              />
            </Card>
            {/* Voix (serveur LiveKit et agent vocal, pour un client LiveKit) : installée éteinte par install.sh
                --voice, là dès qu'elle est installée ou qu'elle tourne. Ses serveurs tiennent de la RAM. */}
            {(voice?.installed || voice?.running) && (
              <Card>
                <MachineRow
                  icon={AudioLines}
                  label="Voix"
                  state={
                    voiceAll
                      ? { text: 'Allumée' }
                      : voice.running
                        ? { text: 'À moitié lancée, à rallumer', tone: 'warn' }
                        : { text: 'Éteinte' }
                  }
                  control={
                    <Switch
                      on={wanted.voice ?? voiceAll}
                      disabled={busyService === 'voice' || voice.manageable === false}
                      onChange={() => void toggleMacService('voice')}
                      label="Voix"
                    />
                  }
                />
              </Card>
            )}
            <Card>
              <MachineRow
                icon={Globe}
                label={`Claude Code${geminiOn ? ' et Gemini' : ''}`}
                state={{ text: claudeOn ? 'Connecté' : 'Hors ligne' }}
              />
            </Card>
            <div className="pt-3">
              <MemoryPanel title={profile.machine_label} />
            </div>
          </div>
        )
      }
    </Sheet>
  );
}

function Card({ children }: { children: React.ReactNode }) {
  return <div className="cell rounded-card divide-inset overflow-hidden">{children}</div>;
}

function MachineRow({
  icon: Icon,
  label,
  state,
  title,
  control,
}: {
  icon: LucideIcon;
  label: string;
  state: { text: string; tone?: 'warn' };
  /** Précision au survol (nom du modèle). */
  title?: string;
  control?: React.ReactNode;
}) {
  return (
    <div className="flex min-h-[64px] items-center gap-3.5 px-4 py-2.5 lg:min-h-14">
      <Icon className="text-label-2 h-[22px] w-[22px] shrink-0 lg:h-5 lg:w-5" aria-hidden />
      <div className="min-w-0 flex-1" title={title}>
        <p className="text-label text-body lg:text-subhead [overflow-wrap:anywhere]">{label}</p>
        <p
          className={cx(
            'text-footnote [overflow-wrap:anywhere]',
            state.tone === 'warn' ? 'text-sys-orange' : 'text-label-2'
          )}
        >
          {state.text}
        </p>
      </div>
      {control}
    </div>
  );
}
