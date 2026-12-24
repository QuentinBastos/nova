'use client';

// Pilotage des machines depuis le Studio : interrupteurs de l'IA locale et de la voix, alimentation du PC à GPU
// (avec la question « Mettre le PC en veille ? »), chargement ou libération de son modèle. Un interrupteur montre
// tout de suite l'état demandé (`wanted`) jusqu'à ce que l'état réel le rejoigne.
import { useCallback, useState } from 'react';
import { toast } from 'sonner';
import { DockerWarning } from './DockerWarning';
import { errorText, httpMessage } from './http';
import type { StatusPayload } from './types';

export function useMachineControls(status: StatusPayload | null, desktopLabel: string) {
  const [busyService, setBusyService] = useState<string | null>(null);
  // Interrupteur basculé : il montre tout de suite l'état demandé, jusqu'à ce que l'état réel (relu par le
  // backend, parfois plusieurs secondes plus tard) le rejoigne, ou qu'une erreur l'annule.
  const [wanted, setWanted] = useState<Partial<Record<'ollama' | 'voice' | 'desktop', boolean>>>(
    {}
  );
  const want = useCallback((group: 'ollama' | 'voice' | 'desktop', value: boolean | null) => {
    setWanted((w) => {
      const next = { ...w };
      if (value === null) delete next[group];
      else next[group] = value;
      return next;
    });
  }, []);

  const toggleMacService = async (group: 'ollama' | 'voice', force = false) => {
    // Docker + modèle local ne tiennent pas ensemble en 16 Go : on prévient avant d'allumer l'IA Mac.
    const docker = status?.services?.docker;
    const turningOn = group === 'ollama' && !status?.services?.ollama?.running;
    if (turningOn && docker?.running && !force) {
      toast.custom(
        (id) => (
          <DockerWarning
            dockerGb={docker.memory_gb}
            onKeepOff={() => toast.dismiss(id)}
            onForce={() => {
              toast.dismiss(id);
              void toggleMacService('ollama', true);
            }}
          />
        ),
        { duration: 15000 }
      );
      return;
    }
    setBusyService(group);
    // Allumé seulement si tout le groupe tourne : une voix à moitié lancée (LiveKit sans l'agent) se rallume.
    // Action explicite (on/off) plutôt que /toggle : le backend ne devine pas à partir d'un état périmé.
    const current = Boolean(
      status?.services?.[group]?.all_running ?? status?.services?.[group]?.running
    );
    want(group, !current);
    try {
      const r = await fetch(`/backend/api/services/${group}/${current ? 'off' : 'on'}`, {
        method: 'POST',
      });
      // Page d'un relais (502 de tailscale serve pendant un redémarrage) : pas de JSON, le code suffit.
      const data = await r.json().catch(() => ({}));
      const local = group === 'ollama';
      const name = local ? 'IA locale' : 'Serveur vocal';
      if (!r.ok) {
        want(group, null);
        toast.error(`${name} : ${data.detail || httpMessage(r.status)}`);
      } else {
        toast.success(`${name} : ${data.enabled ? 'allumé' : 'coupé'}${local ? 'e' : ''}`);
      }
    } catch (e) {
      want(group, null);
      toast.error(errorText(e, true));
    } finally {
      setBusyService(null);
    }
  };

  // Interrupteur du PC : son alimentation seulement (le modèle a son propre bouton). L'éteindre quand Nova ne l'a
  // pas réveillé, ou sans modèle chargé, demande confirmation : quelqu'un joue peut-être dessus.
  const [askDesktopSleep, setAskDesktopSleep] = useState(false);
  const [desktopModelBusy, setDesktopModelBusy] = useState(false);
  const toggleDesktop = () => {
    const d = status?.nodes.desktop;
    const on = Boolean(d?.power_on ?? d?.online);
    if (on && (!d?.woken_by_nova || !d?.model_loaded)) {
      setAskDesktopSleep(true);
      return;
    }
    void setDesktopPower(!on);
  };

  const setDesktopPower = async (turnOn: boolean) => {
    const endpoint = turnOn ? '/backend/api/desktop/wake' : '/backend/api/desktop/sleep';
    const online = !turnOn;
    setBusyService('desktop');
    want('desktop', turnOn);
    try {
      const r = await fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: online ? JSON.stringify({ force: false }) : undefined,
      });
      const data = await r.json();
      if (data.ok === false && data.error) {
        want('desktop', null);
        toast.error(data.error);
      } else
        toast.info(
          online
            ? `Mise en veille de ${desktopLabel} envoyée`
            : `Paquet Wake-on-LAN envoyé à ${desktopLabel}`
        );
    } catch {
      want('desktop', null);
      toast.error('Impossible de joindre le backend');
    } finally {
      setBusyService(null);
    }
  };

  // « Charger le modèle » / « Libérer la mémoire vidéo » : le PC reste allumé dans les deux cas.
  const desktopModelAction = async (load: boolean) => {
    const d = status?.nodes.desktop;
    if (!d) return;
    setDesktopModelBusy(true);
    try {
      const r = await fetch(load ? '/backend/api/desktop/warmup' : '/backend/api/desktop/unload', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(load ? { model: d.model } : {}),
      });
      const data = await r.json();
      if (data.ok === false) toast.error(data.error || 'Action refusée');
      else toast.success(load ? `${d.model} chargé` : 'Mémoire vidéo libérée');
    } catch {
      toast.error('Impossible de joindre le backend');
    } finally {
      setDesktopModelBusy(false);
    }
  };

  return {
    busyService,
    wanted,
    setWanted,
    want,
    toggleMacService,
    askDesktopSleep,
    setAskDesktopSleep,
    desktopModelBusy,
    toggleDesktop,
    setDesktopPower,
    desktopModelAction,
  };
}
