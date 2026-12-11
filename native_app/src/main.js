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
    show('offline');
    if (!timer) timer = setInterval(check, 2000);
  }

  function check() {
    if (busy || !state.server || document.visibilityState !== 'visible') return Promise.resolve();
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

  $('setup-form').addEventListener('submit', function (event) {
    event.preventDefault();
    invoke('set_server', { address: $('address').value })
      .then(connect)
      .catch(function (message) {
        $('setup-error').textContent = String(message);
        $('setup-error').hidden = false;
      });
  });
  $('setup-cancel').addEventListener('click', function () {
    show('connecting');
    check();
  });
  $('retry').addEventListener('click', function () {
    var button = $('retry');
    button.disabled = true;
    button.textContent = 'Essai…';
    check().finally(function () {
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
    return check();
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
