# Nova Studio : l'appli native (Mac, Windows, Android)

Nova Studio ouvre l'interface de Nova dans une vraie fenêtre d'appli, au lieu d'un onglet de navigateur ou
d'une appli web installée (PWA). Elle est faite avec [Tauri 2](https://tauri.app) (Rust) : une seule base de
code pour Mac, Windows et Android, et une appli de quelques Mo.

Sur Android, elle s'appelle « Nova » (nom sous son icône, dans les réglages et l'installateur d'Android), et ses
textes la nomment ainsi (`res/values/strings.xml`) ; sur Mac et Windows, « Nova Studio ». La section de Nova
qui la décrit pour tous les appareils garde le nom Réglages > Nova Studio.

**Prototype.** Elle marche, notifications comprises sur Android : aussitôt si la machine maison a un projet
Firebase, sinon relevées toutes les 15 minutes environ (voir [Notifications sur Android](#notifications-sur-android)).

## Ce qu'elle fait

- **Elle ne contient pas l'interface** : elle ouvre celle que sert la machine maison (`http://127.0.0.1:8430`
  sur la machine maison, l'adresse Tailscale ailleurs). Une mise à jour de Nova arrive donc partout sans
  réinstaller l'appli.
- **Écran de démarrage** : au premier lancement sur téléphone, elle demande l'adresse de Nova (celle que tu
  ouvres dans le navigateur, par exemple `https://ma-machine.ton-tailnet.ts.net:8430`). Sans port, si l'adresse
  ne répond pas, elle essaie seule le port 8430 de Nova. Sur un ordinateur, elle essaie d'abord
  `http://127.0.0.1:8430`.
- **QR code (Android)** : « Scanner le QR code » sur cet écran lit celui de Réglages > Appareils, sur un appareil
  déjà connecté à Nova (`<adresse de Nova>/#pair=123456`) : l'appli garde l'adresse, la vérifie (port 8430
  essayé au besoin, comme à la main), puis ouvre Nova avec le code d'appairage déjà rempli. Le code n'est jamais
  enregistré par l'appli. Une simple adresse de Nova en QR code marche aussi. Avant de garder l'adresse d'un QR
  code, l'appli vérifie que c'est bien Nova qui y répond (`/api/health`, port 8430 essayé au besoin) : un autre QR
  code (affiche, site : son adresse répond, mais pas Nova), qui ne se garde pas, ou l'appareil photo refusé, est
  dit en clair ; une erreur 5xx (serveur de Nova qui redémarre) compte comme une absence de réponse. Caméra par
  [tauri-plugin-barcode-scanner](https://v2.tauri.app/plugin/barcode-scanner/), permise aux seules pages locales
  de l'appli (`src-tauri/capabilities/mobile.json`).
- **Diagnostic** : une page de l'appli qui dit ce qui coince, pour aider quelqu'un à distance (« envoie-moi une
  capture de cette page ») : version et numéro de l'appli, système, adresse de Nova, réponse (ou interface
  arrêtée, ou injoignable) et en combien de temps, version de Nova (`/api/health`), genre d'adresse
  (Tailscale, cette machine, réseau local). Sur Android en plus : VPN actif, appli Tailscale installée, mode des
  notifications (Firebase, ou relevé toutes les 15 min et pourquoi), autorisation (sur Android 13 et plus,
  « pas encore demandée » tant que Nova ne s'est jamais chargé : l'appli pose la question à ce moment-là), Firebase
  dans l'appli, dernière relève et son résultat. Sur Windows en plus : icône près de l'horloge active, lancement à l'ouverture de session.
  « Copier le rapport » en fait un texte, sans aucun secret (ni clé, ni jeton, ni identifiant
  d'installation). Ouverte par le bouton « Diagnostic » de l'écran de démarrage et de « Nova injoignable », le
  menu Nova Studio > Diagnostic… du Mac, et Réglages > Nova Studio > « Diagnostic de l'appli » ; « Revenir à
  Nova » y ramène. Les lignes sont préparées par `src-tauri/src/diagnostic.rs` : une ligne de plus s'ajoute là
  seulement.
- **« Nova injoignable »** à la place de l'erreur du navigateur : nouvel essai toutes les 2 secondes et dès que
  l'appli revient à l'écran, bouton « Ouvrir Tailscale », bouton « Changer d'adresse ». Elle distingue Tailscale
  coupé, interface de Nova arrêtée (Tailscale répond 502) et machine maison elle-même. Elle montre aussi la
  dernière copie des tâches à faire (« Aujourd'hui, la dernière fois »), gardée par l'appli à chaque
  chargement de la todo ; sans copie pour ce Nova (appli neuve, adresse changée), une ligne le dit. Sur Windows, fenêtre fermée (cachée près de l'horloge), l'essai se fait chaque minute :
  l'appli réveille la page elle-même, et la page de Nova se charge dès qu'elle répond. Une notification, le widget,
  la tuile ou un raccourci touchés pendant ce temps laissent l'appli sur « Nova injoignable » (jamais la page
  d'erreur de la vue web) : leur page s'ouvre dès que Nova répond (`push::open_pending`).
- **Hors connexion, sur « Nova injoignable »** : cocher une tâche de cette copie (barrée) et en ajouter une
  (« Ajouter une tâche », listée « en attente », retirable par ×). L'appli garde ces changements dans
  `offline.json` (dossier de réglages de l'appli, 50 au plus, `src-tauri/src/offline.rs`) et laisse la page de
  Nova les envoyer avec ses requêtes habituelles (sur Android aussi, pour l'instant). Au chargement suivant de
  Nova, la page les demande à l'appli (adresse réservée `queue`), les applique (`POST /api/todos`,
  `PATCH /api/todos/{id}`), puis les acquitte (`queue-done`) : l'appli les retire. La copie d'Aujourd'hui et ces
  changements portent l'adresse du Nova d'où ils viennent : après « Changer d'adresse » (Nova réinstallé, celui
  de quelqu'un d'autre), ils ne sont ni montrés ni envoyés, les numéros de tâches n'étant pas ceux de l'autre base. La todo se recharge et une notice le dit (« 2 changements
  faits hors connexion envoyés à Nova »).
- **Les liens vers d'autres sites** (GitHub, documentation) s'ouvrent dans le navigateur, jamais dans la
  fenêtre de Nova.
- **Micro** pour la dictée (demandé à la première utilisation).
- **Dictée écrite par macOS (Mac, macOS 26 et plus)** : pendant qu'on dicte, la reconnaissance vocale de macOS écrit
  le texte presque mot à mot, sur le Mac (`src-tauri/src/listen.swift`, compilé par `build.rs` avec un Xcode 26 ou
  plus ; `listen.rs` parle à la page). La page enregistre de son côté et la machine maison relit une fois à la fin.
  Sans le modèle français, que l'appli demande à macOS à la première dictée, avant macOS 26 ou construite avec un
  Xcode plus ancien, la machine maison écrit le texte en direct, comme dans un navigateur.
- **Mac** : menu Nova Studio (Changer l'adresse de Nova, Diagnostic, Recharger ⌘R, plein écran). Quand elle est installée
  dans Applications, Nova.app (barre des menus) et ⌥Espace l'ouvrent à la place de la fenêtre Chrome, et une
  notification de Nova touchée ouvre sa page dans l'appli (adresse `nova-studio://open?path=/…`).
- **Android** : « Partager > Nova » depuis une autre appli ouvre la page de partage du Studio. Un lien ou un
  texte : ajouter à la todo, garder en mémoire, demander à Nova, comme la PWA. Des photos, vidéos, PDF ou
  documents (5 au plus, 50 Mo chacun) : l'appli les copie puis les envoie à Nova, même si tu la quittes ou
  si le réseau revient plus tard ; ensuite la page propose de les garder dans la
  mémoire (dossier Partages) ou de les joindre à un ticket ; sans suite, Nova les efface au bout de 24 heures.
- **Windows** : Nova Studio reste près de l'horloge (`src-tauri/src/tray.rs`). Fermer la fenêtre la cache
  seulement, pour que les notifications de Nova continuent d'arriver ; la première fois, une notification le
  dit. Clic sur l'icône : la fenêtre revient. Clic droit : « Ouvrir Nova Studio », « Lancer à l'ouverture de
  session » (case à cocher, sans droits administrateur ; c'est la ligne « Nova Studio » des applications au
  démarrage du Gestionnaire des tâches) et « Quitter », seul moyen de vraiment la fermer. La relancer (menu
  Démarrer, ouverture de session) ramène la fenêtre de celle qui tourne déjà au lieu d'en ouvrir une seconde.
  Les notifications sont relevées chaque minute par la page de Nova, que l'appli réveille elle-même (fenêtre
  cachée, WebView2 peut espacer les minuteries de la page ; cachée ou réduite sur « Nova injoignable » ou le
  diagnostic, la fenêtre réessaie aussi chaque minute et charge la page de Nova dès qu'elle répond) ; touchée tant qu'elle est à l'écran, une notification ouvre sa page dans
  l'appli (un chemin de Nova seulement, jamais un autre site ; voir « Limites »).
- **Android, appui long sur l'icône** : Aujourd'hui, Parler à Nova, Nouvelle conversation, Tickets, Todo (les
  mêmes que la PWA, `livekit_app/app/manifest.ts`).
- **Android, « Parler à Nova »** : une tuile des réglages rapides (à ajouter en modifiant les tuiles), un
  raccourci de l'icône, et **l'appui long sur le bouton des écouteurs** (commande vocale) ouvrent une conversation
  vocale (`/?new=chat&voice=1`) : le micro écoute, le message part quand tu te tais (1,3 s de silence), Nova répond
  en quelques phrases lues à voix haute (Kokoro sur la machine maison, sinon la voix du téléphone), puis écoute de
  nouveau. Un silence de 7 s ou « Terminer » y met fin. Choisie comme appli d'assistance (Réglages d'Android > Applis
  par défaut > Appli d'assistance numérique), Nova répond aussi au geste de l'assistant (`VoiceActivity.kt`). Selon
  les écouteurs, l'appui long peut rester réservé à leur propre appli ou à Google : à régler dans l'appli des
  écouteurs. Seuls la tuile, ce raccourci, ces deux gestes et l'appli elle-même lancent la conversation vocale : un
  lien venu d'une autre appli (Android, ou `nova-studio://` sur Mac) ouvre la conversation sans elle
  (`NovaPush.withoutVoice`).
- **Android, widget « Aujourd'hui »** sur l'écran d'accueil : la dernière copie des tâches à faire (celle de
  « Nova injoignable »), 5 au plus selon la hauteur du widget, avec leur échéance (en retard, en rouge ;
  aujourd'hui ; date) et l'heure de la copie. Sans tâche : « Rien à faire. » ; sans copie encore : « Ouvre Nova pour voir
  Aujourd'hui. ». Touché, il ouvre l'appli sur Aujourd'hui. Redessiné à chaque nouvelle copie (`today.json`,
  dans le dossier de données de l'appli, lu par `NovaWidget.kt`), à chaque changement d'adresse de Nova (la copie
  d'un autre Nova n'est pas montrée) et toutes les heures ; clair ou sombre comme le
  téléphone, redimensionnable.

Les pages de Nova n'ont aucun accès natif : seules les pages locales de l'appli (`src/`) appellent ses
commandes (`src-tauri/capabilities/default.json`).

## Mise à jour

L'interface se met à jour avec Nova (elle est servie par la machine maison). L'appli elle-même se met à jour
ainsi, sans rendre le dépôt public : la machine maison la construit et la distribue par Tailscale.

- **Construction** : `scripts/build_native.sh` construit l'APK Android et, si Nova Studio est installée dans
  Applications, l'appli Mac (mise à sa place, l'ancienne gardée en `Nova Studio.app.old`). L'installateur
  Windows se construit dans la CI GitHub (`.github/workflows/native-windows.yml`, seulement quand `native_app/`
  change) : avec `gh` connecté sur la machine maison, le script le récupère pour les mêmes sources (en
  attendant la CI au besoin, 40 minutes au plus, puis nouvel essai à la vérification suivante). La CI construit
  aussi l'APK Android et passe les tests Kotlin de l'appli (`.github/workflows/native-android.yml`, mêmes
  conditions) : une vérification seulement, sans clé ni Firebase ; l'APK distribué reste celui de la machine
  maison. Une mise à jour de Nova qui touche `native_app/` la lance toute seule en arrière-plan, et
  Réglages > Nova Studio a un bouton
  « Reconstruire Nova Studio » (refusé pendant une mise à jour de Nova, qui change ses sources). Le résultat est décrit dans `~/.nova/native/manifest.json` (version, empreinte
  des sources, taille et sha256 de l'APK), le journal dans `~/.nova/logs/native.log`.
- **Mac** : après une reconstruction, l'appli ouverte propose « Relancer Nova Studio » (Réglages > Nova Studio,
  et une notice au chargement). Seulement l'appli installée sur la machine maison, celle qui est reconstruite.
- **Android** : fenêtre « Mise à jour de l'appli Nova », ou Réglages > Nova Studio > « Installer la mise à
  jour ». L'appli demande un ticket à usage unique (5 min, un seul fichier), télécharge l'APK elle-même, vérifie
  son sha256 puis ouvre l'installateur d'Android, qui demande confirmation. La première fois, Android demande
  d'autoriser Nova (le nom de l'appli sur le téléphone) à installer des applis.
- **Windows** : même chemin ; l'appli télécharge l'installateur, vérifie son sha256, l'ouvre et se ferme pendant
  l'installation (vraiment, icône près de l'horloge comprise ; la dernière page de l'installateur la relance).
  Première installation : Réglages > Nova Studio > « Télécharger » depuis le navigateur du PC.
- **Pendant une dictée, un message ou une réponse** : relancer ou installer couperait la dictée en cours dans
  la page ou la réponse qui arrive, et effacerait le message pas encore envoyé (tapé ou dicté : le champ de
  saisie ne survit pas à la relance). L'appli le demande d'abord, en nommant ce qui serait perdu :
  « Annuler », « Attendre la fin » ou « Relancer quand même » (Mac) / « Mettre à jour quand même » (Android,
  Windows). « Attendre la fin » ferme la fenêtre pour laisser finir ; un message avec « Annuler » le
  rappelle, et la relance (Mac) ou le téléchargement (Android, Windows) part seul une fois la dictée finie, le
  message envoyé (réponse comprise) ou effacé du champ, comme quand tout finit avant le choix, fenêtre encore
  ouverte ; l'installation demande ensuite confirmation
  (Android) ou ouvre l'installateur (Windows), comme d'habitude. « Installer la mise à jour » ou « Relancer
  Nova Studio » (Réglages > Nova Studio) touché entre-temps repose la question et remplace l'attente (rien ne
  repart une seconde fois).
- **Signature Android** : une mise à jour ne s'installe que signée par la même clé que l'appli en place. Par
  défaut, la clé de développement de la machine maison (`~/.android/debug.keystore`, créée au besoin comme le
  ferait Android Studio) ; pour une autre clé,
  `NOVA_ANDROID_KEYSTORE` (avec `NOVA_ANDROID_KEYSTORE_PASSWORD`, `NOVA_ANDROID_KEY_ALIAS`,
  `NOVA_ANDROID_KEY_PASSWORD`). Si cette clé est perdue, il faut désinstaller l'appli une fois avant d'installer
  la suivante. Le `versionCode` vaut 100000 plus le nombre de commits du dépôt : il augmente toujours et reste
  au-dessus de celui d'une construction faite à la main.
- **Machine maison** : la construction se fait sous macOS. Sur une machine maison Linux ou Windows, pas encore.
- **Sécurité** : la page de Nova ne parle à l'appli qu'avec une clé tirée au lancement de l'appli
  (`window.__novaShell.key`) ; un lien écrit d'avance (dans un ticket, une réponse d'IA) ne déclenche ni
  relance ni installation. Les adresses réservées (`/__nova_shell__/…`) ajoutées depuis `install` ont chacune leur
  drapeau dans `window.__novaShell` (`install`, `notify`, `snapshot`, `diagnostic`, `queue`) : la page ne s'en sert
  qu'avec une appli qui le connaît. Les deux premières se règlent sur l'identité de l'appli : `restart` sur `bundle`
  (Mac), `push` sur `platform` (Android). `tray` n'est pas une adresse : il dit ce que fait l'appli Windows (réveil
  de la page chaque minute, notification touchée qui ouvre sa page), et la page ne s'en sert qu'avec une appli qui
  le connaît. Un paramètre ajouté à une adresse existante doit pouvoir être ignoré par une appli d'avant (`why` de
  `push`). Le `versionCode` ne redescend jamais, même après un retour à une version précédente.

## Notifications sur Android

La vue web d'Android ne gère pas le Web Push de la PWA : l'appli reçoit les notifications de Nova par Firebase
Cloud Messaging (FCM), aussitôt. **Chaque installation de Nova utilise son propre projet Firebase** (gratuit) :
rien de Firebase n'est dans le dépôt, et personne ne dépend du projet d'un autre. Sans Firebase, l'appli relève
ses notifications elle-même (voir plus bas).

- **Contenu chiffré de bout en bout** : à son enregistrement, l'appli tire une clé AES-256 qu'elle ne donne qu'à
  la machine maison (par le Studio appairé, sur Tailscale). Chaque notification part chiffrée ; Google ne
  transporte qu'un message illisible, déchiffré sur le téléphone.
- **Sans Firebase** (pas de projet Firebase sur la machine maison, appli construite sans, ou téléphone sans
  services Google : Huawei récents, GrapheneOS sans Play Services…) : l'appli relève ses notifications chez
  Nova toutes les 15 minutes environ (le minimum d'Android), par Tailscale, sans rien faire passer par Google.
  Elles attendent 12 heures au plus (30 par appareil). Réglages > Nova Studio dit quel mode est actif et pourquoi.
- **Rappels** : boutons « Fait » et « Reporter 1 h », comme dans la PWA, sans ouvrir l'appli.
- **Flash info** : « Écouter » le lance sans ouvrir l'appli (`FlashService.kt`), commandes de lecture comprises. Il
  se télécharge dès que sa notification arrive (`NovaFlashFiles.kt`, nouvel essai quand le réseau revient, les deux
  derniers gardés) : il s'écoute ensuite sans réseau. S'il ne peut pas être lu, une notification le dit.
- **Une IA attend ta réponse** : « Répondre » dans la notification, sans ouvrir l'appli. La réponse repart vers
  l'IA qui a posé la question ; la notification dit si elle est partie, ou pourquoi elle ne l'est pas (Nova en
  pleine mise à jour, par exemple : réessaie ensuite, la réponse est rappelée avec « Répondre »).
- **Un canal par type** dans les réglages d'Android (Rappels, Sessions des IA, Tickets, Autres) : chacun se
  coupe ou change de son à part.
- **Groupées** : à partir de deux, les notifications de Nova sont rangées sous un résumé (« 3 notifications de
  Nova », une ligne chacune). Le résumé ne sonne pas : seule la notification qui arrive sonne, selon son canal.
  Chacune garde ses boutons et sa page.
- **Android 13 et plus** : l'appli demande l'autorisation d'afficher des notifications au premier lancement.

Mettre en place, une fois, sur la machine maison :

1. [console.firebase.google.com](https://console.firebase.google.com) > Créer un projet (Google Analytics et
   Gemini inutiles, à décocher).
2. Paramètres du projet > Ajouter une application > Android, nom du package `com.nova.studio`. Télécharge
   `google-services.json` et place-le dans `~/.nova/firebase/google-services.json`.
3. Paramètres du projet > Comptes de service > « Générer une nouvelle clé privée ». Place le fichier dans
   `~/.nova/firebase/service-account.json` (`chmod 600` : c'est un secret, il ne quitte jamais la machine
   maison). Autre emplacement : variable `NOVA_FCM_CREDENTIALS`.
4. Reconstruis l'appli (Réglages > Nova Studio > « Reconstruire Nova Studio », ou `scripts/build_native.sh`) et
   installe la mise à jour sur le téléphone. Au lancement suivant, l'appli s'enregistre seule.

Les deux fichiers doivent venir du même projet Firebase (Réglages > Nova Studio le signale sinon). Changer de
projet reconstruit l'APK : installe la mise à jour sur chaque téléphone. La clé de chiffrement de chaque
téléphone n'est ni sauvegardée chez Google ni transférée vers un nouveau téléphone : sur un nouveau téléphone,
l'appli s'enregistre de nouveau. Si la PWA est aussi installée sur le téléphone, coupe ses notifications pour ne
pas les recevoir en double.

## Construire

Outils : [Rust](https://rustup.rs) (`brew install rustup && rustup default stable`), Node.js, et pour Android
le SDK Android avec le NDK et un JDK 17 ou plus.

```bash
cd native_app
npm install
```

### Mac

```bash
npx tauri build --bundles app
```

L'appli est dans `src-tauri/target/release/bundle/macos/Nova Studio.app`. Pour l'installer :

```bash
cp -R "src-tauri/target/release/bundle/macos/Nova Studio.app" ~/Applications/
```

Puis recompile Nova.app (barre des menus) pour que son icône et ⌥Espace ouvrent Nova Studio au lieu de la
fenêtre Chrome : `./scripts/install_mac.sh --app-only` à la racine du dépôt (une mise à jour avec
`scripts/update.sh` le fait aussi).

L'appli porte une signature locale ou ad hoc (avec la déclaration du micro), pas une signature d'Apple :
construite sur ce Mac, elle s'ouvre directement ; copiée depuis un autre Mac, il faut l'ouvrir la première fois
par clic droit > Ouvrir. Pour revenir à la fenêtre Chrome, supprime l'appli d'Applications.

**Micro retenu d'une mise à jour à l'autre.** Une signature ad hoc change à chaque construction, et macOS lie
l'accès au micro à la signature : il peut le redemander après chaque mise à jour. Pour l'éviter, sans compte
Apple, une seule commande à la racine du dépôt, une fois :

```bash
./scripts/mac_signing_identity.sh
```

Elle crée dans le trousseau de session un certificat autosigné « Nova Studio (local) » (signature de code
seulement, valable 20 ans) dont la clé est ouverte à `codesign`. D'habitude macOS ne demande rien ; s'il demande
le mot de passe de ta session pour `codesign`, choisis « Toujours autoriser ». Le certificat n'a pas à être
approuvé : aucun réglage de confiance n'est modifié. `./scripts/mac_signing_identity.sh --check` dit seulement
s'il est là et utilisable.

Ensuite `scripts/build_native.sh` signe Nova Studio avec, et `scripts/install_mac.sh` signe Nova.app avec. Un
changement d'identité suffit à les reconstruire : « Reconstruire Nova Studio » (Réglages > Nova Studio) pour
Nova Studio, la prochaine mise à jour de Nova (ou `./scripts/install_mac.sh --app-only`) pour Nova.app. Cette
première version signée redemande le micro une dernière fois, puis macOS s'en souvient. Pour signer avec une
autre identité (un certificat Apple, par exemple) : `NOVA_MAC_SIGN_IDENTITY` (nom complet ou empreinte SHA-1)
dans l'environnement de Nova. Si l'identité est là mais inutilisable (trousseau verrouillé, accès à la clé à
confirmer), l'appli Mac en place est gardée telle quelle tant que ses sources n'ont pas changé ; s'il faut la
reconstruire (sources changées, `--force`), la construction Mac échoue au lieu de repasser en ad hoc.

### Windows

Sur le PC, dans `native_app` :

```powershell
npx tauri build --bundles nsis
```

L'installateur est dans `src-tauri\target\release\bundle\nsis\`. Non signé : SmartScreen avertit au premier
lancement (« Informations complémentaires » > « Exécuter quand même »). Plus simple : celui de la CI, servi par
la machine maison (Réglages > Nova Studio > « Télécharger »). Les mises à jour suivantes se font depuis l'appli.

### Android

```bash
export JAVA_HOME=/Library/Java/JavaVirtualMachines/temurin-21.jdk/Contents/Home
export ANDROID_HOME=$HOME/Library/Android/sdk
export NDK_HOME=$ANDROID_HOME/ndk/<version>
npx tauri android build --apk --target aarch64
```

L'APK est dans `src-tauri/gen/android/app/build/outputs/apk/universal/release/`, signé par la clé décrite dans
[Mise à jour](#mise-à-jour) (`scripts/build_native.sh` fait tout cela et le publie). La version de
développement (débogable, HTTP non chiffré permis) est signée par la même clé de développement, sauf avec
`NOVA_ANDROID_KEYSTORE` : l'une peut mettre l'autre à jour tant que son versionCode est plus haut.

```bash
npx tauri android build --apk --debug --target aarch64
adb install -r src-tauri/gen/android/app/build/outputs/apk/universal/debug/app-universal-debug.apk
```

Le projet Android (`src-tauri/gen/android`) est versionné : il porte les permissions (micro, lien vers
Tailscale, installation de la mise à jour, état du réseau pour le diagnostic ; la caméra du scan est déclarée
par le plugin), la signature de la version finale, le plugin d'installation (`InstallerPlugin.kt`), le widget
« Aujourd'hui » (`NovaWidget.kt`), la tuile « Parler à Nova » (`NovaTile.kt`) et le fond noir au lancement.

Tests Kotlin (JUnit, sur la JVM, après une construction qui a préparé le projet Android) :

```bash
cd src-tauri/gen/android && ./gradlew :app:testArm64DebugUnitTest
```

## Limites

- **Notifications** : sur Android, aussitôt avec un projet Firebase, sinon toutes les 15 minutes environ (voir
  plus haut). Sur Mac, c'est Nova.app qui affiche les notifications. Sur Windows, l'appli les relève chaque
  minute tant qu'elle tourne, fenêtre fermée comprise (icône près de l'horloge) ; quittée (« Quitter », ou PC
  éteint sans « Lancer à l'ouverture de session »), plus rien jusqu'à sa réouverture, où celles des 12 dernières
  heures arrivent (30 au plus). Une notification touchée ouvre sa page seulement tant qu'elle est à l'écran :
  rangée dans le centre de notifications, elle ne mène plus à sa page. Windows n'affiche ses notifications que
  pour l'appli installée (raccourci du menu Démarrer posé par l'installateur, identifiant
  `com.nova.studio`) : supprimer ce raccourci les fait taire ; lancée depuis `target\debug` ou
  `target\release`, elles arrivent au nom de PowerShell. Une appli Windows d'avant cette version ne reste pas
  près de l'horloge : sa mise à jour d'abord. Fenêtre fermée sur l'écran de l'adresse (« Changer d'adresse »),
  rien n'est relevé jusqu'à sa réouverture.
- **Micro sur Mac** : sans identité de signature, l'appli est signée ad hoc et chaque reconstruction change sa
  signature : macOS peut redemander l'accès au micro après une mise à jour. `./scripts/mac_signing_identity.sh`,
  une fois, règle cela (voir [Mac](#mac)). Supprimer ou recréer l'identité change encore la signature : micro
  redemandé une fois. Le certificat reste sur ce Mac : ailleurs, l'appli s'ouvre la première fois par clic
  droit > Ouvrir, sans le contrôle d'Apple (pas de notarisation).
- **Tests Android** : seulement la logique pure (canal d'une notification, limites du partage, relève,
  adresses et chemins acceptés). La vue web, l'affichage des notifications, WorkManager et l'installation
  d'une mise à jour se vérifient encore à la main, sur un téléphone ou l'émulateur.
- **Tailscale reste nécessaire** hors de la machine maison : l'appli n'est qu'une autre façon d'ouvrir Nova.
- **QR code** : sur Android seulement (Mac et Windows : adresse à la main). Le scan demande un téléphone avec
  appareil photo et, pour lire le code, les services Google Play (ML Kit) ; sans eux, entre l'adresse et le code
  à la main. Pendant le scan, le bouton Retour d'Android ferme l'appli (rouverte, elle revient à l'écran de l'adresse) :
  « Annuler » arrête seulement le scan. Une simple adresse en QR code n'est gardée que si Nova y répond au moment du
  scan ; le QR code d'appairage l'est aussi quand rien ne répond encore (Tailscale coupé) ou que Nova répond par
  une erreur 5xx (serveur de Nova arrêté ou en train de redémarrer), mais jamais quand un autre site répond à son
  adresse (page qui n'est pas Nova, redirection, erreur 4xx).
- **Diagnostic** : « Version de Nova » reste « inconnue » avec un Nova d'avant cette version de `/api/health`, et
  sur une installation sans dépôt git (Docker) : Nova n'y connaît pas son commit, et la page le dit au lieu de la
  croire ancienne. Le bouton de Réglages > Nova Studio n'apparaît qu'avec une appli qui a la page (mise à jour de
  l'appli d'abord) ; dans l'appli, la section Nova Studio reste même quand la machine maison ne construit pas
  l'appli (Linux, Windows, Docker), sans la liste des versions.
- **Widget « Aujourd'hui »** : une copie, pas la todo en direct. Elle change quand l'appli charge la todo (au plus
  toutes les 30 minutes si rien ne change), pas quand une tâche est cochée ailleurs ; l'échéance (« aujourd'hui »,
  « en retard ») est celle du moment de la copie, d'où son heure affichée. Une appli d'avant le widget n'a pas
  encore de copie : « Ouvre Nova pour voir Aujourd'hui. » jusqu'au prochain chargement de la todo, comme après un
  changement d'adresse de Nova ou avec une copie posée par une appli d'avant ce lien à l'adresse. En paysage, les
  dernières lignes peuvent être coupées.
- **Changements hors connexion** : seulement sur la copie d'Aujourd'hui (cocher) et pour une tâche simple (titre,
  projet « perso », sans échéance ni rappel). Cochée hors connexion, une tâche l'est à l'heure de l'envoi, même si
  elle a été cochée, modifiée ou décochée ailleurs entre-temps ; supprimée entre-temps, elle est comptée comme
  réglée. Envoyés au chargement de la page de Nova (et au retour dans l'appli s'il en reste), pas avant : sur
  Android et sur Mac, appli fermée ou en arrière-plan, rien ne part ; sur Windows, fenêtre fermée (cachée près de
  l'horloge), ils partent dès que Nova répond, et ceux que Nova refuse (serveur en train de redémarrer) se
  réessaient chaque minute (« Quitter » arrête tout). Une tâche ajoutée ne l'est qu'une fois, même renvoyée après une
  réponse perdue (connexion coupée, appli tuée) : Nova reconnaît l'identifiant du changement (`client_id` de
  `POST /api/todos`) ; seule exception, supprimée ailleurs avant ce renvoi, elle revient.
  Les tâches d'une copie posée par un Nova d'avant ces changements ne se cochent pas (rien à cocher jusqu'au
  prochain chargement de la todo) ; avec un Nova qui ne connaît pas `queue`, les changements attendent dans
  l'appli. Ils restent liés à l'adresse où ils ont été faits : après « Changer d'adresse », ils attendent sans être
  montrés ni envoyés (revenir à l'ancienne adresse les retrouve), et le premier changement fait pour la nouvelle
  adresse les efface.
- **« Parler à Nova »** : sans Whisper sur la machine maison (installation sans `--voice`), la dictée échoue et
  le dit ; le champ reste là pour écrire. Avec un Nova d'avant ce lien, la tuile ouvre seulement une nouvelle
  conversation. La tuile et le raccourci rechargent la page de Nova : un message en cours d'écriture y est perdu.
  Certains lanceurs (celui des Pixel) ne montrent que 4 raccourcis à l'appui long : Todo n'y apparaît pas, la vue
  reste à un geste depuis Aujourd'hui.
- **Notifications groupées** : plusieurs notifications relevées ensemble (sans Firebase) sonnent chacune.
- **iPhone** : possible avec Tauri, mais il faut un Mac avec Xcode et un compte développeur Apple (99 $ par an)
  pour l'installer durablement.
