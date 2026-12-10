// En-tête X-Nova sur toutes les requêtes du Studio vers le backend : les routes sensibles qui ne
// reçoivent pas de JSON (services, réveil du PC, fichiers joints, arrêt d'un tour) le réclament,
// ce qu'une page tierce ne peut pas forger. Posé une fois, au chargement du Studio.
let installed = false;

export function installNovaHeader(): void {
  if (installed || typeof window === 'undefined') return;
  installed = true;
  const original = window.fetch.bind(window);
  window.fetch = (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    const path = url.startsWith(window.location.origin)
      ? url.slice(window.location.origin.length)
      : url;
    if (!path.startsWith('/backend/')) return original(input, init);
    const headers = new Headers(
      init?.headers ?? (input instanceof Request ? input.headers : undefined)
    );
    headers.set('X-Nova', '1');
    return original(input, { ...init, headers }).then((r) => {
      // Appareil non (ou plus) appairé : la porte d'entrée affiche l'écran du code.
      if (r.status === 401 && !path.startsWith('/backend/api/pair/')) {
        window.dispatchEvent(new Event('nova:unpaired'));
      }
      return r;
    });
  };
}
