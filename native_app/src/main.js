// Écran de démarrage de Nova Studio : trouve Nova, puis ouvre son interface dans la fenêtre de l'appli.
// Nova ne répond pas : « Nova injoignable », nouvel essai toutes les 2 secondes et dès que l'appli revient à
// l'écran (retour depuis Tailscale), sans rien recharger tant que Nova ne répond pas.
(function () {
  'use strict';
  var invoke = window.__TAURI__.core.invoke;
  var changing = new URLSearchParams(location.search).has('change');
  var state = { server: null, home: false, platform: '' };
  var timer = null;
  var busy = false;

  function $(id) {
    return document.getElementById(id);
  }

  function show(id) {
    ['connecting', 'setup', 'offline'].forEach(function (s) {
      $(s).hidden = s !== id;
    });
    document.querySelectorAll('.address').forEach(function (p) {
      p.textContent = state.server || '';
    });
  }

  function stopRetry() {
    if (timer) clearInterval(timer);
    timer = null;
  }

  function open() {
    stopRetry();
    location.replace(state.server);
  }

  function offline(kind) {
    var lead, help;
    if (state.home) {
      lead = "L'interface de Nova ne répond pas sur cette machine.";
      help = 'Allume Nova depuis Nova.app, dans la barre des menus (clic droit sur l’icône).';
    } else if (kind === 'down') {
      lead = 'La machine maison répond, mais l’interface de Nova est arrêtée.';
      help = 'Allume Nova sur la machine maison, depuis Nova.app.';
    } else {
      lead = 'Tailscale est-il activé sur cet appareil ?';
      help =
        'Active Tailscale puis réessaie. Si Tailscale est déjà actif, la machine maison est peut-être éteinte, ' +
        'ou l’adresse a changé.';
      if (state.platform === 'android') {
        help +=
          ' Pour ne plus y penser : Paramètres d’Android, Réseau et Internet, VPN, roue dentée de Tailscale, ' +
          '« VPN permanent ».';
      }
    }
    $('offline-lead').textContent = lead;
    $('offline-help').textContent = help;
    $('open-tailscale').hidden = state.home || kind === 'down';
    if (!timer) showSnapshot();
    show('offline');
    if (!timer) timer = setInterval(check, 2000);
  }

  // Les nouveaux essais attendent que l'appli soit à l'écran ; le premier (`first`) part tout de suite, même
  // lancée en arrière-plan (lien d'une notification, ouverture à la connexion) : sinon elle restait sur
  // « Connexion à Nova… » sans jamais réessayer.
  // Dernière copie des tâches d'Aujourd'hui, posée par la page de Nova (src-tauri/src/update.rs, « snapshot »).
  function showSnapshot() {
    invoke('snapshot')
      .then(function (s) {
        if (!s || !s.items) return;
        var list = $('snapshot-list');
        list.textContent = '';
        s.items.forEach(function (item) {
          var li = document.createElement('li');
          li.textContent = item.title;
          if (item.when) {
            var when = document.createElement('span');
            when.textContent = item.when;
            li.appendChild(when);
          }
          list.appendChild(li);
        });
        if (!s.items.length) {
          var none = document.createElement('li');
          none.textContent = 'Rien à faire.';
          list.appendChild(none);
        }
        var at = new Date(s.at * 1000);
        $('snapshot-at').textContent =
          'Copie du ' +
          at.toLocaleString('fr-FR', { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' }) +
          ' : ce qui a changé depuis n’y est pas.';
        $('snapshot').hidden = false;
      })
      .catch(function () {});
  }

  function check(first) {
    if (busy || !state.server || (!first && document.visibilityState !== 'visible')) return Promise.resolve();
    busy = true;
    return invoke('probe', { address: state.server })
      .then(function (result) {
        if (result === 'ok') open();
        else offline(result);
      })
      .catch(function () {
        offline('unreachable');
      })
      .finally(function () {
        busy = false;
      });
  }

  function setup(prefill) {
    stopRetry();
    $('address').value = prefill || '';
    $('setup-error').hidden = true;
    $('setup-cancel').hidden = !state.server;
    show('setup');
    $('address').focus();
  }

  // Nova est publiée sur le port 8430 (tailscale serve --https=8430). Une adresse saisie sans port qui ne répond
  // pas est essayée avec :8430, et gardée ainsi si Nova y répond.
  var NOVA_PORT = '8430';
  function withNovaPort(server) {
    try {
      var u = new URL(server);
      if (u.port) return null;
      u.port = NOVA_PORT;
      return u.origin + '/';
    } catch (e) {
      return null;
    }
  }

  $('setup-form').addEventListener('submit', function (event) {
    event.preventDefault();
    invoke('set_server', { address: $('address').value })
      .then(function (saved) {
        state.server = saved.server;
        show('connecting');
        return invoke('probe', { address: saved.server }).then(function (result) {
          var other = result === 'unreachable' ? withNovaPort(saved.server) : null;
          if (!other) return connect(saved);
          return invoke('probe', { address: other }).then(function (again) {
            if (again !== 'ok') return connect(saved);
            return invoke('set_server', { address: other }).then(connect);
          });
        });
      })
      .catch(function (message) {
        $('setup-error').textContent = String(message);
        $('setup-error').hidden = false;
      });
  });
  $('setup-cancel').addEventListener('click', function () {
    show('connecting');
    check(true);
  });
  $('retry').addEventListener('click', function () {
    var button = $('retry');
    button.disabled = true;
    button.textContent = 'Essai…';
    check(true).finally(function () {
      button.disabled = false;
      button.textContent = 'Réessayer';
    });
  });
  $('change').addEventListener('click', function () {
    setup(state.server);
  });
  $('open-tailscale').addEventListener('click', function () {
    invoke('open_tailscale');
  });
  document.addEventListener('visibilitychange', function () {
    if (timer) check();
  });

  function connect(saved) {
    state.server = saved.server;
    state.home = saved.home;
    show('connecting');
    return check(true);
  }

  invoke('start').then(function (s) {
    state.platform = s.platform;
    if (changing) {
      state.server = s.server;
      state.home = s.home;
      setup(s.server || s.suggested);
    } else if (s.server) {
      connect(s);
    } else if (s.suggested) {
      // Ordinateur : premier lancement sur la machine maison, l'adresse locale suffit (modifiable par le menu).
      invoke('set_server', { address: s.suggested }).then(connect);
    } else {
      setup('');
    }
  });
})();
