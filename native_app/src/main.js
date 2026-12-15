// Écran de démarrage de Nova Studio : trouve Nova, puis ouvre son interface dans la fenêtre de l'appli.
// Nova ne répond pas : « Nova injoignable », nouvel essai toutes les 2 secondes et dès que l'appli revient à
// l'écran (retour depuis Tailscale), sans rien recharger tant que Nova ne répond pas.
// Sur téléphone, l'adresse peut venir d'un QR code (Réglages > Appareils) ; « Diagnostic » aide à distance.
(function () {
  'use strict';
  var invoke = window.__TAURI__.core.invoke;
  // Seulement sur téléphone (tauri-plugin-barcode-scanner, permission : src-tauri/capabilities/mobile.json).
  var scanner = window.__TAURI__.barcodeScanner;
  var params = new URLSearchParams(location.search);
  var changing = params.has('change');
  var state = { server: null, home: false, platform: '' };
  var timer = null;
  var busy = false;
  var current = '';
  // Code d'appairage d'un QR code scanné : donné une seule fois à la page de Nova (#pair=…), jamais enregistré.
  var pairCode = null;

  function $(id) {
    return document.getElementById(id);
  }

  function show(id) {
    current = id;
    ['connecting', 'setup', 'offline', 'diagnostic'].forEach(function (s) {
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
    var url = state.server + (pairCode ? '#pair=' + pairCode : '');
    pairCode = null;
    location.replace(url);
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
    if (!state.home && kind !== 'down' && state.platform === 'android') {
      // Un autre VPN (celui de Google, d'un antivirus) a pris la place de Tailscale : le dire, au lieu de
      // laisser croire que Tailscale est actif.
      invoke('other_vpn')
        .then(function (other) {
          if (!other) return;
          $('offline-lead').textContent = 'Un autre VPN a pris la place de Tailscale.';
          $('offline-help').textContent =
            'Android ne garde qu’un VPN à la fois. Coupe l’autre (par exemple le VPN de Google : ' +
            'Paramètres d’Android, Réseau et Internet, VPN), puis ouvre Tailscale et active-le.';
        })
        .catch(function () {});
    }
    $('open-tailscale').hidden = state.home || kind === 'down';
    if (!timer) showSnapshot();
    show('offline');
    if (!timer) timer = setInterval(check, 2000);
  }

  // Dernière copie des tâches d'Aujourd'hui, posée par la page de Nova (src-tauri/src/update.rs, « snapshot »), et
  // changements faits ici hors connexion (src-tauri/src/offline.rs) : une tâche cochée est barrée, une tâche
  // ajoutée attend. La page de Nova les envoie à son prochain chargement.
  var today = { copy: null, queue: [] };

  function showSnapshot() {
    Promise.all([
      invoke('snapshot').catch(function () {
        return null;
      }),
      invoke('queue_list').catch(function () {
        return [];
      }),
    ]).then(function (got) {
      today.copy = got[0] && got[0].items ? got[0] : null;
      today.queue = got[1] || [];
      renderToday();
    });
  }

  // Réponse d'une commande de la file : la file à jour, ou un refus à dire (file pleine, titre vide).
  function queueChanged(call) {
    return call
      .then(function (queue) {
        today.queue = queue;
        $('today-error').hidden = true;
      })
      .catch(function (e) {
        $('today-error').textContent = String(e);
        $('today-error').hidden = false;
      })
      .finally(renderToday);
  }

  function row(title, side) {
    var li = document.createElement('li');
    var label = document.createElement('label');
    label.appendChild(document.createTextNode(title));
    li.appendChild(label);
    if (side) li.appendChild(side);
    return li;
  }

  function sideText(text) {
    var span = document.createElement('span');
    span.textContent = text;
    return span;
  }

  function renderToday() {
    var list = $('snapshot-list');
    list.textContent = '';
    var checked = {};
    today.queue.forEach(function (c) {
      if (c.kind === 'done') checked[c.todo] = c.id;
    });
    var items = today.copy ? today.copy.items : [];
    items.forEach(function (item) {
      var li = row(item.title, item.when ? sideText(item.when) : null);
      // Une copie posée par un Nova plus ancien n'a pas le numéro des tâches : rien à cocher.
      if (item.id) {
        var queued = checked[item.id];
        var box = document.createElement('input');
        box.type = 'checkbox';
        box.checked = !!queued;
        box.setAttribute('aria-label', 'Fait');
        box.addEventListener('change', function () {
          queueChanged(
            queued
              ? invoke('queue_remove', { id: queued })
              : invoke('queue_done', { todo: item.id, title: item.title })
          );
        });
        li.firstChild.insertBefore(box, li.firstChild.firstChild);
        if (queued) li.className = 'done';
      }
      list.appendChild(li);
    });
    today.queue.forEach(function (c) {
      if (c.kind !== 'add') return;
      var side = document.createElement('span');
      side.textContent = 'en attente ';
      var drop = document.createElement('button');
      drop.type = 'button';
      drop.className = 'drop';
      drop.textContent = '×';
      drop.setAttribute('aria-label', 'Retirer');
      drop.addEventListener('click', function () {
        queueChanged(invoke('queue_remove', { id: c.id }));
      });
      side.appendChild(drop);
      var li = row(c.title, side);
      li.className = 'pending';
      list.appendChild(li);
    });
    if (today.copy && !list.children.length) list.appendChild(row('Rien à faire.'));
    // Sans copie (appli neuve, adresse changée, copie d'une appli plus ancienne), on dit pourquoi la liste est vide.
    var at = today.copy && new Date(today.copy.at * 1000);
    $('snapshot-at').textContent = at
      ? 'Copie du ' +
        at.toLocaleString('fr-FR', { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' }) +
        ' : ce qui a changé depuis n’y est pas.'
      : 'Pas encore de copie d’Aujourd’hui pour ce Nova : ouvre la todo une fois.';
    $('snapshot').hidden = false;
  }

  $('add-form').addEventListener('submit', function (event) {
    event.preventDefault();
    var field = $('add-title');
    queueChanged(invoke('queue_add', { title: field.value })).then(function () {
      if ($('today-error').hidden) field.value = '';
    });
  });

  // Les nouveaux essais attendent que l'appli soit à l'écran ; le premier (`first`) part tout de suite, même
  // lancée en arrière-plan (lien d'une notification, ouverture à la connexion) : sinon elle restait sur
  // « Connexion à Nova… » sans jamais réessayer.
  function check(first) {
    if (busy || !state.server || (!first && document.visibilityState !== 'visible')) return Promise.resolve();
    busy = true;
    return invoke('probe', { address: state.server })
      .then(function (result) {
        if (current === 'diagnostic') return; // réponse arrivée pendant le diagnostic : on y reste
        if (result === 'ok') open();
        else offline(result);
      })
      .catch(function () {
        if (current !== 'diagnostic') offline('unreachable');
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

  function save(address) {
    return invoke('set_server', { address: address }).then(function (saved) {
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
    });
  }

  function setupError(message) {
    $('setup-error').textContent = String(message);
    $('setup-error').hidden = false;
  }

  $('setup-form').addEventListener('submit', function (event) {
    event.preventDefault();
    pairCode = null;
    save($('address').value).catch(setupError);
  });

  // QR code de Réglages > Appareils (« <adresse de Nova>/#pair=123456 ») ou simple adresse : lu par l'appli
  // (read_qr), qui vérifie que c'est bien Nova qui répond à cette adresse (un autre QR code est refusé), puis même
  // chemin qu'une adresse saisie ; la page de Nova s'ouvre avec le code prérempli.
  var CAMERA_REFUSED =
    'L’appli n’a pas accès à l’appareil photo : autorise-le dans les réglages d’Android (Applis, Nova, ' +
    'Autorisations), ou entre l’adresse à la main.';
  var cancelled = false;
  function scanning(on) {
    document.documentElement.classList.toggle('scanning', on);
    $('scanning').hidden = !on;
  }
  function scan() {
    $('setup-error').hidden = true;
    cancelled = false;
    scanner
      .requestPermissions()
      .then(function (permission) {
        if (permission !== 'granted') throw new Error(CAMERA_REFUSED);
        scanning(true);
        return scanner.scan({ windowed: true, formats: [scanner.Format.QRCode] });
      })
      .then(function (result) {
        scanning(false);
        show('connecting');
        return invoke('read_qr', { text: result.content });
      })
      .then(function (scanned) {
        $('address').value = scanned.server;
        pairCode = scanned.code;
        return save(scanned.server);
      })
      .catch(function (e) {
        scanning(false);
        if (cancelled) return;
        show('setup');
        var message = e && e.message ? e.message : String(e);
        setupError(/permission/i.test(message) ? CAMERA_REFUSED : message);
      });
  }
  $('scan').addEventListener('click', scan);
  $('scan-cancel').addEventListener('click', function () {
    cancelled = true;
    scanning(false);
    scanner.cancel().catch(function () {});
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
  // Windows : fenêtre fermée, l'appli reste près de l'horloge et réveille la page chaque minute (src-tauri/src/tray.rs).
  // Sans ce réveil, « Nova injoignable » ne réessayait plus, la page de Nova ne se chargeait pas et aucune
  // notification n'arrivait. Laissée cachée sur le diagnostic, elle revient à Nova. Fenêtre cachée : dit par l'appli
  // (detail.hidden), document.hidden pouvant rester faux sous WebView2.
  window.addEventListener('nova-shell-tick', function (e) {
    if (timer) check(true);
    else if (current === 'diagnostic' && diagFrom !== 'setup' && state.server && e.detail && e.detail.hidden) {
      connect({ server: state.server, home: state.home });
    }
  });

  function connect(saved) {
    state.server = saved.server;
    state.home = saved.home;
    show('connecting');
    return check(true);
  }

  // ---------------------------------------------------------------- diagnostic
  // Ouvert depuis l'écran de démarrage, « Nova injoignable », le menu du Mac ou Réglages > Nova Studio
  // (?diagnostic=1). Les sections viennent de l'appli : la page les affiche et en fait le rapport, sans les
  // connaître.
  var diagFrom = '';
  var report = '';

  function openDiagnostic() {
    diagFrom = current === 'setup' ? 'setup' : '';
    stopRetry();
    $('diag-back').textContent = diagFrom === 'setup' ? 'Retour' : 'Revenir à Nova';
    show('diagnostic');
    runDiagnostic();
  }

  function runDiagnostic() {
    var list = $('diag-list');
    var at = new Date().toLocaleString('fr-FR', { dateStyle: 'long', timeStyle: 'short' });
    $('diag-at').textContent = 'Le ' + at;
    $('diag-copy').disabled = true;
    $('diag-copied').hidden = true;
    list.textContent = 'Vérification…';
    invoke('diagnostic')
      .then(function (sections) {
        list.textContent = '';
        // Sur Android, l'appli s'appelle « Nova » (nom sous son icône).
        var app = state.platform === 'android' ? 'l’appli Nova' : 'Nova Studio';
        var lines = ['Diagnostic de ' + app + ', le ' + at];
        sections.forEach(function (section) {
          var h2 = document.createElement('h2');
          h2.textContent = section.title;
          var dl = document.createElement('dl');
          lines.push('', section.title);
          section.lines.forEach(function (l) {
            var dt = document.createElement('dt');
            dt.textContent = l.label;
            var dd = document.createElement('dd');
            dd.textContent = l.value;
            dd.className = l.tone;
            dl.appendChild(dt);
            dl.appendChild(dd);
            lines.push('- ' + l.label + ' : ' + l.value);
          });
          list.appendChild(h2);
          list.appendChild(dl);
        });
        report = lines.join('\n') + '\n';
        $('diag-copy').disabled = false;
      })
      .catch(function (e) {
        list.textContent = 'Diagnostic impossible : ' + String(e);
      });
  }

  function copied(ok) {
    $('diag-copied').textContent = ok
      ? 'Rapport copié : colle-le dans un message.'
      : 'Copie impossible : envoie plutôt une capture de cette page.';
    $('diag-copied').hidden = false;
  }

  // Ancienne méthode si le presse-papiers moderne est refusé (vue web d'Android selon la version).
  function copyByHand(text) {
    var area = document.createElement('textarea');
    area.value = text;
    area.setAttribute('readonly', '');
    area.style.position = 'fixed';
    area.style.opacity = '0';
    document.body.appendChild(area);
    area.select();
    var ok = false;
    try {
      ok = document.execCommand('copy');
    } catch (e) {
      ok = false;
    }
    area.remove();
    return ok;
  }

  $('diag-copy').addEventListener('click', function () {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(report).then(
        function () {
          copied(true);
        },
        function () {
          copied(copyByHand(report));
        }
      );
    } else {
      copied(copyByHand(report));
    }
  });
  $('diag-refresh').addEventListener('click', runDiagnostic);
  $('diag-back').addEventListener('click', function () {
    if (diagFrom === 'setup') show('setup');
    else if (state.server) connect({ server: state.server, home: state.home });
    else setup('');
  });
  document.querySelectorAll('.diagnostic-open').forEach(function (button) {
    button.addEventListener('click', openDiagnostic);
  });

  invoke('start').then(function (s) {
    state.platform = s.platform;
    $('scan-block').hidden = !(scanner && s.platform === 'android');
    // Téléphone : jamais la machine maison, et l'appli refuse http (Tailscale en https seulement).
    $('home-hint').hidden = s.platform === 'android' || s.platform === 'ios';
    if (params.has('diagnostic')) {
      state.server = s.server;
      state.home = s.home;
      openDiagnostic();
    } else if (changing) {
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
