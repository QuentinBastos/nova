'use client';

/** Appelle `run` quand la page revient à l'écran après au moins `awayMs` cachée. Android garde l'appli en mémoire
 *  des jours entiers : la rouvrir ne recharge pas la page, seul ce retour la signale. Rend de quoi arrêter. */
export function onReopen(awayMs: number, run: () => void): () => void {
  let hiddenAt = document.visibilityState === 'hidden' ? Date.now() : null;
  const listener = () => {
    if (document.visibilityState === 'hidden') {
      hiddenAt ??= Date.now();
      return;
    }
    const away = hiddenAt === null ? 0 : Date.now() - hiddenAt;
    hiddenAt = null;
    if (away >= awayMs) run();
  };
  document.addEventListener('visibilitychange', listener);
  return () => document.removeEventListener('visibilitychange', listener);
}
