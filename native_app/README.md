# Nova Studio : l'appli native (Mac, Windows, Android)

Nova Studio ouvre l'interface de Nova dans une vraie fenêtre d'appli, au lieu d'un onglet de navigateur ou
d'une appli web installée (PWA). Elle est faite avec [Tauri 2](https://tauri.app) (Rust) : une seule base de
code pour Mac, Windows et Android, et une appli de quelques Mo.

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
- **« Nova injoignable »** à la place de l'erreur du navigateur : nouvel essai toutes les 2 secondes et dès que
  l'appli revient à l'écran, bouton « Ouvrir Tailscale », bouton « Changer d'adresse ». Elle distingue Tailscale
  coupé, interface de Nova arrêtée (Tailscale répond 502) et machine maison elle-même. Elle montre aussi la
  dernière copie des tâches à faire (« Aujourd'hui, la dernière fois »), gardée par l'appli à chaque
  chargement de la todo.
- **Les liens vers d'autres sites** (GitHub, documentation) s'ouvrent dans le navigateur, jamais dans la
  fenêtre de Nova.
- **Micro** pour la conversation vocale (demandé à la première utilisation).
- **Mac** : menu Nova Studio (Changer l'adresse de Nova, Recharger ⌘R, plein écran). Quand elle est installée
  dans Applications, Nova.app (barre des menus) et ⌥Espace l'ouvrent à la place de la fenêtre Chrome, et une
  notification de Nova touchée ouvre sa page dans l'appli (adresse `nova-studio://open?path=/…`).
- **Android** : « Partager > Nova » depuis une autre appli ouvre la page de partage du Studio. Un lien ou un
  texte : ajouter à la todo, garder en mémoire, demander à Nova, comme la PWA. Des photos, vidéos, PDF ou
  documents (5 au plus, 50 Mo chacun) : l'appli les copie puis les envoie à Nova, même si tu la quittes ou
  si le réseau revient plus tard ; ensuite la page propose de les garder dans la
  mémoire (dossier Partages) ou de les joindre à un ticket ; sans suite, Nova les efface au bout de 24 heures.
- **Android, appui long sur l'icône** : Aujourd'hui, Nouvelle conversation, Tickets, Todo.

Les pages de Nova n'ont aucun accès natif : seules les pages locales de l'appli (`src/`) appellent ses
commandes (`src-tauri/capabilities/default.json`).

## Mise à jour

L'interface se met à jour avec Nova (elle est servie par la machine maison). L'appli elle-même se met à jour
ainsi, sans rendre le dépôt public : la machine maison la construit et la distribue par Tailscale.

- **Construction** : `scripts/build_native.sh` construit l'APK Android et, si Nova Studio est installée dans
  Applications, l'appli Mac (mise à sa place, l'ancienne gardée en `Nova Studio.app.old`). L'installateur
  Windows se construit dans la CI GitHub (`.github/workflows/native-windows.yml`, seulement quand `native_app/`
  change) : avec `gh` connecté sur la machine maison, le script le récupère pour les mêmes sources (en
  attendant la CI au besoin, 40 minutes au plus, puis nouvel essai à la vérification suivante). Une mise à jour de
  Nova qui touche `native_app/` la lance toute seule en arrière-plan, et Réglages > Nova Studio a un bouton
  « Reconstruire Nova Studio ». Le résultat est décrit dans `~/.nova/native/manifest.json` (version, empreinte
  des sources, taille et sha256 de l'APK), le journal dans `~/.nova/logs/native.log`.
- **Mac** : après une reconstruction, l'appli ouverte propose « Relancer Nova Studio » (Réglages > Nova Studio,
  et une notice au chargement). Seulement l'appli installée sur la machine maison, celle qui est reconstruite.
- **Android** : Réglages > Nova Studio > « Installer la mise à jour ». L'appli demande un ticket à usage unique
  (5 min, un seul fichier), télécharge l'APK elle-même, vérifie son sha256 puis ouvre l'installateur d'Android,
  qui demande confirmation. La première fois, Android demande d'autoriser Nova Studio à installer des applis.
- **Windows** : même chemin ; l'appli télécharge l'installateur, vérifie son sha256, l'ouvre et se ferme pendant
  l'installation. Première installation : Réglages > Nova Studio > « Télécharger » depuis le navigateur du PC.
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
  relance ni installation. Le `versionCode` ne redescend jamais, même après un retour à une version précédente.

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
- **Une IA attend ta réponse** : « Répondre » dans la notification, sans ouvrir l'appli. La réponse repart vers
  l'IA qui a posé la question ; la notification dit si elle est partie.
- **Un canal par type** dans les réglages d'Android (Rappels, Sessions des IA, Tickets, Autres) : chacun se
  coupe ou change de son à part.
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

L'appli porte une signature ad hoc (avec la déclaration du micro), pas une signature d'Apple : construite sur
ce Mac, elle s'ouvre directement ; copiée depuis un autre Mac, il faut l'ouvrir la première fois par clic droit
> Ouvrir. Pour revenir à la fenêtre Chrome, supprime l'appli d'Applications.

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
Tailscale, installation de la mise à jour), la signature de la version finale, le plugin d'installation
(`InstallerPlugin.kt`) et le fond noir au lancement.

## Limites

- **Notifications** : sur Android, aussitôt avec un projet Firebase, sinon toutes les 15 minutes environ (voir
  plus haut). Sur Mac, c'est Nova.app qui affiche les notifications. Sur Windows, l'appli les relève chaque
  minute et les affiche par Windows tant qu'elle est ouverte (même réduite) ; fermée, plus rien : garde la
  PWA (Chrome ou Edge) si tu veux les rappels l'appli fermée. Une notification Windows touchée ne mène pas
  encore à sa page.
- **Micro sur Mac** : l'appli est signée sans certificat (signature « ad hoc »). Chaque reconstruction change
  sa signature : macOS peut redemander l'accès au micro après une mise à jour.
- **Tailscale reste nécessaire** hors de la machine maison : l'appli n'est qu'une autre façon d'ouvrir Nova.
- **iPhone** : possible avec Tauri, mais il faut un Mac avec Xcode et un compte développeur Apple (99 $ par an)
  pour l'installer durablement.
