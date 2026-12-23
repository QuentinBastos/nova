// Dictée menée par l'appli Android (NovaDictate.kt) : le téléphone ouvre le micro et écrit le texte lui-même pendant
// qu'on parle, puis la machine maison relit l'enregistrement. Rend null si le téléphone ne sait pas (appli plus
// ancienne, reconnaissance absente, micro pas encore autorisé) : la page dicte alors elle-même.
import { shellDictate } from './NativeAppSection';

export type PhoneEnd = {
  text: string;
  /** Relu par la machine maison. Faux : texte du téléphone, à vérifier (`error` dit pourquoi). */
  sure: boolean;
  error: string;
  /** Dictée jetée : rien à garder. */
  cancelled: boolean;
};
export type PhoneDictation = { stop: () => void; cancel: () => void };

type Detail = {
  action?: string;
  ok?: boolean;
  id?: string;
  data?: { id?: string };
} & Partial<PhoneEnd>;

/** L'appli répond en 1,2 s au plus, et l'ouverture du micro est rapide. */
const START_MS = 4000;
/** Relecture par la machine maison, 90 s au plus côté appli : au-delà, l'appli a disparu. */
const END_MS = 100_000;

export function startPhoneDictation(on: {
  text: (text: string) => void;
  end: (end: PhoneEnd) => void;
}): Promise<PhoneDictation | null> {
  const id = Array.from(crypto.getRandomValues(new Uint8Array(8)), (b) =>
    b.toString(16).padStart(2, '0')
  ).join('');
  const page = window as unknown as { __novaDictation?: string };
  return new Promise((resolve) => {
    let started = false;
    let over = false;
    let last = '';
    let timer = 0;
    const finish = () => {
      over = true;
      window.clearTimeout(timer);
      window.removeEventListener('nova-shell', listener);
      if (page.__novaDictation === id) delete page.__novaDictation;
    };
    const end = (e: PhoneEnd) => {
      if (over) return;
      finish();
      if (started) on.end(e);
      else resolve(null);
    };
    const begin = () => {
      if (started) return;
      started = true;
      window.clearTimeout(timer);
      resolve({
        stop: () => {
          if (over) return;
          shellDictate('stop', id);
          window.clearTimeout(timer);
          timer = window.setTimeout(
            () => end({ text: last, sure: false, error: 'pas de réponse', cancelled: false }),
            END_MS
          );
        },
        cancel: () => {
          if (over) return;
          finish();
          shellDictate('cancel', id);
        },
      });
    };
    const listener = (e: Event) => {
      const d = (e as CustomEvent<Detail>).detail;
      if (over || !d || (d.id ?? d.data?.id) !== id) return;
      if (d.action === 'dictate') {
        if (d.ok) begin();
        else end({ text: '', sure: false, error: '', cancelled: true });
      } else if (d.action === 'dictate-text' && d.text) {
        begin();
        last = d.text;
        on.text(d.text);
      } else if (d.action === 'dictate-end') {
        end({
          text: String(d.text ?? '').trim(),
          sure: d.sure === true,
          error: String(d.error ?? ''),
          cancelled: d.cancelled === true,
        });
      }
    };
    // L'appli vérifie chaque seconde que la page attend toujours : rechargée, le micro est rendu.
    page.__novaDictation = id;
    window.addEventListener('nova-shell', listener);
    timer = window.setTimeout(() => {
      finish();
      shellDictate('cancel', id);
      resolve(null);
    }, START_MS);
    if (!shellDictate('start', id)) {
      finish();
      resolve(null);
    }
  });
}
