'use client';

// Bas de la barre latérale : Musique, Sessions, Réglages, puis les machines (IA locale, PC à GPU, IA cloud,
// mémoire) et le bandeau de mise à jour.
import {
  AudioLines,
  ChevronDown,
  Cpu,
  Globe,
  History,
  Loader2,
  Monitor,
  Music2,
  Server,
  Settings,
} from 'lucide-react';
import { DesktopModelRows } from './DesktopModels';
import { MemoryPanel } from './MemoryPanel';
import { UpdateBanner } from './UpdateFlow';
import { type DesktopNode, desktopDetail, hasDesktopModel } from './desktopNode';
import type { Profile } from './profile';
import type { View } from './studioOptions';
import type { StatusPayload } from './types';
import { Switch, cx } from './ui';

export function SidebarMachines({
  busyService,
  claudeOn,
  closeDrawer,
  desk,
  desktopModelAction,
  desktopModelBusy,
  geminiOn,
  macOnline,
  machinesOpen,
  ollamaManaged,
  ollamaOn,
  profile,
  ready,
  setSettingsOpen,
  setSidebarOpen,
  setView,
  status,
  toggleDesktop,
  toggleMacService,
  toggleMachines,
  updateCount,
  view,
  voiceAll,
  wanted,
}: {
  busyService: string | null;
  claudeOn: boolean;
  closeDrawer: () => void;
  desk: DesktopNode | undefined;
  desktopModelAction: (load: boolean) => Promise<void>;
  desktopModelBusy: boolean;
  geminiOn: boolean;
  macOnline: boolean;
  machinesOpen: boolean;
  ollamaManaged: boolean;
  ollamaOn: boolean;
  profile: Profile;
  ready: boolean;
  setSettingsOpen: React.Dispatch<React.SetStateAction<boolean>>;
  setSidebarOpen: React.Dispatch<React.SetStateAction<boolean>>;
  setView: (v: View, fromHistory?: boolean) => void;
  status: StatusPayload | null;
  toggleDesktop: () => void;
  toggleMacService: (group: 'ollama' | 'voice', force?: boolean) => Promise<void>;
  toggleMachines: () => void;
  updateCount: number;
  view: View;
  voiceAll: boolean;
  wanted: Partial<Record<'ollama' | 'voice' | 'desktop', boolean>>;
}) {
  return (
    <div className="border-separator border-t px-2.5 pt-2 pb-2.5">
      <button
        type="button"
        onClick={() => {
          setView('music');
          if (window.history.state?.drawer) closeDrawer();
          else setSidebarOpen(false);
        }}
        aria-current={ready && view === 'music' ? 'page' : undefined}
        className={cx(
          'flex h-10 w-full items-center gap-3 rounded-[13px] px-3 text-[14px] font-medium transition-colors lg:h-9 lg:text-[13px]',
          ready && view === 'music'
            ? 'glass-selected text-label'
            : 'text-label-2 hover:text-label hover:bg-white/[0.06]'
        )}
      >
        <Music2
          className={cx('h-[18px] w-[18px]', ready && view === 'music' && 'text-sys-green')}
        />
        <span className="flex-1 text-left">Musique</span>
      </button>
      <button
        type="button"
        onClick={() => {
          setView('sessions');
          if (window.history.state?.drawer) closeDrawer();
          else setSidebarOpen(false);
        }}
        aria-current={ready && view === 'sessions' ? 'page' : undefined}
        className={cx(
          'flex h-10 w-full items-center gap-3 rounded-[13px] px-3 text-[14px] font-medium transition-colors lg:h-9 lg:text-[13px]',
          ready && view === 'sessions'
            ? 'glass-selected text-label'
            : 'text-label-2 hover:text-label hover:bg-white/[0.06]'
        )}
      >
        <History
          className={cx('h-[18px] w-[18px]', ready && view === 'sessions' && 'text-sys-blue')}
        />
        <span className="flex-1 text-left">Sessions des IA</span>
      </button>
      <button
        type="button"
        onClick={() => {
          // Au téléphone, le tiroir se ferme : il restait ouvert derrière la feuille des Réglages.
          if (window.history.state?.drawer) closeDrawer();
          else setSidebarOpen(false);
          setSettingsOpen(true);
        }}
        className="text-label-2 hover:text-label flex h-10 w-full items-center gap-3 rounded-[13px] px-3 text-[14px] font-medium transition-colors hover:bg-white/[0.06] lg:h-9 lg:text-[13px]"
      >
        <Settings className="h-[18px] w-[18px]" />
        <span className="flex-1 text-left">Réglages</span>
        {updateCount > 0 && (
          <span
            className="bg-sys-blue-fill rounded-full px-1.5 text-[11px] leading-[18px] font-semibold text-white"
            aria-label={`${updateCount} nouveauté${updateCount > 1 ? 's' : ''} de Nova à installer`}
            title="Mise à jour de Nova disponible"
          >
            {updateCount}
          </span>
        )}
      </button>
      <button
        onClick={toggleMachines}
        aria-expanded={machinesOpen}
        className="text-label-2 hover:text-label flex h-10 w-full items-center gap-3 rounded-[13px] px-3 text-[14px] font-medium transition-colors hover:bg-white/[0.06] lg:h-9 lg:text-[13px]"
      >
        <Server className="h-[18px] w-[18px]" />
        <span className="flex-1 text-left">Machines</span>
        <span className="flex items-center gap-1" aria-hidden>
          <span
            title="IA locale"
            className={cx(
              'h-1.5 w-1.5 rounded-full',
              macOnline ? 'bg-sys-green' : ollamaOn ? 'bg-sys-orange' : 'bg-label-4'
            )}
          />
          <span
            title={profile.desktop_label}
            className={cx(
              'h-1.5 w-1.5 rounded-full',
              desk?.online
                ? 'bg-sys-green'
                : desk?.waking || desk?.power_on
                  ? 'bg-sys-orange'
                  : 'bg-label-4'
            )}
          />
          <span
            title="Claude Code"
            className={cx('h-1.5 w-1.5 rounded-full', claudeOn ? 'bg-sys-green' : 'bg-label-4')}
          />
        </span>
        <ChevronDown
          className={cx('h-4 w-4 transition-transform', machinesOpen ? '' : '-rotate-90')}
        />
      </button>

      {machinesOpen && (
        <div className="mt-2 max-h-[clamp(7rem,calc(100dvh-36rem),40dvh)] space-y-2.5 overflow-y-auto overscroll-contain px-0.5">
          <div className="glass-thin divide-separator rounded-card divide-y overflow-hidden">
            {/* IA du Mac */}
            <div className="flex min-h-14 items-center gap-3 px-3.5 py-3">
              <span className="bg-sys-green/15 text-sys-green flex h-8 w-8 shrink-0 items-center justify-center rounded-full">
                <Cpu className="h-4 w-4" />
              </span>
              <div className="min-w-0 flex-1">
                <p className="text-label text-[14px] font-medium lg:text-[13px]">IA locale</p>
                <p className="text-label-2 mt-0.5 text-[12px] leading-snug [overflow-wrap:anywhere]">
                  {!status
                    ? 'État inconnu : Nova ne répond pas'
                    : macOnline && status?.nodes.mac.model_installed === false
                      ? `${status?.nodes.mac.model || 'Modèle'} pas encore téléchargé`
                      : macOnline
                        ? `${status?.nodes.mac.model || 'gemma'} · ${status?.nodes.mac.latency_ms ?? '?'} ms`
                        : ollamaOn
                          ? 'Démarrage…'
                          : ollamaManaged
                            ? 'Coupée, 0 Go de RAM'
                            : status?.services?.ollama?.detail || 'Ollama géré hors de Nova'}
                </p>
              </div>
              {ollamaManaged && (
                <Switch
                  on={wanted.ollama ?? ollamaOn}
                  disabled={busyService === 'ollama'}
                  onChange={() => void toggleMacService('ollama')}
                  label="IA locale"
                />
              )}
            </div>

            {/* PC fixe */}
            <div className="px-3.5 py-3">
              <div className="flex items-center gap-3">
                <span className="bg-sys-indigo/20 text-sys-indigo flex h-8 w-8 shrink-0 items-center justify-center rounded-full">
                  <Monitor className="h-4 w-4" />
                </span>
                <div className="min-w-0 flex-1">
                  <p className="text-label text-[14px] font-medium [overflow-wrap:anywhere] lg:text-[13px]">
                    {profile.desktop_label}
                  </p>
                  {/* Peut tenir sur deux lignes : l'état se lit en entier (« Allumé · gemma4:26b chargé (18 Go) »). */}
                  <p className="text-label-2 mt-0.5 text-[12px] leading-snug [overflow-wrap:anywhere]">
                    {!status ? (
                      'État inconnu : Nova ne répond pas'
                    ) : !desk?.configured ? (
                      'Non configuré'
                    ) : desk.waking ? (
                      <span className="text-sys-orange">Réveil en cours</span>
                    ) : desk.online || desk.power_on ? (
                      <>
                        <span className="text-sys-green">Allumé</span> · {desktopDetail(desk)}
                      </>
                    ) : desk.awake_offline ? (
                      <span className="text-sys-orange">Allumé, hors Tailscale</span>
                    ) : (
                      'En veille'
                    )}
                  </p>
                </div>
                {desk?.configured && (
                  <Switch
                    on={wanted.desktop ?? Boolean(desk.power_on ?? (desk.online || desk.waking))}
                    disabled={busyService === 'desktop' || desk.waking}
                    onChange={toggleDesktop}
                    label={profile.desktop_label}
                  />
                )}
              </div>
              {desk?.configured && desk.online && !desk.waking && (
                <button
                  type="button"
                  disabled={desktopModelBusy || (desk.busy && hasDesktopModel(desk))}
                  onClick={() => void desktopModelAction(!hasDesktopModel(desk))}
                  className="bg-fill-3 text-label hover:bg-fill-2 mt-3 flex min-h-11 w-full items-center justify-center gap-2 rounded-full px-4 py-2 text-[14px] font-medium transition-colors disabled:opacity-50 lg:min-h-8 lg:py-1.5 lg:text-[12px]"
                >
                  {desktopModelBusy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  {hasDesktopModel(desk)
                    ? desktopModelBusy
                      ? 'Libération…'
                      : 'Libérer la mémoire vidéo'
                    : desktopModelBusy
                      ? 'Chargement…'
                      : 'Charger le modèle'}
                </button>
              )}
              {desk?.waking && (
                // L'étape a toute la largeur, sous la barre : « Attente du PC et d'Ollama… 42 s »
                // se lit en entier, avec l'avancement en clair.
                <div className="mt-3" role="status">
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
                  <p className="text-label-2 mt-2 flex items-start justify-between gap-3 text-[12px] leading-snug">
                    <span className="min-w-0 [overflow-wrap:anywhere]">
                      {desk.wake_stage || 'Envoi du paquet de réveil…'}
                    </span>
                    <span className="shrink-0 tabular-nums">{desk.wake_progress ?? 0} %</span>
                  </p>
                </div>
              )}
              {/* Modèles du PC (Nova et Privé) : liste des modèles installés, en feuille, noms lisibles en entier. */}
              {desk?.configured && <DesktopModelRows desk={desk} />}
            </div>

            {/* Voix (serveur LiveKit et agent vocal, pour un client LiveKit) : installée éteinte par
                install.sh --voice. La ligne est là dès qu'elle est installée (ou qu'elle tourne),
                l'interrupteur l'allume et la coupe : ses serveurs tiennent de la RAM. */}
            {(status?.services?.voice?.installed || status?.services?.voice?.running) && (
              <div className="flex min-h-14 items-center gap-3 px-3.5 py-3">
                <span className="bg-sys-teal/15 text-sys-teal flex h-8 w-8 shrink-0 items-center justify-center rounded-full">
                  <AudioLines className="h-4 w-4" />
                </span>
                <div className="min-w-0 flex-1">
                  <p className="text-label text-[14px] font-medium lg:text-[13px]">Voix</p>
                  <p className="text-label-2 mt-0.5 text-[12px] leading-snug">
                    {voiceAll
                      ? 'Allumée, tient de la RAM'
                      : status.services.voice.running
                        ? 'À moitié lancée : rallume-la pour démarrer le reste'
                        : 'Éteinte (serveur LiveKit et agent vocal)'}
                  </p>
                </div>
                <Switch
                  on={wanted.voice ?? voiceAll}
                  disabled={busyService === 'voice' || status.services.voice.manageable === false}
                  onChange={() => void toggleMacService('voice')}
                  label={voiceAll ? 'Couper la voix' : 'Allumer la voix'}
                />
              </div>
            )}

            {/* Agents en ligne de commande */}
            <div className="flex min-h-14 items-center gap-3 px-3.5 py-3">
              <span className="bg-sys-purple/15 text-sys-purple flex h-8 w-8 shrink-0 items-center justify-center rounded-full">
                <Globe className="h-4 w-4" />
              </span>
              <div className="min-w-0 flex-1">
                <p className="text-label text-[14px] font-medium lg:text-[13px]">
                  Claude Code{geminiOn ? ' et Gemini' : ''}
                </p>
                <p
                  className={cx(
                    'mt-0.5 text-[12px] leading-snug',
                    claudeOn ? 'text-sys-green' : 'text-label-2'
                  )}
                >
                  {!status ? 'État inconnu : Nova ne répond pas' : claudeOn ? 'Prêt' : 'Hors ligne'}
                </p>
              </div>
            </div>
          </div>
          <MemoryPanel />
        </div>
      )}
      <UpdateBanner available={updateCount > 0} className="mt-1.5" />
    </div>
  );
}
