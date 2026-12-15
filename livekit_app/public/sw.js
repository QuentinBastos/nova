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
// Ouvre l'appli Tailscale d'Android sur sa liste d'appareils (interrupteur de connexion en haut). Chrome n'ouvre
// depuis une page qu'un lien que l'appli accepte du web (catégorie BROWSABLE) : « tailscale://navigate/… » en est
// un ; l'écran principal (MAIN, LAUNCHER) n'en est pas, Chrome passait alors par la fiche Play Store. Appli
// absente ou trop ancienne pour ce lien : Chrome ouvre la fiche Play Store de Tailscale.
const TAILSCALE_ANDROID =
  'intent://navigate/main/devices#Intent;scheme=tailscale;package=com.tailscale.ipn;end';

// Studio ouvert sur la machine maison elle-même (Nova.app, navigateur local) : Tailscale n'y est pour rien,
// un refus de connexion veut dire que l'interface de Nova est arrêtée.
function onHomeMachine() {
  const host = String((self.location && self.location.hostname) || '').replace(/^\[|\]$/g, '');
  return host === 'localhost' || host === '::1' || /^127\./.test(host);
}

// Une notification touchée pendant que cette page est affichée : on va à la page visée (ticket,
// conversation) au lieu de rester ici. Seulement sur la même origine.
const FOLLOW_NOTIFICATION = `<script>
if (navigator.serviceWorker) {
  navigator.serviceWorker.addEventListener('message', function (e) {
    var d = e.data;
    if (!d || d.type !== 'nova-open' || typeof d.url !== 'string') return;
    try {
      var u = new URL(d.url, location.href);
      if (u.origin === location.origin) location.href = u.href;
    } catch (err) {}
  });
  if (navigator.serviceWorker.startMessages) navigator.serviceWorker.startMessages();
}
</script>`;

// Nouvel essai tout seul : dès que la page revient à l'écran (retour depuis Tailscale), puis toutes les 2 secondes
// tant qu'elle reste affichée. Une requête légère (HEAD, hors service worker) vérifie que Nova répond ; la page
// ne se recharge qu'à ce moment-là. Rien n'est tenté quand l'appli est en arrière-plan.
const AUTO_RETRY = `<script>
(function () {
  var timer = null, busy = false;
  function probe() {
    if (busy || document.visibilityState !== 'visible') return;
    busy = true;
    var ctrl = window.AbortController ? new AbortController() : null;
    var limit = setTimeout(function () { if (ctrl) ctrl.abort(); }, 4000);
    fetch(location.href, { method: 'HEAD', cache: 'no-store', signal: ctrl ? ctrl.signal : undefined })
      .then(function (r) { if (r.ok) location.reload(); })
      .catch(function () {})
      .then(function () { clearTimeout(limit); busy = false; });
  }
  function start() { if (!timer) timer = setInterval(probe, 2000); probe(); }
  function stop() { clearInterval(timer); timer = null; }
  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'visible') start(); else stop();
  });
  window.addEventListener('online', probe);
  window.addEventListener('pageshow', start);
  start();
})();
</script>`;

// kind : 'unreachable' (rien ne répond), 'down' (tailscale serve répond, Nova non), 'local' (machine maison).
function offlinePage(kind) {
  const ua = (self.navigator && self.navigator.userAgent) || '';
  const isAndroid = /Android/i.test(ua);
  const isIos = /iPhone|iPad|iPod/i.test(ua);
  const isMac = /Macintosh/i.test(ua) && !isIos;
  const device = isAndroid || /iPhone|iPod/i.test(ua) ? 'ce téléphone' : 'cet appareil';
  const title = kind === 'unreachable' ? 'Nova injoignable' : 'Nova ne répond pas';
  let lead;
  let help;
  if (kind === 'local') {
    lead =
      'L’interface de Nova ne tourne pas sur cette machine en ce moment (redémarrage, mise à jour ou service arrêté).';
    help = `Réessaie dans une minute. Si ça dure, relance Nova sur cette machine${isMac ? ' (Nova.app)' : ''}.`;
  } else if (kind === 'down') {
    lead =
      'La machine maison est joignable, mais Nova n’y tourne pas en ce moment (redémarrage, mise à jour ou service arrêté).';
    help =
      'Réessaie dans une minute. Si ça dure, relance Nova sur la machine maison (Nova.app sur un Mac).';
  } else {
    lead = `Tailscale est-il activé sur ${device} ? Nova passe par Tailscale pour joindre la machine maison.`;
    const always = isAndroid
      ? ' Si la fiche Play Store de Tailscale s’ouvre à la place, mets Tailscale à jour.' +
        ' Pour ne plus y penser : Paramètres d’Android, Réseau et Internet, VPN, roue dentée de Tailscale, « VPN permanent ».'
      : isIos
        ? ' Pour ne plus y penser : dans Tailscale, réglages, « VPN On Demand ».'
        : '';
    help = `Active Tailscale puis réessaie.${always} Si Tailscale est déjà actif, la machine maison est peut-être éteinte.`;
  }
  const open =
    kind === 'unreachable' && isAndroid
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
  .actions { display: flex; flex-direction: column; gap: .75rem; margin: 1.5rem 0 1rem; }
  .btn { display: block; padding: .85rem 1rem; border-radius: 999px; font-weight: 600; text-decoration: none;
    border: 0; font-size: 1rem; cursor: pointer; background: #2c2c2e; color: #0a84ff; }
  .btn.primary { background: #0a84ff; color: #fff; }
</style></head><body><main>
${PLANET}<h1>${title}</h1><p>${lead}</p><p class="help">${help}</p>
<div class="actions">${open}<button class="btn${open ? '' : ' primary'}" onclick="location.reload()">Réessayer</button></div>
<p class="help">La page se recharge toute seule dès que Nova répond.</p>
</main>${FOLLOW_NOTIFICATION}${AUTO_RETRY}</body></html>`;
  return new Response(html, {
    status: 503,
    headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' },
  });
}

self.addEventListener('fetch', (event) => {
  if (event.request.mode !== 'navigate') return;
  const home = onHomeMachine();
  event.respondWith(
    fetch(event.request).then(
      // tailscale serve répond 502 quand l'interface de Nova est arrêtée sur la machine maison.
      (response) =>
        response.status === 502 || response.status === 504
          ? offlinePage(home ? 'local' : 'down')
          : response,
      () => offlinePage(home ? 'local' : 'unreachable')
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
  // Heure du report calculée par le Mac, pas par le téléphone. from_notification : sans effet si la tâche répétée a
  // été cochée ailleurs depuis (la notification parle d'une fois passée).
  const body =
    action === 'todo-done'
      ? { done: true, from_notification: true }
      : { snooze_minutes: 60, from_notification: true };
  try {
    await patchTodo(id, body);
  } catch (err) {
    // Tâche supprimée entre-temps (404) : rien à faire, la notification se ferme sans message.
    if (err && err.status === 404) return;
    // Nova ne répond pas, refuse la demande, ou cet appareil a été retiré : on le dit plutôt que de laisser
    // croire que c'est fait.
    const unpaired = Boolean(err && err.status === 401);
    const refused = Boolean(err && (err.status === 400 || err.status === 422));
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
        : refused
          ? `${notification.body || 'La tâche'} : Nova a refusé la demande, ouvre la tâche dans l'appli.`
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
