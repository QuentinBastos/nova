// Service worker de Nova Studio : notifications (rappels de la todo, alertes) et page « Nova injoignable ».
// Pas de cache : le Studio parle à un backend local, une page périmée servirait des données fausses. Quand la
// machine maison ne répond pas (Tailscale coupé sur le téléphone, machine éteinte), une page de Nova remplace
// l'erreur du navigateur.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()));

const ICON = '/icons/nova-192.png';
// Petite icône de la barre d'état d'Android : silhouette blanche sur fond transparent (Android n'en garde que
// la forme ; une icône en couleurs y devient un carré).
const BADGE = '/icons/nova-badge.png';
// Même origine que l'appli : Next relaie /backend/* vers le backend local (next.config.ts).
const TODO_API = '/backend/api/todos/';

// ------------------------------------------------------------------ page « Nova injoignable »
// Seulement pour l'ouverture d'une page (navigation) : les appels à l'API gardent leurs erreurs, que le Studio
// affiche déjà. Rien n'est mis en cache : la page est écrite ici, planète comprise.
const PLANET =
  '<svg viewBox="0 0 1024 1024" width="88" height="88" aria-hidden="true"><circle cx="512" cy="512" r="500" fill="#16205C"/>' +
  '<g transform="translate(512 512) scale(1.05)"><g transform="rotate(-20)"><path d="M-330 0 A330 96 0 0 1 330 0" fill="none" stroke="#FF8A3D" stroke-width="46" stroke-linecap="round"/></g>' +
  '<circle r="190" fill="#FFFFFF"/><g transform="rotate(-20)"><path d="M330 0 A330 96 0 0 1 -330 0" fill="none" stroke="#FF8A3D" stroke-width="46" stroke-linecap="round"/></g></g></svg>';
// Ouvre l'appli Tailscale d'Android (Play Store si elle n'est pas installée).
const TAILSCALE_ANDROID =
  'intent://#Intent;action=android.intent.action.MAIN;category=android.intent.category.LAUNCHER;package=com.tailscale.ipn;end';

function offlinePage(kind) {
  const machineDown = kind === 'down';
  const title = machineDown ? 'Nova ne répond pas' : 'Nova injoignable';
  const lead = machineDown
    ? 'La machine maison est joignable, mais Nova n’y tourne pas en ce moment (redémarrage, mise à jour ou service arrêté).'
    : 'Tailscale est-il activé sur ce téléphone ? Nova passe par Tailscale pour joindre la machine maison.';
  const help = machineDown
    ? 'Réessaie dans une minute. Si ça dure, regarde la machine maison (Nova.app, ou le panneau Machines).'
    : 'Active Tailscale puis réessaie. Pour ne plus y penser : Paramètres d’Android, Réseau et Internet, VPN, ' +
      'roue dentée de Tailscale, « VPN permanent ». Si Tailscale est déjà actif, la machine maison est peut-être éteinte.';
  const isAndroid = /Android/i.test((self.navigator && self.navigator.userAgent) || '');
  const open =
    !machineDown && isAndroid
      ? `<a class="btn primary" href="${TAILSCALE_ANDROID}">Ouvrir Tailscale</a>`
      : '';
  const html = `<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#000000"><title>${title}</title>
<style>
  :root { color-scheme: dark; }
  body { margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center;
    background: #000; color: #f5f5f7; font: 16px/1.45 -apple-system, system-ui, 'Segoe UI', Roboto, sans-serif; }
  main { max-width: 26rem; padding: 2rem 1.5rem; text-align: center; }
  h1 { font-size: 1.5rem; margin: 1.25rem 0 .5rem; }
  p { margin: .5rem 0; color: #c7c7cc; }
  p.help { font-size: .9rem; color: #8e8e93; }
  .actions { display: flex; flex-direction: column; gap: .75rem; margin-top: 1.5rem; }
  .btn { display: block; padding: .85rem 1rem; border-radius: 999px; font-weight: 600; text-decoration: none;
    border: 0; font-size: 1rem; cursor: pointer; background: #2c2c2e; color: #0a84ff; }
  .btn.primary { background: #0a84ff; color: #fff; }
</style></head><body><main>
${PLANET}<h1>${title}</h1><p>${lead}</p><p class="help">${help}</p>
<div class="actions">${open}<button class="btn${open ? '' : ' primary'}" onclick="location.reload()">Réessayer</button></div>
</main></body></html>`;
  return new Response(html, {
    status: 503,
    headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' },
  });
}

self.addEventListener('fetch', (event) => {
  if (event.request.mode !== 'navigate') return;
  event.respondWith(
    fetch(event.request).then(
      // tailscale serve répond 502 quand l'interface de Nova est arrêtée sur la machine maison.
      (response) =>
        response.status === 502 || response.status === 504 ? offlinePage('down') : response,
      () => offlinePage('unreachable')
    )
  );
});

self.addEventListener('push', (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch {
    data = { title: 'Nova', body: event.data ? event.data.text() : '' };
  }
  const todoId = Number.isInteger(data.todo_id) ? data.todo_id : null;
  // Pastille de l'icône mise à jour même appli fermée (le compte vient du serveur).
  if (Number.isInteger(data.badge) && self.navigator.setAppBadge) {
    const set =
      data.badge > 0 ? self.navigator.setAppBadge(data.badge) : self.navigator.clearAppBadge();
    event.waitUntil(set.catch(() => {}));
  }
  event.waitUntil(
    self.registration.showNotification(data.title || 'Nova', {
      body: data.body || '',
      tag: data.tag || undefined,
      // Même étiquette (résumé du matin, ticket #n) : la nouvelle remplace l'ancienne. Sans renotify,
      // elle arrive sans son ni bandeau. renotify sans étiquette lève une erreur, d'où le garde.
      renotify: Boolean(data.tag),
      icon: ICON,
      badge: BADGE,
      data: { url: data.url || '/', todoId },
      // Un rappel de la todo se traite depuis la notification, sans ouvrir l'appli.
      actions:
        todoId !== null
          ? [
              { action: 'todo-done', title: 'Fait' },
              { action: 'todo-snooze', title: 'Reporter 1 h' },
            ]
          : [],
    })
  );
});

async function patchTodo(id, body) {
  const r = await fetch(TODO_API + id, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!r.ok) {
    const err = new Error(String(r.status));
    err.status = r.status;
    throw err;
  }
}

async function todoAction(action, notification) {
  const id = notification.data && notification.data.todoId;
  if (id === null || id === undefined) return;
  const body = action === 'todo-done' ? { done: true } : { snooze_minutes: 60 }; // heure calculée par le Mac, pas par le téléphone
  try {
    await patchTodo(id, body);
  } catch (err) {
    // Nova ne répond pas, ou cet appareil a été retiré : on le dit plutôt que de laisser croire que
    // c'est fait.
    const unpaired = Boolean(err && err.status === 401);
    if (unpaired) {
      // Appareil retiré : il ne peut plus rien traiter, inutile de recevoir encore des rappels.
      await self.registration.pushManager
        .getSubscription()
        .then((sub) => sub && sub.unsubscribe())
        .catch(() => {});
    }
    await self.registration.showNotification('Rappel non mis à jour', {
      body: unpaired
        ? `${notification.body || 'La tâche'} : cet appareil n'est plus appairé à Nova. Ouvre l'appli et entre un code d'appairage.`
        : `${notification.body || 'La tâche'} : Nova est injoignable, réessaie depuis l'appli.`,
      tag: notification.tag || undefined,
      icon: ICON,
      badge: BADGE,
      data: { url: (notification.data && notification.data.url) || '/', todoId: null },
    });
  }
}

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  if (event.action === 'todo-done' || event.action === 'todo-snooze') {
    event.waitUntil(todoAction(event.action, event.notification));
    return;
  }
  const url = (event.notification.data && event.notification.data.url) || '/';
  event.waitUntil(
    (async () => {
      const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
      for (const client of windows) {
        if (new URL(client.url).origin === self.location.origin) {
          client.postMessage({ type: 'nova-open', url });
          return client.focus();
        }
      }
      return self.clients.openWindow(url);
    })()
  );
});
