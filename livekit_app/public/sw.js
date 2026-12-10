// Service worker de Nova Studio : uniquement les notifications (rappels de la todo).
// Pas de cache : le Studio parle à un backend local, une page périmée servirait des données fausses.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()));

const ICON = '/icons/nova-192.png';
// Petite icône de la barre d'état d'Android : silhouette blanche sur fond transparent (Android n'en garde que
// la forme ; une icône en couleurs y devient un carré).
const BADGE = '/icons/nova-badge.png';
// Même origine que l'appli : Next relaie /backend/* vers le backend local (next.config.ts).
const TODO_API = '/backend/api/todos/';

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
    const set = data.badge > 0 ? self.navigator.setAppBadge(data.badge) : self.navigator.clearAppBadge();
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
  const body =
    action === 'todo-done'
      ? { done: true }
      : { snooze_minutes: 60 }; // heure calculée par le Mac, pas par le téléphone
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
