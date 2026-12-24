// Appli Mac : macOS écrit le texte pendant qu'on dicte (native_app/src-tauri/src/listen.rs), à la place des essais
// répétés de la machine maison. La page garde son micro et son enregistrement, relu une fois à la fin. Rend null si
// l'appli ne sait pas (navigateur, ancienne version, macOS avant 26, modèle français pas encore là).
import { shellListen } from './NativeAppSection';

export type MacListening = {
  /** Arrête l'écoute et rend tout ce qui a été entendu, derniers mots compris. */
  stop: () => Promise<string>;
  /** Arrête l'écoute, sans attendre le texte. */
  cancel: () => void;
};

type Detail = { action?: string; ok?: boolean; data?: { id?: string; text?: string } };

/** Au-delà, la machine maison prend le relais. */
const START_MS = 1500;
/** Derniers mots attendus après l'arrêt. */
const LAST_MS = 1500;

export function startMacListening(on: {
  text: (text: string) => void;
  /** Écoute interrompue pendant qu'on parle : la page continue autrement. */
  lost: () => void;
}): Promise<MacListening | null> {
  const id = Array.from(crypto.getRandomValues(new Uint8Array(8)), (b) =>
    b.toString(16).padStart(2, '0')
  ).join('');
  return new Promise((resolve) => {
    let started = false;
    let last = '';
    let timer = 0;
    let ended: ((text: string) => void) | null = null;
    const finish = () => {
      window.clearTimeout(timer);
      window.removeEventListener('nova-shell', listener);
    };
    const listening: MacListening = {
      stop: () =>
        new Promise((done) => {
          ended = done;
          shellListen('stop', id);
          timer = window.setTimeout(() => {
            finish();
            done(last);
          }, LAST_MS);
        }),
      cancel: () => {
        finish();
        shellListen('cancel', id);
      },
    };
    const listener = (e: Event) => {
      const d = (e as CustomEvent<Detail>).detail;
      if (d?.data?.id !== id) return;
      if (d.data.text) last = d.data.text;
      if (d.action === 'listen') {
        window.clearTimeout(timer);
        if (!d.ok) finish();
        else started = true;
        resolve(d.ok ? listening : null);
      } else if (d.action === 'listen-text') {
        if (!ended && last) on.text(last);
      } else if (d.action === 'listen-end') {
        finish();
        if (ended) ended(last);
        else if (started) on.lost();
        else resolve(null); // reconnaissance en échec avant d'avoir commencé
      }
    };
    window.addEventListener('nova-shell', listener);
    timer = window.setTimeout(() => {
      listening.cancel();
      resolve(null);
    }, START_MS);
    if (!shellListen('start', id)) {
      finish();
      resolve(null);
    }
  });
}
