// Fin de phrase en conversation vocale : on écoute le volume du micro par tranches de 100 ms.
// - Parole : une tranche plus forte que le bruit de fond. Le bruit de fond est le plus bas volume des deux dernières
//   secondes (les blancs entre les mots y passent), jamais mesuré une fois pour toutes au début : on parle souvent
//   dès que le micro s'ouvre. La première seconde n'est comptée qu'une fois ce bruit connu.
// - Fin : 1,3 s de silence après au moins 0,3 s de parole. Rien dit en 7 s : abandon (rien n'est envoyé).

export const STEP_MS = 100;
const WINDOW = 20; // 2 s
const MIN_LEVEL = 0.02; // en dessous, jamais de la parole (pièce calme, micro des écouteurs)
const SPEECH_MS = 300;
const END_SILENCE_MS = 1300;
const GIVE_UP_MS = 7000;

export type Verdict = 'listening' | 'done' | 'nothing';

export class SilenceWatch {
  private recent: number[] = [];
  private spokenMs = 0;
  private quietMs = 0;
  private elapsedMs = 0;

  /** Volume (RMS, 0 à 1) d'une tranche de 100 ms : où en est la phrase. */
  feed(rms: number): Verdict {
    this.elapsedMs += STEP_MS;
    this.recent.push(rms);
    if (this.recent.length > WINDOW) this.recent.shift();
    // La première seconde sert à connaître le bruit de fond : sans lui, une rue bruyante passait pour de la parole
    // (et Whisper peut inventer du texte dans du bruit). L'enregistrement, lui, garde tout.
    if (this.recent.length < WINDOW / 2) return 'listening';
    const threshold = Math.max(MIN_LEVEL, Math.min(...this.recent) * 2.5);
    if (this.recent.length === WINDOW / 2 && this.elapsedMs === (WINDOW / 2) * STEP_MS) {
      // Fin de la première seconde : elle est comptée maintenant, avec le bruit de fond connu (un « oui » dit
      // aussitôt n'est pas perdu).
      for (const level of this.recent) {
        if (level > threshold) {
          this.spokenMs += STEP_MS;
          this.quietMs = 0;
        } else this.quietMs += STEP_MS;
      }
    } else if (rms > threshold) {
      this.spokenMs += STEP_MS;
      this.quietMs = 0;
    } else {
      this.quietMs += STEP_MS;
    }
    if (this.spokenMs >= SPEECH_MS && this.quietMs >= END_SILENCE_MS) return 'done';
    if (this.spokenMs < SPEECH_MS && this.elapsedMs >= GIVE_UP_MS) return 'nothing';
    return 'listening';
  }
}

/** Volume RMS d'un échantillon du micro. */
export function rmsOf(buf: Float32Array): number {
  let sum = 0;
  for (const v of buf) sum += v * v;
  return Math.sqrt(sum / buf.length);
}
