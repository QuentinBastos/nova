'use client';

// Porte d'entrée du Studio :
// 1. appairage : le navigateur de la machine maison s'appaire seul, un autre appareil entre un code ;
// 2. assistant de premier lancement tant que la machine maison n'est pas configurée ;
// 3. le Studio.
import { useCallback, useEffect, useRef, useState } from 'react';
import { NovaStudio } from './NovaStudio';
import { PairScreen, guessDeviceName } from './PairScreen';
import { type SetupState, SetupWizard } from './Setup';
import { refreshProfile } from './profile';
import { forgetPushAttachment } from './work/push';

const DONE_KEY = 'nova.setup.done';

function remember(done: boolean) {
  try {
    if (done) localStorage.setItem(DONE_KEY, '1');
    else localStorage.removeItem(DONE_KEY);
  } catch {
    /* navigation privée */
  }
}

type PairStatus = { required: boolean; paired: boolean; local: boolean };

export function NovaGate() {
  // Un appareil qui a déjà vu le Studio l'affiche sans attendre ; la vérification suit.
  const [phase, setPhase] = useState<'unknown' | 'pair' | 'studio' | 'setup'>('unknown');
  const [setup, setSetup] = useState<SetupState | null>(null);
  // Assistant rouvert depuis les Réglages (configuration existante, « Annuler » possible).
  const [reconfigure, setReconfigure] = useState(false);
  // Le Studio déjà affiché (appareil connu) avant un appairage repart de zéro : ses premières requêtes
  // avaient reçu 401.
  const [generation, setGeneration] = useState(0);

  const checking = useRef(false);
  const check = useCallback(async () => {
    if (checking.current) return;
    checking.current = true;
    try {
      const pr = await fetch('/backend/api/pair/status', { cache: 'no-store' });
      if (!pr.ok) throw new Error(String(pr.status));
      const pair = (await pr.json()) as PairStatus;
      if (!pair.paired) {
        const auto =
          pair.local &&
          (
            await fetch('/backend/api/pair/local', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ label: `${guessDeviceName()} · machine maison` }),
            })
          ).ok;
        if (!auto) {
          remember(false);
          setPhase('pair');
          return;
        }
        setGeneration((g) => g + 1);
      }
      const r = await fetch('/backend/api/setup', { cache: 'no-store' });
      if (!r.ok) throw new Error(String(r.status));
      const s = (await r.json()) as SetupState;
      setSetup(s);
      remember(!s.needed);
      setPhase(s.needed ? 'setup' : 'studio');
    } catch {
      // Backend injoignable : le Studio sait afficher « Hors connexion » et les données gardées.
      setPhase((p) => (p === 'pair' ? p : 'studio'));
    } finally {
      checking.current = false;
    }
  }, []);

  useEffect(() => {
    try {
      if (localStorage.getItem(DONE_KEY) === '1') setPhase('studio');
    } catch {
      /* navigation privée */
    }
    void check();
    // Jeton retiré depuis un autre appareil : la première réponse 401 ramène ici.
    const onUnpaired = () => void check();
    window.addEventListener('nova:unpaired', onUnpaired);
    return () => window.removeEventListener('nova:unpaired', onUnpaired);
  }, [check]);

  useEffect(() => {
    const open = async () => {
      try {
        const r = await fetch('/backend/api/setup', { cache: 'no-store' });
        if (!r.ok) return;
        setSetup((await r.json()) as SetupState);
        setReconfigure(true);
      } catch {
        /* hors connexion : rien à rouvrir */
      }
    };
    const onEvent = () => void open();
    window.addEventListener('nova:reconfigure', onEvent);
    return () => window.removeEventListener('nova:reconfigure', onEvent);
  }, []);

  const finished = useCallback(() => {
    setReconfigure(false);
    void refreshProfile().then(() => {
      remember(true);
      setPhase('studio');
    });
  }, []);

  if (phase === 'pair')
    return (
      <PairScreen
        onPaired={() => {
          forgetPushAttachment();
          setGeneration((g) => g + 1);
          void check();
        }}
      />
    );
  if (phase === 'setup' && setup) return <SetupWizard initial={setup} onDone={finished} />;
  if (reconfigure && setup)
    return <SetupWizard initial={setup} onDone={finished} onCancel={() => setReconfigure(false)} />;
  if (phase === 'studio') return <NovaStudio key={generation} />;
  return <div className="min-h-dvh" aria-busy="true" />;
}
