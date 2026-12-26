# Nova

**Ton assistante personnelle, chez toi.** Nova tourne sur une seule machine de la maison (Mac, PC Windows ou
Linux) et tu t'en sers depuis tous tes appareils, téléphone compris, par une appli web installable (PWA). Elle
range tes fichiers, tient ta todo et tes rappels, suit tes tickets GitHub, lit tes mails, garde une mémoire, et
répond avec une IA **locale** (privée, gratuite), un **PC à GPU** réveillé à la demande, ou le **cloud** (Claude
Code). Tout en français.

- [Comment c'est fait](#comment-cest-fait)
- [Démarrage rapide selon ton matériel](#démarrage-rapide-selon-ton-matériel)
- [Installation pas à pas](#installation-pas-à-pas)
- [Utiliser Nova depuis le téléphone](#utiliser-nova-depuis-le-téléphone)
- [Ce que fait Nova](#ce-que-fait-nova)
- [Sécurité](#sécurité)
- [Dépannage](#dépannage)
- [Entretien](#entretien)
- [Configuration](#configuration)
- [Développer](#développer)
- [Licence](#licence)

Guides : [IA locale, PC à GPU ou cloud](docs/ia-locale.md) ·
[PC Windows à GPU](windows_node/WINDOWS_SESSION.md) · [IA de code](docs/ia-de-code.md) ·
[Appli native](native_app/README.md)

<p align="center">
  <img src="docs/images/telephone-aujourdhui.png" width="200" alt="Aujourd'hui au téléphone : rappel du jour, semaine, barre du bas avec le bouton Nova">
  <img src="docs/images/ordinateur-chat.png" width="440" alt="Chat à l'ordinateur : barre latérale et raccourcis">
  <img src="docs/images/telephone-reglages.png" width="200" alt="Réglages au téléphone : rubriques groupées">
</p>

## Comment c'est fait

```text
   Téléphone (Android, iPhone)        Autres ordinateurs          Machine maison elle-même
   appli web installée (PWA)          navigateur ou PWA           http://127.0.0.1:8430
              │                               │                              │
              └──────── Tailscale (HTTPS, réseau privé chiffré) ─────────────┤
                         code d'appairage la première fois                   │
                                                                             ▼
 ┌───────────────────────────── MACHINE MAISON (Mac, Windows ou Linux) ─────────────────────────────┐
 │  Interface « Studio » (Next.js, :8430, n'écoute que sur 127.0.0.1)                               │
 │        │ /backend/*                                                                              │
 │        ▼                                                                                         │
 │  Backend Nova (FastAPI, :8420) : agent, mémoire, todo et rappels, tickets, appairage, notifications│
 │        │                         │                                  │                             │
 │        ▼                         ▼                                  ▼                             │
 │  IA locale : Ollama        Outils (MCP) : fichiers, mails,     Cloud : Claude Code,               │
 │  (gemma4:12b…)             Bitwarden, navigateur, mémoire      Gemini (facultatif)                │
 └────────┬─────────────────────────────────────────────────────────────────────────────────────────┘
          │ facultatif : Wake-on-LAN puis Ollama sur le réseau Tailscale
          ▼
   PC à GPU (Windows) : gros modèles, réveillé à la demande, remis en veille ensuite
```

- **Une seule machine fait tout tourner** : la « machine maison ». Elle doit rester allumée quand tu veux
  t'en servir depuis ailleurs (un Mac mini, un vieux portable sous Linux, un PC de bureau font l'affaire).
- **Les autres appareils n'installent rien** de plus qu'un navigateur : l'interface s'installe comme une appli
  depuis le navigateur. Pas d'App Store ni de Play Store.
- **Le réseau** passe par [Tailscale](https://tailscale.com) (gratuit pour un usage perso) : HTTPS de bout en bout,
  rien d'ouvert sur Internet ni sur ta box.

## Démarrage rapide selon ton matériel

### « J'ai seulement un Mac »

Mac Apple Silicon conseillé (16 Go ou plus pour l'IA locale ; 8 Go : IA cloud). Avant : les outils de
développement d'Apple (`xcode-select --install`, pour `git`) et, pour `--ollama`, [Homebrew](https://brew.sh)
(sans Homebrew : installe Ollama.app depuis [ollama.com](https://ollama.com/download) et retire `--ollama`).

```bash
curl -fsSL https://raw.githubusercontent.com/QuentinBastos/nova/main/scripts/install.sh | bash -s -- --ollama --tailscale
```

Le navigateur s'ouvre sur l'assistant de premier lancement. Ensuite, [le téléphone](#utiliser-nova-depuis-le-téléphone).

### « J'ai un PC avec GPU »

Deux façons :

- **Le PC est la machine maison** (allumé quand tu t'en sers) : dans PowerShell,
  ```powershell
  irm https://raw.githubusercontent.com/QuentinBastos/nova/main/scripts/install.ps1 -OutFile "$env:TEMP\nova-install.ps1"; powershell -ExecutionPolicy Bypass -File "$env:TEMP\nova-install.ps1" -Ollama -Tailscale
  ```
  Sous Linux avec une carte NVIDIA ou AMD : la commande `curl … | bash -s -- --ollama --tailscale` du Mac.
- **Une petite machine reste allumée, le PC ne se réveille que pour les gros calculs** : installe Nova sur la
  petite machine, puis le nœud GPU sur le PC (`windows_node/setup_windows.ps1`, voir
  [le guide](docs/ia-locale.md#3-un-pc-à-gpu-en-plus-facultatif)) et renseigne-le dans l'assistant (« PC à GPU »).

### « Je n'ai qu'un téléphone pour l'utiliser »

Il faut quand même une machine maison qui reste allumée : un vieux portable, un mini PC ou un serveur Linux
suffisent, même modestes, en choisissant l'**IA cloud** (Claude Code) dans l'assistant. Sur un serveur Linux :

```bash
curl -fsSL https://raw.githubusercontent.com/QuentinBastos/nova/main/scripts/install.sh | bash -s -- --tailscale --no-open
```

ou avec Docker :

```bash
git clone https://github.com/QuentinBastos/nova.git nova && cd nova
docker compose up -d --build
docker compose exec nova python -m backend.devices code      # code d'appairage pour le téléphone
sudo tailscale serve --bg --https=8430 http://127.0.0.1:8430  # publie l'interface sur ton tailnet
docker compose exec -e CLAUDE_CONFIG_DIR=/data/.nova/claude nova claude   # IA cloud : puis /login (ou colle une clé API dans l'assistant)
docker compose exec nova gh auth login                        # tickets GitHub (facultatif)
```

Fuseau horaire du conteneur (heure, rappels, sauvegarde de nuit) : Europe/Paris par défaut, sinon
`TZ=Region/Ville docker compose up -d` (réglé par `TZ` dans `docker-compose.yml`).

Tout le reste se fait depuis le téléphone : ouvre l'adresse Tailscale, entre le code, suis l'assistant.

## Installation pas à pas

### 1. Prérequis

| Système | Il faut | L'installateur s'occupe de |
|---|---|---|
| macOS 13+ | `git` (`xcode-select --install`), Homebrew conseillé (lecteurs de PDF et de scans, `--ollama`, `--voice`) | uv, Node.js 24, services launchd |
| Linux (systemd) | `git`, `curl`, `tar`, `xz` ; sur une machine sans écran (SSH), `loginctl enable-linger $USER` pour que Nova continue après la déconnexion | uv, Node.js 24, services systemd utilisateur |
| Windows 10/11 | winget (déjà présent sur Windows 11) | git, uv, Node.js LTS, tâches planifiées |
| Docker | Docker et Docker Compose | tout, dans deux conteneurs (`nova`, `ollama`) |

Facultatif : [Ollama](https://ollama.com) (IA locale, voir [le guide](docs/ia-locale.md)), Claude Code (IA cloud),
`gh` (tickets GitHub, puis `gh auth login`), Tailscale (accès depuis les autres appareils), poppler et tesseract
avec la langue `fra` (lecture des PDF et des scans : installés par les scripts sur macOS avec Homebrew et sous
Windows, où le français de Tesseract s'ajoute à la main quand `install.ps1` le signale ; sous Linux, `install.sh`
donne la commande ; si un outil manque, Nova le dit en lisant le document).

### 2. Installer

Depuis un dépôt cloné :

```bash
git clone https://github.com/QuentinBastos/nova.git ~/nova
cd ~/nova
./scripts/install.sh --ollama --tailscale
```

Windows (PowerShell, sans droits administrateur) :

```powershell
git clone https://github.com/QuentinBastos/nova.git $env:USERPROFILE\nova
cd $env:USERPROFILE\nova
powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1 -Ollama -Tailscale
```

| Option | Effet |
|---|---|
| `--dir DOSSIER` / `-Dir DOSSIER` | où cloner Nova quand le script est lancé hors d'un dépôt (défaut : `~/nova`) |
| `--ollama` / `-Ollama` | installe Ollama et télécharge le modèle conseillé pour la machine |
| `--model NOM` / `-Model NOM` | télécharge ce modèle à la place |
| `--voice` / `-Voice` | installe la voix locale : Whisper (dictée du bouton micro), Kokoro (synthèse), serveur LiveKit et agent vocal, éteints (quelques centaines de Mo de modèles) |
| `--tailscale` / `-Tailscale` | publie l'interface en HTTPS sur ton tailnet |
| `--no-open` / `-NoOpen` | n'ouvre pas le navigateur |
| `--no-service` / `-NoService` | n'enregistre pas de service (lancement à la main) |

Le script se relance sans risque (mise à jour comprise : `git pull` puis le script). Une voix déjà installée est
gardée même sans `--voice`.

**La voix** (Linux, Windows et macOS) : livekit-server vient des releases officielles de GitHub, somme de
contrôle vérifiée (Linux : `~/.local/bin`, sans sudo ; Windows : `%LOCALAPPDATA%\Nova\bin` ; macOS : Homebrew).
Ses services (`nova-livekit` et `nova-voice` en systemd utilisateur, tâches `\Nova\livekit` et `\Nova\voice`
sous Windows, `com.nova.livekit` et `com.nova.voice` sur macOS) sont installés éteints. La dictée n'en a pas
besoin, ni la conversation vocale du Studio (elle passe par Whisper et Kokoro du backend) : ils servent à un
client LiveKit que tu relies toi-même (aucun n'est fourni). Le panneau Machines du Studio ne montre le serveur vocal que s'il
tourne, pour le couper. Pour l'allumer : menu « Voix LiveKit » de [Nova.app](#novaapp-macos-facultative) sur
macOS ; à la main, `systemctl --user enable --now nova-livekit nova-voice` sous Linux et, sous Windows,
`Enable-ScheduledTask -TaskPath \Nova\ -TaskName livekit` puis `Start-ScheduledTask` avec les mêmes options,
idem pour `voice`.
Journaux : `~/.nova/logs/livekit.log` et `voice.log` (avec `scripts/install_mac.sh` : `~/Library/Logs/Nova/`).
Avec `--no-service`, le script affiche les commandes pour la lancer à la main. `voice.stt_device: auto` prend
le GPU NVIDIA (cuda, avec cuBLAS et cuDNN 9), sinon le GPU Apple, sinon le processeur ; si le GPU échoue, Nova
repasse seule sur le processeur. Sous Windows, livekit-server peut déclencher une alerte du pare-feu au premier
lancement : sa signalisation (port 7880) n'écoute que la machine elle-même ; ses ports média (7881 en TCP, ports
UDP à partir de 50000) s'ouvrent sur le réseau local, mais sans la signalisation personne ne peut rejoindre une
session.

Le serveur LiveKit ne tourne plus en mode `--dev` (clés publiques `devkey`/`secret` : n'importe quel programme de
la machine y ouvrait une salle où l'agent vocal le suivait). L'installation (`--voice`, `-Voice`, et toujours
avec `install_mac.sh`) tire des clés propres à la machine dans `~/.nova/livekit.keys` (gardées si elles
existent, ou reprises de `~/.nova/livekit.yaml` s'il est déjà là), écrit `~/.nova/livekit.yaml` que le serveur
lit (`--config`), et les recopie dans `voice_agent/.env` (l'interface n'en a pas besoin). Une voix installée avant
garde le mode `--dev` jusqu'à ce que tu relances le script avec `--voice` (ou `-Voice`). L'agent vocal a son
nom, `AGENT_NAME=nova` pour une nouvelle installation : il ne rejoint que les salles dont le jeton du client le
demande (`RoomConfiguration` avec l'agent `nova`, ou l'API AgentDispatch) ; un `voice_agent/.env` d'avant sans
`AGENT_NAME` garde l'envoi automatique dans toutes les salles. Il parle au backend avec son propre jeton,
`~/.nova/voice_token` (écrit par le backend au démarrage, il n'ouvre que `/v1/`). Une conversation vocale par
appel (`livekit-<salle>-<appel>`).

Sur macOS, ne mets pas le dossier dans Bureau, Documents ou Téléchargements : macOS y bloque les services.

#### Nova.app (macOS, facultative)

L'app de la barre des menus affiche les notifications avec la planète de Nova (un clic ouvre la bonne page),
ouvre le Studio avec ⌥Espace, allume et coupe les services de Nova, dont la voix. Elle relance aussi Tailscale en
arrière-plan s'il s'est arrêté (vérifié au démarrage puis chaque minute ; sa connexion n'est pas touchée, et
`defaults write com.nova.app RelaunchTailscale -bool false` coupe ce réflexe). `install.sh` ne la construit
pas : sans elle, les notifications passent par l'Éditeur de script, sans clic. Il faut les outils Xcode
(`xcode-select --install`, pas besoin de Homebrew), puis, depuis le dossier de Nova :

```bash
./scripts/install_mac.sh --app-only
```

Elle s'ouvre ensuite à chaque connexion ; autorise-la dans Réglages Système > Notifications. Quand elle date
d'une version précédente de Nova, `install.sh` le signale : la même commande la recompile. N'oublie pas
`--app-only` : sans cette option, `install_mac.sh` refait toute l'installation macOS (Homebrew requis), range
les journaux dans `~/Library/Logs/Nova/` et finit en éteignant et désactivant tous les services, Studio
compris : Nova reste injoignable, même depuis le téléphone, jusqu'à ce que tu les rallumes depuis Nova.app
(menu « Studio », ou ⌥Espace).

### 3. Premier lancement

Le navigateur de la machine maison ouvre `http://127.0.0.1:8430` : il est reconnu et appairé tout seul, puis
l'**assistant** demande :

1. ton prénom et le nom de la machine ;
2. l'IA : **locale**, **cloud** ou **les deux**, avec le modèle conseillé pour ta machine (RAM, carte graphique)
   et, en option, un PC à GPU et des clés API Claude ou Gemini ;
3. les **tickets** : un dépôt GitHub dont les issues deviennent un kanban, ou pas de tickets (la todo et les
   rappels restent) ;
4. un récapitulatif. Nova redémarre une fois et le Studio s'ouvre.

Tout se rechange plus tard : Réglages > « Relancer l'assistant de configuration », ou `config.local.yaml`.
Relancer l'assistant sans toucher à un réglage le garde : le mode en cours (Codex, Antigravity, Privé
compris) et le modèle Privé choisi dans le Studio. Un nom de machine effacé revient au nom par défaut. L'assistant
réécrit `config.local.yaml` sans ses commentaires écrits à la main : l'ancien fichier est alors gardé dans
`config.local.yaml.bak`. Un `config.local.yaml` qui n'est pas du YAML valide est signalé (avec la ligne) au
lieu d'être écrasé.

## Utiliser Nova depuis le téléphone

1. Installe [Tailscale](https://tailscale.com/download) sur la machine maison et sur le téléphone, connecte les
   deux au même compte. Dans la console Tailscale, active **MagicDNS** et les **certificats HTTPS**.
2. Sur la machine maison : `./scripts/install.sh --tailscale` (ou `tailscale serve --bg --https=8430
   http://127.0.0.1:8430`). Sous Linux, `tailscale serve` demande root : `sudo tailscale set --operator=$USER`
   puis relance, ou `sudo tailscale serve --bg --https=8430 http://127.0.0.1:8430`.
3. Sur la machine maison, dans Nova : **Réglages > Appareils > Appairer un appareil**. Un code à 6 chiffres
   s'affiche (10 minutes, usage unique) avec l'adresse à ouvrir, du genre
   `https://ma-machine.ton-tailnet.ts.net:8430/`.
4. Sur le téléphone, **scanne le QR code** affiché avec l'appareil photo (le code se remplit tout seul), ou
   ouvre l'adresse et entre le code. Puis installe l'appli :
   - **Android (Chrome)** : menu `⋮` > *Installer l'appli* (ou *Ajouter à l'écran d'accueil*) ;
   - **iPhone (Safari)** : bouton Partager > *Sur l'écran d'accueil*. Sur iPhone, l'appli installée a son propre
     stockage : ouvre-la depuis l'écran d'accueil et entre un **nouveau** code dedans.
5. Pour les rappels sur le téléphone : vue Todo > « … » > Notifications > autoriser (iPhone : iOS 16.4 ou plus,
   appli installée sur l'écran d'accueil).

Pour ne jamais ouvrir Tailscale à la main sur le téléphone : **Android** : Paramètres > Réseau et Internet > VPN >
roue dentée de Tailscale > **VPN permanent** (laisse « Bloquer les connexions sans VPN » coupé) ; **iPhone** :
Tailscale > réglages > *VPN On Demand*. Si Nova ne répond pas (Tailscale coupé, machine maison éteinte), l'appli
s'ouvre quand même, au bout de 4 secondes au plus : la todo et les tickets tels qu'ils étaient à la dernière
lecture, avec leur date, et les tâches ajoutées partent dès que Nova revient. Le chat, les notes et les
conversations ont besoin de la machine maison. Sur Android, le bandeau « Hors connexion » a un lien vers Tailscale.
L'appli est gardée sur l'appareil dès la première visite, et remplacée à chaque nouvelle version. Si elle n'y est
pas encore, une page « Nova injoignable » remplace l'erreur du navigateur, avec un bouton qui ouvre Tailscale
sur Android (sa liste d'appareils, avec l'interrupteur de connexion) ; la page se recharge toute seule dès
que Nova répond ; si c'est Nova qui est arrêté sur la
machine maison, elle le dit aussi. Sur la machine maison elle-même (`http://127.0.0.1:8430`, Nova.app), la page
dit « Nova ne répond pas » (interface arrêtée, redémarrage ou mise à jour) sans parler de Tailscale.

Un autre ordinateur se connecte de la même façon (navigateur, adresse Tailscale, code).

**Appli native (prototype)** : [Nova Studio](native_app/README.md) ouvre la même interface dans une vraie
fenêtre d'appli sur Mac, Windows et Android (Tauri ; « Nova » sous son icône sur Android), avec son propre écran « Nova injoignable » (on y coche et ajoute des tâches, envoyées à Nova à sa prochaine
ouverture dans l'appli) et une page
« Diagnostic » à envoyer en capture quand quelque chose coince. Sur Android, elle scanne le QR code de
Réglages > Appareils à son premier lancement (adresse et code d'appairage d'un coup). Elle se met
à jour depuis la machine maison sous macOS (Réglages > Nova Studio), et le propose à son ouverture (« Plus
tard » : jusqu'à la prochaine ; version de chaque appareil dans Réglages > Appareils) : reconstruite sur le Mac, APK servi au téléphone, installateur Windows construit par la CI GitHub. Ses notifications sur Android passent par Firebase,
avec le projet Firebase de ta propre installation (contenu chiffré,
[mise en place](native_app/README.md#notifications-sur-android)) ; sans lui, l'appli les relève toutes les
15 minutes environ. Sur Windows, elle reste près de l'horloge fenêtre fermée : ses notifications arrivent
chaque minute et, touchées tant qu'elles sont à l'écran, ouvrent leur page. Sur Android, un widget « Aujourd'hui » montre la dernière copie
des tâches à faire, et une tuile des réglages rapides « Parler à Nova » ouvre une conversation, dictée lancée.

## Ce que fait Nova

- **Chat** : l'assistante agit avec des outils (fichiers, mémoire, shell, mails, navigateur, coffre Bitwarden),
  délègue le code et les longues tâches à Claude Code, et demande ta validation pour ce qui modifie quelque chose.
  Tu peux lui écrire pendant qu'elle travaille : le modèle local lit ton message entre deux commandes, une IA de code
  à la fin de sa tâche ; d'ici là il attend sous la réponse, où « Reprendre » le remet dans le champ, comme un message
  que la réponse n'a pas eu le temps de lire (arrêt, erreur, limite).
  Taper « / » dans le champ ouvre les **commandes**, avec les noms de Claude Code : `/clear` (nouvelle conversation),
  `/compact` (résume la conversation pour libérer du contexte ; `/compact garde les dates` dit quoi garder),
  `/context` (ce que l'IA relit avant chaque réponse, et la place qui reste), `/model`, `/permissions`, `/resume`,
  `/session`, `/worktree`, `/skills`, `/copy`, `/stop`, `/help`. Un résumé n'efface rien : les messages restent, un repère marque l'endroit et
  s'ouvre pour le lire. L'IA locale résume les conversations locales (le modèle Privé, celles du mode Privé), Claude
  Code sa propre session ; Codex, Antigravity et Gemini gèrent leur contexte seuls. Quand une conversation avec l'IA
  locale devient presque trop longue, Nova en résume le début **toute seule** après sa réponse, garde les derniers
  échanges mot pour mot, et s'interrompt si tu écris (interrupteur dans `/context`). Un texte qui commence par « / »
  sans être une de ces commandes part comme un message.
  **PC à GPU muet** : Nova dit ce qu'elle sait vraiment (« En veille » si elle l'a endormi, « Ne répond pas, vu hier à
  7 h 29 » sinon, « Injoignable » quand un réveil reste sans réponse, ou « Tailscale est arrêté sur cette machine » quand le
  PC n'y est pour rien). Sous la réponse, « Demander à Claude » lui confie
  la question ; jamais d'office, et pas proposé pour un texte privé. Une notification prévient quand le PC cesse de
  répondre sans que Nova l'ait endormi (cinq minutes de silence, confirmées par Tailscale) et quand il revient :
  Réglages > Notifications > PC à GPU.
  **Sous-agent** : pour une recherche large ou une longue lecture, l'IA locale peut envoyer un sous-agent, qui travaille
  dans son propre contexte et ne lui rend que sa conclusion. Il lit les fichiers, la mémoire, les notes et le web, et
  n'écrit rien : une commande qui modifie quelque chose lui est refusée, quel que soit le mode de permission. Ses étapes
  défilent sur une seule ligne. Pour s'en passer, retire `explore` de `agent.local_tools`.
  **Skills** : `/skills` range tes **recettes**, des consignes que tu écris une fois et que tu relances par leur nom avec
  n'importe quelle IA (`/relis mon texte` ; ce qui suit le nom s'ajoute à la fin, ou à la place de `$ARGUMENTS`). La
  conversation garde ce que tu as tapé, l'IA reçoit la consigne entière. Les skills de Claude Code (profil de Nova et
  plugins) y sont aussi, et dans le menu quand on tape leur nom : la demande part alors à Claude, quel que soit le
  cerveau choisi. Un texte privé (mot de passe, IBAN…) reste ici tant que tu n'as pas choisi Claude toi-même, et elles
  ne sont jamais proposées en mode Privé.
  **Plusieurs tâches à la fois** : on peut écrire dans une autre conversation pendant qu'une réponse s'écrit ; Nova
  finit la première seule, et sa réponse est là quand on y revient. `/worktree` (suivi d'un projet connu ou de son
  dossier) ouvre une conversation dans une **copie du projet** : un worktree git sur sa propre branche, rangé dans
  `~/.nova-worktrees`. L'original ne change qu'à la fusion. Le panneau Session montre ce que la copie a changé depuis son
  départ, et propose de la fusionner (jamais à moitié : en cas de conflit rien n'est fait, et l'IA peut s'en charger) ou
  de la jeter (son travail reste dans git, « Annuler » le remet). Rien n'est effacé tout de suite : le dossier d'une
  copie fusionnée ou jetée reste 14 jours dans `~/.nova-worktrees/rangees`. Les fichiers ignorés par git n'y sont pas, sauf ceux
  que liste `.worktreeinclude`. Deux conversations sur la même carte graphique répondent l'une après l'autre.
  Pendant que Claude Code (ou Gemini CLI) travaille, le chat montre ce qu'il fait, comme dans son terminal : sa
  liste de tâches épinglée sous la réponse (faite, en cours, à faire ; Nova lui active ses outils de tâches, absents par
  défaut en mode non interactif), ses actions groupées en une ligne dépliable (« Exécuté
  3 commandes, lu 2 fichiers »), ses sous-agents et tâches de fond avec leur état, les fichiers modifiés, et sa
  limite d'utilisation (« Reprendre à … », « Continuer avec … »). Quand il pose une question à choix, une carte la
  montre avec ses options et « Autre » : ta réponse lui revient en direct, ou, s'il ne l'attend plus, comme
  message suivant de la même session. Ce récit est gardé avec la réponse et revient quand on rouvre la
  conversation (format des événements : `backend/agent_events.py`). Avec Gemini CLI, le récit montre ce que sa
  sortie donne vraiment : texte écrit en direct, actions, sous-agents, commandes de fond, liste des tâches s'il en
  tient une, fichiers modifiés ; pas de question (il n'en pose pas sans terminal).
  Le panneau **Session** (bouton en haut à droite du chat : colonne à droite sur ordinateur, ouverte ou non
  d'une fois sur l'autre, feuille du bas au téléphone) résume la conversation : machine, dossier du projet et sa
  branche git, moteur et modèle, mode de validation ; contexte utilisé, comme `/context` ; où sont rangées les choses (mémoire de Nova, `CLAUDE.md`, `AGENTS.md` ou `GEMINI.md` du
  projet, `~/.gemini/GEMINI.md` pour Gemini CLI, fichier de la session de l'IA, base des conversations),
  chemins copiables ; dernière liste de tâches ; tâches de fond du tour
  en cours avec « Arrêter » ; fichiers créés ; modifications git du dossier (+/− par fichier, diff dépliable, en
  lecture seule) ; limite d'utilisation. Seules les sections qui ont quelque chose s'affichent. Routes en lecture
  seule, appareil appairé seulement : `GET /api/conversations/{id}/session` et
  `GET /api/conversations/{id}/diff?file=…` (un fichier modifié du dossier de la conversation, rien d'autre).
- **Aujourd'hui** : tâches en retard et du jour, tickets en cours et bloqués ; le soir (dès 18 h), aussi les tâches
  de demain. Une tâche est en retard quand son
  échéance est passée, ou, sans échéance, quand son rappel est passé ; un rappel du jour la range dans
  « aujourd'hui » même si son échéance est plus loin. Un ticket est bloqué s'il porte le statut « bloqué » ou
  s'il attend un ticket encore ouvert (il ne compte alors plus parmi les « en cours »). Même règle pour la
  pastille de l'icône, le résumé du matin, la copie hors connexion de l'appli et son widget.
- **Todo et rappels** : par projet, avec échéance (un jour) et rappel daté ; notification sur la machine maison,
  dans le Studio et sur le téléphone (Web Push). Dans le titre, « demain », « lundi soir », « le 12 à 14h »
  posent le rappel ; un jour sans heure tombe à 9 h, ou à l'heure pile suivante si c'est aujourd'hui et que 9 h
  est passée ; « 2h de parking » reste dans le titre (une durée, pas une heure). Un rappel répété « en semaine »
  saute le week-end et les jours fériés (France métropolitaine : fériés fixes, lundi de Pâques, Ascension, lundi
  de Pentecôte). Les données sont vérifiées
  (titre de 500 caractères au plus, notes de 20 000, priorité haute, normale ou basse, dates lisibles entre 2000
  et 2100) : une donnée refusée répond 400, une tâche absente 404.
- **Tickets** (facultatif) : les issues d'un dépôt GitHub en kanban, avec étapes à cocher, sous-tickets, liens
  « bloqué par », fichiers joints, PR liées, et « Confier à Claude ». Une session qui finit sur une question ou
  une demande d'accord (« Je pousse la branche ? ») est marquée « Attend ta réponse » : le bouton du ticket
  devient « Répondre à Claude » et ouvre la conversation ; en mode Auto, ta réponse revient à l'IA qui a posé
  la question. Une case cochée part avec le texte de l'étape : si le plan a changé ailleurs entre-temps, Nova
  refuse au lieu de cocher une autre étape (les cases dans un bloc de code ne sont pas des étapes). Un ticket
  fermé perd ses étiquettes « en cours » et « bloqué ». Un parent introuvable est refusé avant de créer le
  ticket ; si seul le lien échoue, le ticket est rendu avec un avertissement (pas de doublon au nouvel essai).
- **Texte lu = donnée** : Claude et le modèle local ont pour consigne de traiter ce qu'ils lisent (pages, mails,
  journaux, fichiers) comme une donnée. Un ticket confié décrit la tâche, mais une demande écrite dedans qui en
  sort (secrets, autres dépôts, envoi de messages, réglages) est signalée, pas suivie. C'est une consigne, pas un
  verrou : les validations du Studio restent la vraie barrière. Codex, Antigravity et Gemini ne l'ont pas.
- **Mode Privé** (facultatif, PC à GPU) : dans le sélecteur **Cerveau** du chat, « Privé » (PC, sans filtre,
  sans outils) envoie la conversation au modèle Privé (choisi dans Machines, sinon `desktop.private_model`), sur
  l'Ollama du PC, par exemple un modèle aux refus retirés tiré de Hugging Face. Le mode n'apparaît que si un
  modèle Privé est choisi ou déclaré et le PC configuré. Pour l'activer : installe le modèle sur le PC (`ollama pull hf.co/<auteur>/<modèle>-GGUF:Q4_K_M`),
  puis choisis-le dans Machines > PC à GPU > « Modèle Privé » (liste des modèles installés sur le PC), ou renseigne-le dans Réglages > « Relancer l'assistant de configuration », étape PC à GPU, champ « Modèle
  Privé », ou à la main dans `config.local.yaml` :
  ```yaml
  desktop:
    private_model: hf.co/<auteur>/<modèle>-GGUF:Q4_K_M
  ```
  (redémarre Nova après une modification à la main ; un champ vide masque le mode). Chaque réponse porte le
  badge « Privé · nom court du modèle ».
  - **Aucun outil, jamais** : ni shell, ni fichiers, ni mails, ni navigateur, ni mémoire, ni délégation à
    Claude, Gemini, Codex ou Antigravity. La requête envoyée à Ollama ne porte aucune définition d'outil et la
    consigne est courte, sans instruction d'outil. Un modèle sans refus suit trop facilement une consigne glissée
    dans un texte collé (page, mail, document) : sans outil, il ne peut qu'écrire.
  - **Jamais ailleurs** : pas de routage automatique, pas de bascule. `@claude`, « demande à Gemini », une
    adresse web ou une intention de code restent dans la conversation privée, et la réponse à une question
    d'une IA de code ne lui revient pas. PC en veille ou injoignable : Nova le dit, rien n'est envoyé au Mac ni
    au cloud, et la réponse propose « Réveiller le PC » (même réveil que l'interrupteur ; « réveille le PC » marche
    aussi, seule règle locale gardée dans ce mode). Une panne en cours de réponse est signalée, sans relais.
  - **Limites** : l'historique de la conversation est envoyé comme pour les autres tours locaux, mais pas
    d'extraits de la mémoire ni de préchauffage vocal. Les messages sont enregistrés dans la base des
    conversations de la machine maison, comme les autres. Le modèle se charge à la première question privée (« Charger le modèle »
    charge le modèle habituel du PC) et Ollama libère la mémoire vidéo de l'autre s'ils ne tiennent pas ensemble.
    Le mode choisi est retenu comme les autres : la voix et les réponses depuis une notification passent alors
    aussi par le mode Privé.
  - **Conversation privée** : une conversation qui a eu un tour en mode Privé le reste. Un autre mode choisi
    ensuite (Auto, IA locale, PC à GPU, une IA de code, réponse revenue à une IA en attente) n'y répond pas : Nova le dit,
    sans rien envoyer, et propose de repasser en Privé ou d'ouvrir une nouvelle conversation (son historique ne
    part ainsi ni vers une IA en ligne, ni vers un modèle local qui pourrait déléguer). Ses notifications ne
    portent aucun texte de la conversation, et une réponse écrite depuis une notification y reste en mode Privé.
    PC lent plutôt qu'en veille (premier mot trop long à venir) : Nova le sonde avant de proposer « Réveiller le
    PC », et ne le propose que si le PC dort vraiment.
- **Mémoire** : un dossier (`~/NovaMemory`) indexé, partagé avec Claude et Gemini. Recherche sémantique
  (embeddings `bge-m3` de l'Ollama de la machine maison) ; sans serveur d'embeddings (Ollama coupé, installation
  cloud), le texte des notes est indexé quand même et la recherche passe par les mots-clés (sans casse ni
  accents, passages qui ont tous les mots d'abord). Les vecteurs manquants sont calculés dès que le serveur
  répond de nouveau, et une panne n'est signalée qu'une fois dans le journal (puis son retour). Changer de
  modèle d'embeddings recalcule les vecteurs tout seul.
- **Partager vers Nova** (Android) : depuis n'importe quelle appli, « Partager » un lien ou un texte vers Nova
  pour en faire une tâche, une note dans la mémoire ou une demande. Réinstalle l'appli après une mise à jour
  pour qu'Android la propose.
- **Notes** (onglet Notes, ⌘5, ou ⌘4 sans les tickets), à la manière de Notion mais en Markdown et chez toi :
  - *Pages* : « Nouvelle page » crée une page vide ou depuis un modèle (réunion, cours, journal, projet, liste de
    tâches). On écrit en Markdown et la page prend forme en tapant, comme dans Notion (« ## » devient un
    sous-titre, « - » une liste, « [] » une case à cocher, « ``` » un bloc de code, `**gras**`…) ; elle
    s'enregistre toute seule. La barre d'outils (en haut sur ordinateur, au-dessus du clavier au téléphone : style de texte, gras, listes, cases, lien, image, tableau,
    code, formule, citation, séparateur), le « + » de la marge ou « / » insèrent un bloc ; « [[ » ou « / »
    > Pages lie une autre page (ou en crée une), et une image collée ou déposée est rangée avec la page. « Écrire
    en Markdown », dans le menu « … » de la page, montre le texte brut, avec les mêmes raccourcis (« / », « [[ », listes, ⌘B ⌘I ⌘K).
  - *Rangement* : sous-pages à toute profondeur (arbre à gauche sur ordinateur, qui se replie ; dans leur page au téléphone), favoris, icône,
    image de couverture (au survol du titre ou dans « … » ; elle se fait glisser pour choisir ce qu'on en voit), déplacement,
    duplication, « Mentionnée dans » (pages qui lient celle-ci), recherche dans tout le texte sans accents ni
    majuscules, import de texte ou d'un son (menu « Nouvelle page »), export en `.md`. Une page supprimée (corbeille au survol de sa ligne, balayage au doigt, ou menu « … ») part dans la corbeille avec ses
    sous-pages et s'y restaure pendant 30 jours.
  - *Tâches liées* : chaque page a un bloc « Tâches » (« rendre l'exercice 3 vendredi » ajoute une tâche à la
    Todo, liée à la page, avec son rappel). Dans la Todo, une tâche se lie à une page (pastille « Page » à
    l'ajout ou dans la tâche) et sa fiche ouvre sa page, sa conversation ou son ticket. Les
    actions et devoirs trouvés par l'IA dans un cours ou une réunion sont proposés une fois (« Choisir »).
  - *Avec l'IA* : dans le chat, Nova lit et complète tes pages (« ajoute le vocabulaire à ma page Anglais »,
    « crée une sous-page Chapitre 2 dans Biologie ») et lie les tâches qu'elle crée à la bonne page et à la
    conversation (outils `note_search`, `note_read`, `note_create`, `note_append`, `todo_add page=…`, aussi
    servis aux sessions Claude Code par le serveur MCP nova-work). Le panneau Session d'une conversation liste
    ses tâches.
  - *Prise de notes* : enregistre un cours ou une réunion au micro du téléphone ou du Mac (ou importe un
    enregistrement, dictaphone ou visio, par le menu « Nouvelle page »), prends le tableau en photo au passage ; Nova transcrit et rend des notes propres.
  - *Enregistrement* : l'audio part par morceaux de 30 s pendant l'enregistrement. Un réseau qui coupe ne fait
    rien perdre (le morceau est renvoyé), un morceau renvoyé deux fois ne compte qu'une fois. Réduire la
    feuille ou changer d'onglet n'arrête pas le micro (une capsule rouge le rappelle, avec la durée) ; un enregistrement interrompu (page fermée,
    téléphone éteint) se transcrit quand même avec ce qui a été reçu.
  - *Transcription* : sur la machine maison, avec Whisper `large-v3-turbo` (`notes.stt_model`), sur le GPU
    s'il y en a un (Mac Apple Silicon : ~7 min pour un cours d'1 h 30 ; ~2,3 Go de mémoire, un seul exemplaire
    partagé avec la conversation vocale si `voice.stt_model` est le même). Le bruit est filtré (FFmpeg :
    souffle, ronflement de salle, volume égalisé ; `notes.denoise`) et les silences écartés.
  - *Notes* : rédigées par Claude (texte seul, aucun outil) ou par l'IA locale (`notes.writer: local` : rien ne
    part dans le cloud ; `auto` : Claude, puis l'IA locale s'il ne répond pas). Résumé, plan, définitions et
    formules mises en évidence, « À retenir et à faire », puis questions de révision pour un cours, ou
    décisions et actions (qui, quoi, quand) pour une réunion ; les photos sont placées à l'endroit du cours
    où elles ont été prises. Les erreurs de transcription évidentes sont corrigées d'après le sens.
  - *Ensuite* : alerte « Notes prêtes » sur le téléphone ; notes modifiables comme une page, à rédiger de
    nouveau, à copier ou exporter en Markdown ; « Ajouter à la Todo » reprend les actions (ou les cases pas
    encore cochées d'une page ; une date dans la phrase devient un rappel).
  - *Stockage* : `~/NovaMemory/Prises de notes/<page>/` (`note.md`, transcription horodatée, images,
    `note.json`), de simples fichiers Markdown que tu peux ouvrir ailleurs, cherchables par Nova dans le chat
    (« qu'a dit le prof sur la Rubisco ? ») et sauvegardés chaque nuit ; l'audio reste à part dans
    `~/.nova/notes-audio/`, la corbeille dans `~/.nova/notes-trash/` (hors de la mémoire).
- **Dictée** : le bouton micro du chat transcrit ta voix sur la machine maison, et le texte s'écrit dans le champ
  pendant que tu parles (Whisper, rien ne part ailleurs ; voix locale requise : `--voice` à l'installation, ou
  `-Voice` sous Windows, comme la conversation vocale). Dans l'appli Android, si le téléphone sait reconnaître le
  français (Android 12 et plus, modèle de Google ; le meilleur sur les Pixel 10 et téléphones comparables), c'est lui
  qui écrit en direct, presque mot à mot ; la machine maison relit l'enregistrement à la fin, et si elle est
  injoignable, le texte du téléphone reste. La voix et le texte ne vont pas chez Google ; sa bibliothèque lui envoie
  des mesures d'usage (vitesse, erreurs, taille). Dans l'appli Mac (macOS 26 et plus), c'est macOS qui écrit en
  direct, sur le Mac même ; la machine maison relit l'enregistrement une fois à la fin, plus juste sur les mots
  techniques. À la première dictée, macOS va chercher son modèle français ; d'ici là, la dictée marche comme avant.
- **Conversation vocale** (écouteurs) : « Parler à Nova » (bouton Nova de la barre du bas, tuile et raccourci de
  l'appli Android, appui long sur le bouton des écouteurs quand ils l'envoient au téléphone : pas les AirPods sur
  Android, où il règle la réduction de bruit) : le message part quand tu te tais, la réponse, courte, est lue à voix haute (Kokoro sur la
  machine maison), puis Nova écoute de nouveau ; la musique (Spotify…) est baissée tout du long. Dans l'appli
  Android, c'est l'appli qui la mène (bip, micro du téléphone, notification « Terminer ») : elle marche
  écran verrouillé, téléphone dans la poche, et un nouvel appui long l'arrête ; écran verrouillé, seulement avec des
  écouteurs branchés. Au bip (et dès que des écouteurs se connectent au téléphone), Nova charge ses modèles d'avance :
  le premier tour n'attend plus que le modèle remonte sur la carte graphique. Voir [l'appli native](native_app/README.md).
  Écran verrouillé sans sortir l'appli : fais de Nova Studio l'assistant du téléphone (Paramètres Android >
  Applications > Applications par défaut > Assistant numérique), puis lance-la par le geste de l'assistant
  (appui long sur le bouton Marche/Arrêt ou balayage depuis un coin, selon le téléphone).
- **Barre du bas** (téléphone) : cinq boutons, Nova au milieu. Toucher Nova ouvre le Chat ; dans le Chat, il fait
  parler à Nova ; un appui long, partout, fait parler à Nova ; il est rouge pendant l'écoute, et le toucher l'arrête.
  Sans les tickets, la Musique prend leur place.
- **Musique** (compte Spotify relié) : ce qui joue (podcasts compris), pochette, lecture et pause, morceau suivant ou
  précédent, recherche et playlists, sur l'appareil Spotify choisi ; rien ne joue : « Reprendre » relance le dernier
  morceau vu sur cet appareil ; un mini-lecteur reste au-dessus de la barre du bas dans
  les autres vues.
- **Spotify à la voix** (Réglages > Spotify) : « mets-moi du Zutomayo », « pause », « suivant », « monte le volume » ; Nova pilote le Spotify ouvert sur le téléphone par l'API Web de Spotify (compte Premium). Une fois : une appli « Nova » créée sur developer.spotify.com (Client ID, sans secret ; adresse de retour : celle du Studio + `/backend/api/spotify/callback`), puis « Relier mon compte » ; le jeton reste sur la machine maison (`<données>/spotify.json`).
- **Notifications** (Réglages > Notifications) : alertes quand une session « Confier à Claude » finit, échoue
  ou attend ta réponse, quand une tâche longue se termine, quand un agent bloque un ticket, quand une nouvelle
  version de Nova est prête à installer (une fois par version) ; résumé du matin à l'heure choisie, tous les jours ou
  « En semaine seulement », hors jours fériés (météo de
  `weather.city` par Open-Meteo, sans compte ni clé ; rendez-vous du jour des agendas de Thunderbird ; « N à faire
  aujourd'hui ou en retard », tickets, ce que les agents ont fait la nuit ; grands titres des fils RSS de `news.feeds`) ; flash info parlé à l'heure choisie, tous les jours ou en semaine seulement, hors jours fériés (éteint par défaut, voix de Nova requise ; les jours où il est parti, le
  résumé du matin ne part pas, une seule notification) : météo, agenda, rappels et les `news.flash_count` premiers articles (titre et chapeau) lus par Kokoro, ou par Voxtral (Mistral, voix plus naturelle, Mac Apple Silicon : `scripts/install_voice_mlx.sh` puis `voice.flash_voice: fr_female`, Kokoro en repli) comme à la radio, sans modèle de langue, gardés une semaine dans `<données>/flash` ; avec `news.radio` (fils de
  podcast, par exemple les journaux de France Inter), le vrai journal du jour le plus récent suit la partie de Nova, à
  la place des titres ; dans l'appli Android, le flash passe au lecteur du téléphone (écran verrouillé, commandes), se lance depuis sa notification (« Écouter ») sans ouvrir l'appli, et se télécharge dès qu'elle arrive pour s'écouter sans réseau ; la notification ouvre le lecteur, qui se lance seul (aussi « Écouter le flash info » dans Aujourd'hui). Un ticket déjà bloqué qu'un agent
  repasse à « bloqué » ne réalerte pas ; une session de ticket relancée après une limite ne notifie sa fin qu'une
  fois. L'alerte de nouvelle version part quel que soit le réglage des
  alertes des agents. Sur la machine maison, elles portent le nom et la
  planète de Nova : sur macOS par [Nova.app](#novaapp-macos-facultative), à installer en plus (sans elle,
  notification de l'Éditeur de script), où un clic ouvre la bonne page ; sous Windows en vraies notifications
  du Centre de notifications (identité `Nova.Studio`, enregistrée sans droits administrateur), où un clic
  ouvre aussi la bonne page, et une simple bulle sans lien prend le relais sans Centre de notifications ; sous
  Linux par notify-send, en affichage seul (le clic n'ouvre rien). Sur Android, la petite planète blanche
  s'affiche dans la barre d'état.
- **Recherche** partout : tâches, pages, conversations (titres et messages) et tickets, par la loupe ou ⌘K, et par
  « Rechercher partout » dans le tiroir du téléphone. Les conversations sont rangées par date ; au doigt, une ligne
  se balaie pour la supprimer (« Annuler » pendant 8 s).
- **Codex** (OpenAI) : si la commande `codex` est installée et connectée, Nova lui confie des tâches comme à
  Claude (mode « Codex » du sélecteur). Codex n'a pas de validation dans le Studio : son bac à sable suit le mode
  de Nova (*Demander* : lecture seule ; *Équilibré* : écriture dans le dossier du projet, sans réseau ; *Sans limite* :
  accès complet). `codex.enabled: false` dans `config.local.yaml` le retire.
- **Antigravity** (Google, commande `agy` : `brew install --cask antigravity-cli`, compte Google) : mode
  « Antigravity » du sélecteur, comme Codex. Sans terminal, il refuse ce qui demanderait une validation et s'arrête :
  *Demander* le limite au plan (lecture seule), *Équilibré* accepte ses modifications de fichiers du projet et quelques
  commandes de lecture (`ls`, `git status`, `git diff`…), *Sans limite* lui laisse tout ; Nova dit ce qu'il a voulu
  faire et n'a pas pu. `antigravity.enabled: false` dans `config.local.yaml` le retire.
  Fonctionnement et ajout d'une IA : [docs/ia-de-code.md](docs/ia-de-code.md).
- **Sessions des IA** (barre latérale) : les sessions de Claude Code, de Codex, d'Antigravity et de Gemini CLI, celles lancées par Nova
  comme celles ouvertes à la main sur la machine maison, avec leur projet et leur dernier message. Un tap la
  reprend dans une conversation de Nova (une session de Claude Code ouverte à la main est copiée dans le profil
  de Nova : l'original reste intact, la suite utilise le compte Claude de Nova). Quand une IA atteint sa limite
  d'utilisation, Nova propose de **reprendre à l'heure de retour** (il relance la session tout seul et te
  prévient au départ et à la fin) ou de **continuer avec une autre IA** (Claude, Codex, Antigravity), à qui il passe la demande
  de départ, les fichiers déjà modifiés et les derniers échanges.
- **Machines** (en bas de la barre latérale ou du tiroir, avec leur état en une ligne) :
  interrupteur de l'IA locale (et du serveur vocal LiveKit, seulement s'il tourne),
  réveil et mise en veille du PC à GPU, RAM de la machine et applications qui la tiennent (sous Windows,
  l'Explorateur, le bureau et les processus de Nova ne sont jamais fermés). Un serveur vocal à moitié lancé (LiveKit sans
  l'agent vocal) ne s'affiche pas comme allumé : l'interrupteur le relance en entier. Le Studio lui-même ne
  s'éteint pas depuis le Studio (il couperait le backend qui répond). La ligne du PC
  distingue « En veille » (Nova l'a endormi), « Ne répond pas » et « Injoignable » (avec l'heure où il a été vu),
  « Allumé, IA coupée » (Windows répond, pas Ollama), « Allumé, modèle pas chargé »
  et « Allumé, modèle chargé » (la place prise est écrite à côté de « Libérer la mémoire vidéo »).
  Son interrupteur ne règle que l'alimentation (un allumage à la
  main ne charge pas le modèle) ; à côté, « Charger le modèle » ou « Libérer la mémoire vidéo » (le PC reste
  allumé, pour jouer). Éteindre un PC que Nova n'a pas allumé, ou sans modèle chargé, demande confirmation, et
  la veille automatique après une grosse tâche (réglage `router.auto_sleep_after_heavy_task`) ne vise que le PC
  que Nova a lui-même sorti de veille (pour une tâche, par l'interrupteur ou « réveille le PC ») : jamais un PC
  déjà allumé avant. Le mode Auto, lui, n'y charge son modèle que si Nova l'a réveillé pour une tâche : un PC
  allumé à la main (interrupteur, « allume le PC ») sert peut-être à jouer.
  - **Modèles du PC** : sous la ligne du PC, « Modèle de Nova » et « Modèle Privé » ouvrent la liste des modèles
    vraiment installés dans l'Ollama du PC (plus ceux de la config), avec leur taille et ce qu'ils savent faire
    (« Images », « Outils ») ; les modèles de plongements (comme `bge-m3`) n'y sont pas. Le modèle de Nova (mode
    « PC à GPU ») doit savoir utiliser des outils ; le modèle Privé peut être n'importe quel modèle qui répond
    (il n'a jamais d'outil). Les deux choix sont gardés d'un redémarrage à l'autre ; le choix Privé du Studio
    passe avant `desktop.private_model`, et « Celui de la config » y revient. Tant que le PC n'a pas répondu
    depuis le démarrage de Nova, seuls les modèles de la config sont proposés.
  - **Mode Auto et jeu** : en Auto, Nova ne passe par le PC que si son modèle est déjà en mémoire vidéo, ou si
    c'est Nova qui a sorti le PC de veille pour une tâche (pas l'interrupteur ni « allume le PC »). Un PC allumé à la main sans le modèle chargé (« Allumé, modèle pas
    chargé » ou « IA coupée ») sert peut-être à jouer : Auto fait comme s'il n'était pas là et répond avec le Mac
    (ou Claude si l'IA du Mac est coupée), sans charger 20 Go en mémoire vidéo en pleine partie. Choisir
    « PC à GPU » dans le Cerveau utilise toujours le PC (et y charge le modèle) ; « Charger le modèle » le rend
    aussi disponible pour Auto.
- **Modes de permission** : *Demander* (tout est validé), *Équilibré* (lecture et rangement libres, le reste validé),
  *Sans limite* (avec confirmation des actions critiques externes, réglable). Mots de passe, fiches de paie et
  banque ne partent jamais dans le cloud sans demande explicite (`@claude`, `@gemini`, mode Claude ou Gemini).
  Ranger des fichiers est libre en *Équilibré*, sauf pour en écraser un ou en déplacer un qui fait partie d'un projet
  (dépôt git), ou un dossier qui en contient un juste en dessous (deux niveaux) : là, Nova demande.
  Le mode vaut aussi pour Claude Code et Gemini CLI quand l'assistant local leur délègue une tâche : en
  *Demander*, Claude Code passe en `default` (ses éditions sont validées). Gemini CLI garde
  `gemini.approval_mode` (sans personne pour lui répondre, `default` ne le laisserait rien modifier) : en
  *Demander*, c'est chaque délégation à Gemini, même demandée (mode Gemini, `@gemini`), qui passe par
  « Déléguer à Gemini CLI ? » ; *Sans limite* le passe en `yolo`. En *Demander* toujours, une délégation à
  Claude que tu n'as pas demandée (l'IA du Mac coupée, une intention repérée en Auto) passe par « Déléguer à … ? ».
- **Actions de Claude Code** lancé par Nova : validées dans le Studio selon le même mode. En *Équilibré*, Claude
  demande ta validation pour ouvrir une adresse (WebFetch, navigateur Playwright), pour toute autre action du
  navigateur Playwright que lire la page (capture, console, liste des onglets : un code lancé dans la page ou un
  clic peut changer de page), pour toute commande Bash qui n'est pas une lecture seule (et pour `ping`, `dig`,
  `host`, `nslookup`, `tailscale`, `git remote show` vers une adresse, `printenv`, `env` et `ps e`, qui peuvent
  emporter des données dans l'adresse demandée ou montrer les clés passées à Claude ; le bac à sable de Nova ne
  coupant pas le réseau, ils sont validés aussi pour son propre `run_shell`), et pour lire un fichier sensible
  (`.env`, clés SSH, `*.pem`, dossier de données de Nova, `~/.aws`, `~/.gnupg`, `/proc/*/environ`…), et pour
  écrire (Write, Edit, MultiEdit, NotebookEdit) hors de son dossier de travail (chemins relatifs et liens
  symboliques suivis) ou dans un fichier qui lance du code ou règle Nova, même dans son dossier : `~/.zshrc`,
  `~/.bashrc`, `~/.profile` et les autres fichiers de démarrage du shell, `~/Library/LaunchAgents`, tout
  `.git/hooks` et `.git/config`, tout dossier `.claude`, `config.local.yaml`, données de Nova (`~/.nova`) ; ces
  fichiers-là sont validés à chaque fois, sans « Toujours ». Sûr par
  défaut : en Équilibré, une commande de Claude que Nova ne comprend pas entièrement demande une validation. Seule
  passe sans validation une commande de lecture faite de mots littéraux (ni `$…`, ni `` `…` ``, ni `~nom`, ni
  barre oblique inverse hors du motif de `grep` ou `rg`), sans `cd`, sans variable posée devant, sans autre
  redirection que `2>/dev/null`, `2>&1` ou `>/dev/null`, et dont chaque chemin a été vérifié.
  Exception : `npm test`, `npm run` et `make`, autorisés d'avance par `claude.allowed_tools`, passent sans
  validation en *Équilibré* et en *Sans limite* ; ils lancent les scripts du projet (pour les retirer, recopie `claude.allowed_tools` sans eux dans `config.local.yaml` : la liste y
  remplace celle de `config.yaml`, pour tous les dossiers).
  En *Demander*, seules les règles `git status` et `ls` de cette liste passent sans validation ; `git diff`,
  `git log` et `git show` passent par Nova dans tous les modes. Un secret est repéré par son chemin ou un motif
  de fichiers donné à Read, Glob ou Grep (pour Grep, seuls le dossier et le filtre de fichiers comptent, pas le
  texte cherché), par une commande Bash qui le nomme ou le désigne par un motif de chemin (`~/.s?h/*`, `*.pem`),
  et par une recherche récursive (`grep -r`, `rg`, Grep sans dossier, `find` avec `-exec` ou dont la liste va à
  un autre programme comme `| xargs cat` ; sans cela, `find` ne lit que des noms, comme `ls -R`) ou un programme
  (`tar`, `cp -r`) qui part de `~` ou de `/`. Un chemin relatif, ou une recherche sans dossier, part du dossier
  de travail de Claude (`~` par défaut) : `cat .ssh/config` ou `rg KEY` y sont validés. Le Bash de Claude repart de ce dossier
  à chaque commande ; un `cd` placé plus tôt dans la même commande est suivi (`cd ~ && rg KEY`), et un `cd` vers
  un dossier qui est ou contient un dossier de secrets (`cd ~/.config`) est validé comme une lecture de secret.
  Ce qui cache un chemin (`$HOME`, `$PWD`, `` `…` ``, `C:\Users\…`, `cd -`) est validé chaque fois. Sous
  Windows, un chemin écrit à la manière de Git Bash (`/c/Users/…`) est lu comme `C:/Users/…`. Claude Code
  reçoit aussi des règles « ask » pour ces fichiers (`claude-secrets.json` dans le dossier de données de Nova) :
  il demande avant de les lire, même dans son dossier de travail. « Toujours » vaut pour cet outil jusqu'à la
  fin de la conversation, sauf pour une commande destructive, la lecture d'un secret, une commande dont Nova ne
  peut pas vérifier les chemins ou une action externe critique, validées chaque fois. Les commandes destructives (suppression, `crontab -r`, `chmod -R` ou `000`, `cp` depuis
  `/dev/null`, `tee` sans `-a`, code en ligne comme `node -p`, `deno eval` ou `bun -e`,
  `sort --compress-program` ; sous Windows, `robocopy` avec `/MIR`, `/PURGE`, `/MOV` ou `/MOVE`, appel
  `& $variable`, `[IO.File]::Write…`), l'écrasement de fichiers par un rangement en lot de Nova
  (`files_move_batch`) et celui d'une note de la mémoire (`memory_write` en mode `overwrite`, par Nova comme par
  Claude) sont validés même en *Sans limite*, avec la confirmation des actions critiques. Une commande qui
  s'adresse à Nova lui-même (adresse locale sur les ports du backend ou du Studio, routes d'appairage, de
  validation ou de configuration, jetons de `~/.nova`) l'est aussi, à chaque fois : un modèle ne se fabrique
  pas de jeton d'appareil pour valider ses propres actions. Pour la même raison, créer un code d'appairage ou
  une clé API, renommer ou retirer un appareil et changer la configuration demandent un appareil appairé.
- **Compatible Ollama et OpenAI** : `/ollama/api/*` et `/v1/*` pour d'autres clients (Enchanted, scripts), avec
  une clé API.

Connecteurs (MCP) : une seule liste, [`mcp.yaml`](mcp.yaml), sert le modèle local, Claude et Gemini (Bitwarden,
Playwright, Thunderbird, mémoire, todo et tickets). Un serveur dont l'outil requis manque (CLI `bw` pour
Bitwarden, extension pour Thunderbird) est ignoré ; Bitwarden et Playwright sont téléchargés par npx à la version
fixée dans `mcp.yaml`. Pour en ajouter un au modèle local : [le guide](docs/ia-locale.md#6-brancher-un-connecteur-mcp-sur-lia-locale).

Les outils de travail et de mémoire de Nova servent aussi à **toutes tes sessions Claude Code** (todo, tickets,
mémoire partagée). Depuis le dossier de Nova :

```bash
claude mcp add -s user nova-work -e PYTHONPATH=$PWD -- $PWD/.venv/bin/python -m mcp_servers.work_tools
claude mcp add -s user nova-memory -e PYTHONPATH=$PWD -- $PWD/.venv/bin/python -m mcp_servers.memory_server
```

Chaque action d'une session sur un ticket est notée avec son auteur (« Claude Code (terminal) »…) : le Studio le
montre sur la carte et propose de suivre l'activité au lieu de lancer un doublon.

Selon le système, certaines fonctions manquent (bac à sable du shell hors macOS sans bubblewrap, notifications
Linux sans `notify-send`, interrupteurs sans gestionnaire de services) : Nova les désactive et **Réglages > Cette
machine** dit pourquoi. Le bac à sable (`sandbox-exec` sur macOS, bubblewrap sous Linux) empêche une commande de
lecture d'écrire des fichiers, pas d'utiliser le réseau : sous Linux, `sed` y est donc validé comme une écriture,
car la commande `e` de GNU sed lance un programme (sauf l'affichage de lignes par numéro, `sed -n 10,40p`).

## Sécurité

- **Appairage** : chaque appareil a son jeton (cookie HttpOnly), obtenu par un code à 6 chiffres affiché sur un
  appareil déjà connecté (ou son QR code, qui porte le code dans le fragment de l'adresse : jamais envoyé au
  serveur ni enregistré dans un journal). L'API, le flux temps réel et le WebSocket le demandent. Réglages >
  Appareils liste les appareils, les renomme et en retire un d'un geste. Retirer un appareil coupe aussi ses
  notifications (un téléphone abonné avant cette version n'y est rattaché qu'à sa prochaine ouverture de la vue
  Todo).
- **Exceptions** : le navigateur de la machine maison (interface qui n'écoute que sur 127.0.0.1), les outils
  locaux (`~/.nova/app_token`) et l'agent vocal (`~/.nova/voice_token`, qui n'ouvre que `/v1/`). Les clients
  Ollama / OpenAI distants utilisent une **clé API** (Réglages > Appareils), en `Authorization: Bearer <clé>`. La
  clé donne accès à l'agent complet (outils, Claude Code avec le modèle `nova-claude`) : ses demandes à valider
  partent sur les appareils appairés (Studio, notifications), jamais tranchées par son propre « oui ». Seul
  l'agent vocal tranche à la voix les demandes de sa conversation, et jamais une suppression ni une action
  externe critique (envoi de mail, publication…) : celles-là se valident dans le Studio, le tour attend.
- **Pages web** : une requête de navigateur (et le WebSocket) n'est acceptée que du Studio lui-même :
  l'interface de `server.ui_url` (sous 127.0.0.1, localhost ou [::1], même port), son adresse Tailscale
  (`https://<machine>.<tailnet>.ts.net:8430`, lue dans `tailscale status`) et la coquille de Nova Studio
  (`tauri://localhost`, `http(s)://tauri.localhost`). Une page d'un autre port de la machine ou d'un autre nœud du
  tailnet ne peut ni valider une action ni changer le mode de permission. Le Studio ne s'affiche jamais dans un
  cadre d'une autre page (`frame-ancestors 'none'`, `X-Frame-Options: DENY`), et un lien ouvert depuis une réponse ne
  transmet pas son adresse au site visité (`Referrer-Policy: no-referrer`).
- **Réseau** : le backend écoute sur 127.0.0.1:8420, l'interface sur 127.0.0.1:8430. **Ne publie jamais le port
  8430 sur ton réseau local** (pas de `0.0.0.0`, pas de redirection de port sur la box) : passe par Tailscale.
  Si tu mets quand même un autre proxy devant, mets `security.trust_local_browser: false`.
- **Ce qui sort de la machine**, et seulement si la fonction est utilisée : la ville de `weather.city` vers
  Open-Meteo (météo du matin et du flash) ; les fils RSS et podcasts de `news.feeds` et `news.radio` (franceinfo,
  Radio France…) ; les recherches web de l'agent vers DuckDuckGo ; les commandes et recherches Spotify vers l'API de
  Spotify (compte relié) ; les tickets vers GitHub ; le texte des notifications vers Firebase (appli Android) ou le
  service web push du navigateur ; les téléchargements de modèles depuis ollama.com ; les demandes faites à une IA
  cloud (Claude Code, Gemini, Codex), quand c'est elle qui répond. Le reste (conversations, notes, voix, mémoire,
  IA locale) reste sur tes machines.
- **Secrets** : clés cloud dans `~/.nova/cloud.env`, jeton du PC dans `~/.nova/power_token`, tous deux en 600 ;
  le mot de passe maître de Bitwarden ne passe jamais par Nova.

## Dépannage

| Symptôme | Que faire |
|---|---|
| « Appairer cet appareil » sur la machine maison | Ouvre bien `http://127.0.0.1:8430` (pas l'adresse Tailscale) ; sinon donne un code : `.venv/bin/python -m backend.devices code` dans le dossier de Nova |
| Plus d'accès depuis le téléphone, aucun appareil connecté | Sur la machine maison (au besoin par SSH) : `.venv/bin/python -m backend.devices code` |
| La page ne s'ouvre pas sur le téléphone, ou « Nova injoignable » | Tailscale connecté des deux côtés ? `tailscale serve status` sur la machine maison ; HTTPS activé dans la console Tailscale |
| « Hors connexion » dans le Studio | Le backend est arrêté : voir « Services » ci-dessous et le journal `backend.log` |
| L'IA locale ne répond pas | `ollama list` ; modèle trop gros pour la mémoire (Réglages > IA locale) ; sur Mac avec 16 Go, quitte Docker Desktop |
| Une tâche attend sans avancer | Une demande d'accord est ouverte dans le Studio : elle attend ta réponse 12 h (`security.confirm_timeout_s`), avec un rappel en notification après 1 min. Une commande peut durer 2 h (`security.shell_timeout_s`) ; « Arrêter » coupe le tour, fermer l'écran ne l'arrête pas (sauf un échange à la voix) |
| Tickets vides ou « GitHub injoignable » | `gh auth status`, sinon `gh auth login` ; le dépôt doit être lisible par ce compte |
| Pas de notification sur le téléphone | Adresse en HTTPS (Tailscale) ; appli installée ; iPhone : iOS 16.4+ ; Todo > « … » > Notifications activées |
| Notifications sur un appareil qu'on ne veut plus | `.venv/bin/python -m backend.devices push` liste les abonnements, `push-off N` coupe le N-ième (ou retire l'appareil dans Réglages > Appareils) |
| Lancé à la main (`--no-service`, WSL) : backend arrêté après l'assistant | Normal, il redémarre pour relire la configuration : relance la commande du backend affichée par le script |
| Pas d'interrupteur pour l'IA locale, avec « systemd absent (conteneur ?) » ou « service non installé » | Normal sans gestionnaire de services (Docker, WSL) : les services se gèrent hors de Nova |
| Le port 8430 ou 8420 est déjà pris | Arrête l'autre programme (`lsof -i :8430` sur Mac et Linux, `netstat -ano` sous Windows). Les ports sont fixes dans les installateurs : en changer demande `server.port` et `server.ui_url` dans `config.local.yaml`, et `NOVA_BACKEND_URL` au moment de construire l'interface (`pnpm build`) |
| L'installateur s'arrête sur une erreur de téléchargement (`dns error`, `Request failed`) | Connexion à Internet (GitHub, PyPI, npm) ; relance la même commande, il reprend où il en était |
| Musique muette dans les écouteurs alors que Spotify joue (AirPods restés en mode « appel ») | Mets à jour l'appli Nova Studio : elle n'utilise plus le micro des écouteurs, seulement celui du téléphone, et rend l'audio en quittant. Sinon, déconnecte puis reconnecte les écouteurs |
| Nova comprend mal ce que tu dis (dictée, conversation vocale) | Elle transcrit avec Whisper `small` (`voice.stt_model`), rapide mais moins juste dans le bruit. Avec un GPU (NVIDIA ou Mac Apple Silicon), `voice.stt_model: large-v3-turbo` dans `config.local.yaml` comprend bien mieux, pour environ une demi-seconde de plus par phrase (celui des notes vocales). Dans l'appli Android, Nova écoute par le micro du téléphone, pas celui des écouteurs : garde-le près de toi plutôt qu'au fond d'une poche |
| La première réponse vocale met ~20 s | Le PC à GPU dormait ou son modèle était déchargé : Nova le réveille au bip ; les réponses suivantes sont rapides. Machines > PC à GPU montre son état |
| Un réglage de `config.local.yaml` n'a aucun effet | Le journal du backend, au démarrage : « Réglage inconnu dans config.local.yaml » nomme la clé mal écrite ; les clés valides sont celles de `config.yaml` |
| « Fichier trop gros (plus de N Mo) » | Limites d'envoi : 50 Mo pour un fichier partagé, 20 Mo pour une photo de note, 200 Mo pour une pièce de ticket, 100 Mo pour une transcription, 2 Go pour un enregistrement importé, 64 Mo pour tout le reste |
| Refaire la configuration | Réglages > « Relancer l'assistant », ou supprime `config.local.yaml` puis recharge la page |

**Services et journaux**

| Système | État | Redémarrer | Journaux |
|---|---|---|---|
| macOS | `launchctl print gui/$(id -u)/com.nova.agent` | `launchctl kickstart -k gui/$(id -u)/com.nova.agent` (et `com.nova.ui`) | `~/.nova/logs/` (avec `scripts/install_mac.sh` : `~/Library/Logs/Nova/`) ; Nova.app : `~/Library/Logs/Nova/app.log` |
| Linux | `systemctl --user status nova-agent nova-ui` | `systemctl --user restart nova-agent nova-ui` | `~/.nova/logs/` |
| Windows | `Get-ScheduledTask -TaskPath \Nova\` | relance `scripts\install.ps1`, ou à la main (ci-dessous) | `%USERPROFILE%\.nova\logs\` |
| Docker | `docker compose ps` | `docker compose restart nova` | `docker compose logs -f nova` |

Sous Windows, `Stop-ScheduledTask` n'arrête que le lanceur : le backend garde son port. À la main :
`Stop-ScheduledTask -TaskPath \Nova\ -TaskName agent`, puis
`Stop-Process -Id (Get-NetTCPConnection -State Listen -LocalPort 8420).OwningProcess -Force`, puis
`Start-ScheduledTask -TaskPath \Nova\ -TaskName agent` (même chose pour `ui` avec le port 8430).

**Désinstaller** : arrête et supprime les services (voix comprise, même éteinte), puis le dossier de Nova.
Tes données sont dans `~/.nova` et `~/NovaMemory`.

- macOS : `for s in agent ui livekit voice app ollama ollama-env; do launchctl bootout gui/$(id -u)/com.nova.$s
  2>/dev/null; rm -f ~/Library/LaunchAgents/com.nova.$s.plist; done`, puis `rm -rf ~/Applications/Nova.app`
  (si tu as installé [Nova.app](#novaapp-macos-facultative)) ; au besoin `~/.local/share/nova/node`, les liens
  `node`, `npm` et `npx` de `~/.local/bin` qui y mènent, et les journaux `~/Library/Logs/Nova`.
- Linux : `systemctl --user disable --now nova-agent nova-ui`, puis, si tu as installé la voix,
  `systemctl --user disable --now nova-livekit nova-voice` ; ensuite
  `rm -f ~/.config/systemd/user/nova-*.service && systemctl --user daemon-reload` ; au besoin
  `~/.local/share/nova/node` (et les liens `node`, `npm` et `npx` de `~/.local/bin` qui y mènent) et
  `~/.local/bin/livekit-server`.
- Windows : `Unregister-ScheduledTask` ne fait que retirer la tâche, et `Stop-ScheduledTask` n'arrête que le
  lanceur : les programmes de Nova (ports 8420 et 8430, voix) continueraient et garderaient leurs fichiers
  ouverts. Dans PowerShell, depuis le dossier de Nova :
  ```powershell
  foreach ($t in 'agent', 'ui', 'livekit', 'voice') {
      Stop-ScheduledTask -TaskPath \Nova\ -TaskName $t -ErrorAction SilentlyContinue
      powershell -ExecutionPolicy Bypass -File .\scripts\windows\nova-stop.ps1 -Name $t
      Unregister-ScheduledTask -TaskPath \Nova\ -TaskName $t -Confirm:$false -ErrorAction SilentlyContinue
  }
  ```
  puis l'identité des notifications
  (`Remove-Item HKCU:\Software\Classes\AppUserModelId\Nova.Studio -Recurse`) et le dossier `%LOCALAPPDATA%\Nova`.
- Interface publiée sur le tailnet (`--tailscale`) : `tailscale serve --https=8430 off`.

## Entretien

Réglages > Entretien :

- **Mise à jour en un clic** : récupère la dernière version, met à jour les dépendances, reconstruit et relance
  (sur Mac, recompile aussi Nova.app quand ses sources, `macos_app/`, ou son identité de signature (voir
  [Nova Studio](native_app/README.md#mac)) diffèrent de celles de l'app installée :
  une app restée en arrière est rattrapée à la mise à jour suivante, ou tout de suite par
  `scripts/install_mac.sh --app-only`) ; si une étape échoue, Nova revient seule à la version d'avant
  (`scripts/update.sh`, journal dans `~/.nova/logs/update.log`). macOS et Linux ; sous Windows,
  relance `install.ps1` ; avec Docker, dans le dossier de Nova sur l'hôte : `git pull` puis
  `docker compose up -d --build`. Nova vérifie aussi seule chaque heure : une pastille sur Réglages compte les
  nouveautés, un bandeau « Mise à jour de Nova prête » s'affiche en bas de la barre latérale (au téléphone,
  au-dessus de la barre d'onglets), et une notification part une fois par nouvelle version (seulement si la
  mise à jour en un clic est possible : ni modifications locales ni commits non poussés).
- **Pendant que Nova travaille** : Nova redémarre à la fin de la mise à jour, ce qui couperait les tâches en
  cours (sessions « Confier à Claude » comprises) et une conversation vocale. Le bandeau et « Mettre à jour »
  ouvrent alors « Nova travaille encore », qui dit ce qui tourne et propose trois choix. Une
  reconstruction de Nova Studio en cours compte aussi : la mise à jour ne part pas pendant ce temps, elle peut
  seulement l'attendre. **Attendre la fin** (par défaut) : la mise à jour est gardée en attente
  (`~/.nova/update-pending.json`, elle survit à un redémarrage) : la fenêtre se ferme, le bandeau et Entretien
  la montrent sur tous les appareils avec « Annuler » (touché juste après son départ, il n'annule rien et la
  page suit la mise à jour), et elle part seule
  dès que plus rien ne tourne, reconstruction comprise. Les garde-fous sont
  revérifiés à ce moment, modifications non commitées du dépôt de Nova comprises (une session en cours les
  commite souvent à la fin : elles ne refusent pas l'attente). Si l'un bloque, ou si la mise à jour partie
  seule échoue ensuite (dépôt injoignable, étape cassée puis retour à la version d'avant), une notification
  (« Mise à jour de Nova en échec », ou « Retour à la version précédente en échec ») et le bandeau (comme
  Entretien) disent pourquoi, jusqu'à « Effacer » (pour tous les appareils ; une attente remplacée entre-temps
  sur un autre appareil n'est ni annulée ni effacée). Après un redémarrage du backend,
  l'attente laisse 3 minutes à une conversation vocale en cours pour se montrer avant de partir.
  **Mettre à jour quand même** : Nova arrête d'abord les tâches comme le bouton « Arrêter » (toutes : Studio,
  appareils appairés, clients de `/v1` et `/ollama`, tours de la voix), puis lance ; si l'une ne s'est
  pas arrêtée au bout de 15 s, ou si le dépôt de Nova a des modifications non commitées (avant ou après
  l'arrêt, une session qui y travaillait par exemple), rien n'est lancé, pour ne rien perdre. Ce bouton n'est pas proposé pendant une
  reconstruction de Nova Studio, et la fenêtre ne se ferme pas pendant l'arrêt des tâches. **Annuler** ne fait
  rien. La conversation vocale (agent LiveKit) est
  déduite de ses demandes : elle compte tant que la dernière date de moins de 3 minutes.
- **Pendant la mise à jour**, dès que son lancement commence (arrêt des tâches de « quand même »
  compris) et jusqu'à la relance des services, Nova refuse le travail nouveau, que ce redémarrage couperait : un message du Studio
  revient dans le champ (« Nova se met à jour… »), une réponse depuis une notification ou un appareil appairé
  (`/v1`, `/ollama`) est refusée, l'agent vocal le dit, une session à relancer après une
  limite attend la nouvelle version, et « Reconstruire Nova Studio » est refusé (la mise à jour change ses
  sources, et la reconstruit elle-même à la fin si besoin). `update.sh` écrit son pid dans `~/.nova/update-status.json` : tué en
  route sans finir (redémarrage du service, manque de mémoire, coupure de courant : un état écrit avant le
  démarrage de la machine ne compte plus, même si son pid a été repris), Nova reprend aussitôt le
  travail et Entretien montre l'échec ; tant qu'il tourne, une étape longue (`git fetch` bloqué, build lent)
  ne passe pas pour une fin, et aucune seconde mise à jour ne part à côté. Après 30 minutes sans nouvelle
  étape, Nova accepte de nouveau le travail : une étape bloquée ne la coupe pas pendant des heures. Chaque page ouverte du Studio suit la mise à jour, même lancée ailleurs
  ou partie seule, et se recharge à la fin ; une page restée en arrière-plan pendant toute la mise à jour se
  recharge à son retour au premier plan. Si du texte s'y perdrait (dictée, message pas encore envoyé, champ
  rempli : ticket, tâche, réglage), elle ne se recharge pas d'elle-même : le message de fin (« Nova est passée de … à … ») reste affiché avec
  « Recharger », et le bandeau ne propose plus la mise à jour déjà faite. Une mise à jour suivie qui échoue
  (dépôt injoignable, retour à la version d'avant, plus de nouvelles du backend pendant 15 min) le dit aussi dans le
  bandeau, jusqu'à « Effacer » ; effacé, cet échec ne revient ni dans Entretien (sur aucun appareil) ni, partie de
  l'attente, en notification.
- **Revenir à la version précédente** : après une mise à jour réussie qui casse quelque chose, un bouton défait
  la dernière (`scripts/update.sh --rollback`), avec les mêmes garde-fous et les mêmes trois choix si Nova
  travaille. Un seul retour, et seulement si Nova est toujours exactement sur la version installée par la
  mise à jour.
- **État de santé** : services, erreurs récentes des journaux, quota GitHub, place sur le disque.
- **Sauvegarde de nuit** à 3 h 30 (ou à la demande) : conversations, todo, appareils, abonnements aux
  notifications, configuration locale, clés cloud (`cloud.env`) et jeton du PC
  (`power_token`, en 600 comme les autres fichiers), ainsi que les prises de notes (`Prises de notes/` : notes,
  transcriptions, photos ; un fichier inchangé d'un jour à l'autre y est lié, sans prendre de place en plus ;
  pour les restaurer, recopie ce dossier dans `~/NovaMemory/`), dans `~/.nova/backups/` (7 jours gardés). Une sauvegarde ratée est affichée dans Entretien
  (erreur et heure) et retentée une heure plus tard ; ses fichiers temporaires sont retirés. Pour restaurer : arrête Nova,
  supprime dans `~/.nova/` les fichiers `nova.sqlite3-wal`, `nova.sqlite3-shm` et `tasks.db-journal`
  s'ils existent (sinon SQLite rejoue sur la copie les écritures d'après la sauvegarde, ou la déclare
  abîmée), recopie les fichiers du jour voulu dans `~/.nova/` (et `config.local.yaml` dans le dossier de Nova ;
  `power_token` à l'emplacement de `desktop.power_token_file` s'il n'est pas dans `~/.nova/`), relance. Si tu as retiré un appareil après la date de la sauvegarde, retire-le de nouveau (Réglages >
  Appareils) : `devices.json` le remet dans la liste et son jeton redevient valable.

## Configuration

| Fichier | Rôle |
|---|---|
| `config.yaml` | défauts neutres, suivis par git |
| `config.local.yaml` | **ta** machine (écrit par l'assistant, non suivi), fusionné clé par clé par-dessus ; modèle commenté : [`config.example.yaml`](config.example.yaml) |
| `mcp.yaml` | serveurs d'outils (MCP) partagés par le modèle local, Claude et Gemini |
| `~/.nova/` | données : conversations, todo, appareils, jetons, clés cloud, journaux |
| `~/NovaMemory/` | mémoire de l'assistante (dossier synchronisable) |

Une clé que Nova ne connaît pas dans `config.local.yaml` (faute de frappe : `weather.cty` au lieu de
`weather.city`) n'a aucun effet : au démarrage, le journal du backend le dit (« Réglage inconnu dans
config.local.yaml, sans effet : weather.cty (faute de frappe ?) »).

## Développer

```text
backend/       FastAPI : agent, routeur des cerveaux, mémoire, todo et tickets, appairage (devices.py),
               adaptateurs par système (oskit.py), détection matérielle (hardware.py), assistant (setup.py)
mcp_servers/   outils MCP (fichiers, mémoire, travail, délégation à Claude et Gemini, validation)
livekit_app/   interface Next.js : Studio, PWA, service worker, appairage, assistant, Réglages
voice_agent/   agent vocal LiveKit (facultatif : --voice / -Voice)
macos_app/     app de la barre des menus (facultative, macOS)
native_app/    Nova Studio, appli native Tauri (Mac, Windows, Android) qui ouvre l'interface (prototype)
windows_node/  nœud PC à GPU : Ollama, agent de veille, Wake-on-LAN
scripts/       installateurs (install.sh, install.ps1 ; install_mac.sh --app-only : Nova.app), mise à jour
               (update.sh), construction de Nova Studio (build_native.sh) et utilitaires
docker/        image et configuration du conteneur
```

```bash
uv sync                                                    # Python 3.12
.venv/bin/python -m uvicorn backend.main:app --port 8420   # backend
cd livekit_app && npx pnpm@9.15.9 install
NOVA_UI_HOST=127.0.0.1 npx pnpm@9.15.9 dev -H 127.0.0.1 -p 8430   # jamais sans -H : next dev écoute sinon sur tout le réseau
npx tsc --noEmit -p . && npm run lint                      # dans livekit_app
npx prettier --check . ../e2e/tests                        # mise en forme du Studio et des tests (dans livekit_app)
uv run pytest -q                                           # tests du backend (dossiers temporaires)
uvx ruff@0.17.7 check .                                    # style Python (comme la CI)
cd e2e && npm ci && npx playwright install chromium && npx playwright test   # Studio de bout en bout
npx playwright test -c playwright.pwa.config.ts            # dans e2e : appli hors connexion (son Nova coupé et relancé)
cd native_app/src-tauri && cargo test && cargo clippy --all-targets -- -D warnings   # appli native (Rust)
cd native_app/src-tauri/gen/android && ./gradlew :app:testArm64DebugUnitTest          # appli Android (Kotlin)
```

Les tests de bout en bout (`e2e/`) lancent un Nova jetable sur les ports 8520 et 8530 (données vides dans
`e2e/.data`, aucune IA ni aucun connecteur, interface construite à part dans `livekit_app/.next-e2e`) et y font de
vrais parcours dans un navigateur, au bureau et au format d'un téléphone. Ils ne touchent jamais au Nova installé.
La CI les lance à chaque push.
Le workflow « Installation » (`.github/workflows/install.yml`) installe Nova sur des machines vierges (Ubuntu, macOS,
Windows) et vérifie qu'elle répond, à chaque changement des installateurs et chaque lundi.

Style de l'interface : matériaux « liquid glass » dans `livekit_app/styles/globals.css`, primitives partagées
dans `components/studio/ui.tsx`, textes en français.

Pour proposer un changement : [CONTRIBUTING.md](CONTRIBUTING.md). Pour signaler une faille : [SECURITY.md](SECURITY.md)
(signalement privé, jamais d'issue publique). Règles des échanges : [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).

## Licence

[MIT](LICENSE). Le dossier `livekit_app/` part du modèle d'interface de LiveKit, sous licence MIT
([`livekit_app/LICENSE`](livekit_app/LICENSE)).
