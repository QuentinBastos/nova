// Dictée en direct : pendant qu'on parle, l'enregistrement est transcrit encore et encore par la machine maison, et
// le texte s'écrit au fur et à mesure. Aucune dépendance : testable seul.

export type LiveReply = { segments: { end: number; text: string }[]; duration: number };

/** Au-delà, les phrases finies ne sont plus retranscrites : chaque essai reste rapide pendant une longue dictée. */
const WINDOW_S = 10;

export class LiveText {
  /** Seconde à partir de laquelle transcrire : ce qui précède est écrit pour de bon. */
  from = 0;
  private kept = '';
  private shown = '';

  /** Texte à montrer après une réponse. Une réponse vide (souffle, blanc) n'efface pas ce qui est déjà écrit. */
  take(reply: LiveReply): string {
    const parts = reply.segments.filter((s) => s.text.trim());
    if (!parts.length) return this.shown;
    if (parts.length > 1 && reply.duration - this.from > WINDOW_S) {
      // La dernière phrase peut encore changer (mot coupé) : elle reste à retranscrire.
      const done = parts.splice(0, parts.length - 1);
      this.kept = join(this.kept, ...done.map((s) => s.text));
      this.from = done[done.length - 1].end;
    }
    // « … » à la fin d'une phrase pas finie : ajouté par Whisper, il clignoterait.
    this.shown = join(this.kept, ...parts.map((s) => s.text)).replace(/\s*(?:\.{2,}|…)$/, '');
    return this.shown;
  }
}

export function join(...parts: string[]): string {
  return parts
    .map((p) => p.trim())
    .filter(Boolean)
    .join(' ');
}

/**
 * Attente avant l'essai suivant (ms) ; null : plus d'essai. De plus en plus espacés pendant une longue dictée (tout
 * l'enregistrement repart à chaque fois), et arrêtés si la machine est trop lente (sans GPU) : ils retarderaient la
 * transcription finale. Le premier essai, qui charge le modèle, ne compte pas.
 */
export function nextTry(tookMs: number, elapsedMs: number, tries: number): number | null {
  if (tries > 1 && tookMs > 3500) return null;
  return Math.max(400, Math.round(elapsedMs * 0.03));
}
