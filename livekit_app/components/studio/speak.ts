'use client';

// Réponse de Nova lue à voix haute (conversation vocale, écouteurs) : la voix de la machine maison (Kokoro,
// /api/voice/tts), sinon celle du navigateur (speechSynthesis), sinon rien (la réponse reste écrite).

const MAX_CHARS = 700;

let current: HTMLAudioElement | null = null;
let currentUrl: string | null = null;
let finish: (() => void) | null = null;

/** Texte à lire : sans Markdown, sans blocs de code ni adresses, coupé à la fin d'une phrase. */
export function speakable(markdown: string): string {
  let t = markdown
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/`([^`]*)`/g, '$1')
    .replace(/!\[[^\]]*\]\([^)]*\)/g, ' ')
    .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/https?:\/\/\S+/g, ' ')
    .replace(/^\s{0,3}(#{1,6}|[-*+]|\d+[.)])\s+/gm, '')
    .replace(/[*_~>|]/g, '')
    .replace(/\s+/g, ' ')
    .trim();
  if (t.length > MAX_CHARS) {
    const cut = t.slice(0, MAX_CHARS);
    const end = Math.max(cut.lastIndexOf('. '), cut.lastIndexOf('! '), cut.lastIndexOf('? '));
    t = end > MAX_CHARS / 3 ? cut.slice(0, end + 1) : `${cut.slice(0, cut.lastIndexOf(' '))}…`;
  }
  return t;
}

/** La réponse attend une réponse (elle finit par une question) : la conversation vocale réécoute ; sinon elle se
 *  coupe, comme Siri. */
export function expectsAnswer(text: string): boolean {
  return /\?[\s»"”')\]]*$/.test(speakable(text));
}

/** Arrête la lecture en cours (bouton « Terminer », nouvelle conversation). */
export function stopSpeaking(): void {
  current?.pause();
  if (typeof window !== 'undefined') window.speechSynthesis?.cancel();
  finish?.();
}

function cleanup() {
  if (currentUrl) URL.revokeObjectURL(currentUrl);
  current = null;
  currentUrl = null;
  finish = null;
}

/** Lit `text` ; vrai si une voix l'a lu jusqu'au bout (ou jusqu'à « Terminer »), faux si aucune voix n'a pu. */
export async function speak(text: string): Promise<boolean> {
  const words = speakable(text);
  if (!words) return true;
  stopSpeaking();
  try {
    const r = await fetch('/backend/api/voice/tts', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: words }),
    });
    if (r.ok) {
      currentUrl = URL.createObjectURL(await r.blob());
      const audio = new Audio(currentUrl);
      current = audio;
      return await new Promise<boolean>((resolve) => {
        finish = () => {
          cleanup();
          resolve(true);
        };
        audio.onended = () => finish?.();
        audio.onerror = () => {
          cleanup();
          resolve(false);
        };
        audio.play().catch(() => {
          cleanup();
          resolve(false);
        });
      });
    }
  } catch {
    /* Nova injoignable : la voix du navigateur, si elle existe */
  }
  const synth = typeof window !== 'undefined' ? window.speechSynthesis : undefined;
  if (!synth || typeof SpeechSynthesisUtterance === 'undefined') return false;
  return new Promise<boolean>((resolve) => {
    const u = new SpeechSynthesisUtterance(words);
    u.lang = 'fr-FR';
    finish = () => {
      finish = null;
      resolve(true);
    };
    u.onend = () => finish?.();
    u.onerror = () => {
      finish = null;
      resolve(false);
    };
    synth.speak(u);
  });
}
