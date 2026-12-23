// Une réponse refusée sans message du backend : une phrase en français au lieu de « Erreur 500 ». Le code reste entre
// parenthèses, pour le dépannage. `capital` : en début de phrase (message seul) ; sinon après « … impossible : ».

/** Phrase pour une réponse HTTP refusée sans détail. */
export function httpMessage(status: number, capital = false): string {
  const text =
    status === 401 || status === 403
      ? 'accès refusé : cet appareil n’est peut-être plus appairé'
      : status === 404
        ? 'introuvable sur la machine maison'
        : status === 408 || status === 504
          ? 'Nova a mis trop de temps à répondre'
          : status === 413
            ? 'fichier trop gros'
            : status === 429
              ? 'trop de demandes à la fois, réessaie dans un instant'
              : status === 502 || status === 503
                ? 'Nova ne répond pas (redémarrage en cours ?)'
                : status >= 500
                  ? 'Nova a rencontré une erreur (voir son journal)'
                  : 'réponse inattendue de Nova';
  const out = `${text} (${status})`;
  return capital ? out.charAt(0).toUpperCase() + out.slice(1) : out;
}

/** Message montrable d'une erreur attrapée. Réseau coupé ou machine maison en veille (« Failed to fetch » sur
 *  Chrome, « Load failed » sur Safari, « NetworkError… » sur Firefox), délai dépassé, réponse qui n'est pas du JSON
 *  (page d'un relais) : une phrase en français. Un message déjà écrit par Nova ou par le Studio reste tel quel. */
export function errorText(e: unknown, capital = false): string {
  const err = e as { name?: string; message?: string } | null;
  const text =
    (e instanceof TypeError && /fetch|load failed|network/i.test(err?.message ?? '')) ||
    err?.name === 'TimeoutError'
      ? 'Nova injoignable, vérifie la connexion à la machine maison'
      : err?.name === 'AbortError'
        ? 'demande interrompue'
        : e instanceof SyntaxError
          ? 'réponse illisible de Nova'
          : err?.message || 'erreur inattendue';
  return capital ? text.charAt(0).toUpperCase() + text.slice(1) : text;
}
