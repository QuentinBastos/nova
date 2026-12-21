# IA locale, PC à GPU ou cloud : quel cerveau pour Nova ?

Nova sait répondre de trois façons, que l'on peut combiner :

| Cerveau | Où il tourne | Pour qui | Ce qu'il faut |
|---|---|---|---|
| **IA locale** | la machine maison, par [Ollama](https://ollama.com) | tout ce qui est privé, hors ligne, gratuit | assez de mémoire (voir le tableau) |
| **PC à GPU** | un PC Windows avec carte graphique, réveillé à la demande | les gros modèles, rapides | `windows_node/` sur le PC, Tailscale |
| **Cloud** | Claude Code (et Gemini, facultatif) | code, navigateur, longues tâches, petites machines | un compte Claude, ou une clé API |

En mode **Auto**, Nova choisit : le local pour le courant et tout ce qui est sensible (mots de passe, fiches de
paie, banque ne partent jamais dans le cloud, sauf demande explicite : `@claude`, `@gemini`, mode Claude ou
Gemini), Claude pour le code et les tâches longues.

## 1. Ce que ta machine peut faire tourner

L'assistant de premier lancement (et Réglages > IA locale et cloud) détecte la machine et conseille un modèle.
En ligne de commande, dans le dossier de Nova :

```bash
.venv/bin/python -m backend.hardware
```

Règle utilisée : un modèle doit tenir dans la mémoire **libre** pour lui.

| Machine | Mémoire comptée pour le modèle | Modèle conseillé |
|---|---|---|
| Mac Apple Silicon 8 Go | ~60 % de la mémoire unifiée, soit ~5 Go | `gemma3:4b` (réponses simples) |
| Mac Apple Silicon 16 à 24 Go | ~10 à 14 Go | `gemma4:12b` |
| Mac Apple Silicon 32 Go et plus | ~19 Go et plus | `gemma4:26b` |
| PC avec carte de 8 Go de VRAM | ~7 Go | `gemma3:4b` |
| PC avec carte de 12 à 16 Go de VRAM | ~11 à 14 Go | `gemma4:12b` |
| PC avec carte de 20 Go de VRAM et plus | ~18 Go et plus | `gemma4:26b` |
| Sans carte graphique (processeur seul) | ~la moitié de la RAM | `gemma3:4b` dès 8 Go, `gemma4:12b` dès 18 Go, **lent** |
| Moins de 8 Go | trop peu | **cloud** |

Il faut aussi `bge-m3` (~1,2 Go) pour la recherche dans la mémoire de Nova.

Sur Mac, Docker Desktop réserve sa mémoire en entier : avec 16 Go, coupe Docker avant d'allumer l'IA locale.

## 2. Installer Ollama

| Système | Commande |
|---|---|
| macOS | `brew install ollama`, ou l'appli Ollama.app depuis https://ollama.com/download |
| Linux | `curl -fsSL https://ollama.com/install.sh \| sh` (demande sudo, crée le service `ollama`) |
| Windows | `winget install Ollama.Ollama` |
| Docker | déjà fourni par `docker-compose.yml` (service `ollama`) |

Puis le modèle (exemple pour une machine de 16 Go) :

```bash
ollama pull gemma4:12b
ollama pull bge-m3
```

`scripts/install.sh --ollama` (ou `install.ps1 -Ollama`) fait les deux étapes avec le modèle conseillé.
Avec Docker : `docker compose exec ollama ollama pull gemma4:12b`.

Le modèle choisi se règle dans l'assistant ou dans `config.local.yaml` :

```yaml
mac:
  model: gemma4:12b
```

### Carte graphique

- **NVIDIA** : pilote récent ; Ollama s'en sert tout seul. Docker : `nvidia-container-toolkit` puis décommenter le
  bloc `deploy` de `docker-compose.yml`.
- **AMD** : ROCm sous Linux (image `ollama/ollama:rocm` en Docker), pilote Adrenalin sous Windows.
- **Apple Silicon** : rien à faire, la mémoire est partagée avec la carte.

## 3. Un PC à GPU en plus (facultatif)

Si la machine maison est modeste mais qu'un PC de jeu dort à côté, Nova peut le réveiller pour les gros modèles :

1. Sur le PC Windows, console administrateur :
   `powershell -ExecutionPolicy Bypass -File .\windows_node\setup_windows.ps1`
   (Ollama, agent de veille, pare-feu limité à Tailscale ; affiche l'IP Tailscale, l'adresse MAC et le jeton).
2. Dans l'assistant de Nova : « PC à GPU », avec l'IP et l'adresse MAC.
3. Sur la machine maison : coller le jeton dans `~/.nova/power_token` (`chmod 600`).

Le Wake-on-LAN doit être activé dans le BIOS du PC, câble Ethernet branché. Si la machine maison n'est pas sur le
même réseau que le PC, un relais allumé sur ce réseau (`desktop.wol.ssh_relay`, joint en SSH par clé) envoie le
signal : il lui faut `python3` et la commande `ip` (Linux) ou `arp` (macOS). Il sert aussi à dire si le PC est
allumé mais absent de Tailscale.

Les services du PC tournent sur une copie d'Ollama placée dans `Program Files\NovaNode` : après une mise à jour
d'Ollama sur le PC, relance `windows_node\setup_windows.ps1` (console administrateur).

## 4. Le cloud

### Claude Code (recommandé)

```bash
npm install -g @anthropic-ai/claude-code                     # Windows, macOS avec le Node de Homebrew
npm install -g --prefix ~/.local @anthropic-ai/claude-code   # Linux, ou Node installé par Nova (claude dans ~/.local/bin)
CLAUDE_CONFIG_DIR=~/.nova/claude claude     # macOS, Linux : puis /login avec ton compte Claude
```

Sous Windows, la connexion se lance dans PowerShell :

```powershell
$env:CLAUDE_CONFIG_DIR="$env:USERPROFILE\.nova\claude"; claude   # puis /login avec ton compte Claude
```

Si `npm` ou `claude` restent introuvables : sous Windows, ouvre un nouveau terminal ; sous Linux, reconnecte-toi
(ou lance `. ~/.profile` dans le terminal), un nouveau terminal ne suffit pas toujours. Sur macOS, quand Node a
été installé par Nova (pas de Node 24 ou plus sur le Mac à l'installation ; il est alors dans
`~/.local/share/nova/node`), ses commandes sont dans `~/.local/bin`, qu'aucun terminal ne regarde par défaut :
ajoute-le une fois avec `echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zprofile`, puis ouvre un nouveau
terminal.

Avec Docker, Claude Code est déjà dans l'image :
`docker compose exec -e CLAUDE_CONFIG_DIR=/data/.nova/claude nova claude`, puis `/login`.

Nova utilise un profil Claude à lui (`~/.nova/claude`), séparé de ton Claude Code habituel. Sans compte, une
**clé API** Anthropic (https://console.anthropic.com) se colle dans l'assistant (étape « Intelligence », choix
« Cloud » ou « Les deux »).

### Gemini (facultatif)

La connexion par compte Google personnel n'est plus acceptée par Gemini CLI ; une **clé API** Gemini
(https://aistudio.google.com/apikey) collée dans l'assistant l'active pour la veille et les gros documents :

```bash
npm install -g @google/gemini-cli
```

### Où vont les clés

Dans `~/.nova/cloud.env` (lisible par toi seul), jamais dans `config.local.yaml` ni sur les autres appareils.
Nova les passe à Claude Code et à Gemini CLI quand il les lance. Pour en retirer une : supprime la ligne du
fichier, puis relance Nova.

## 5. Que choisir ?

- **Mac de 16 Go ou plus, ou PC avec une carte de 12 Go** : « Les deux ». Local par défaut, Claude pour le code.
- **Petite machine (8 Go), Raspberry Pi, vieux portable** : « Cloud ». La machine sert de maison, Claude réfléchit.
- **Tout privé, rien dans le cloud** : « Locale », et rien d'autre à installer.

## 6. Brancher un connecteur (MCP) sur l'IA locale

Un serveur MCP n'est pas lié à un modèle : c'est un petit programme qui expose des outils, et c'est le client
qui les passe au modèle. Pour l'IA locale, ce client est Nova lui-même ([`backend/mcp_hub.py`](../backend/mcp_hub.py)) :
il lance les serveurs déclarés dans [`mcp.yaml`](../mcp.yaml) avec `targets: [local]` et montre leurs outils au
modèle d'Ollama (ou du PC à GPU). Un serveur qui n'est qu'à toi (ton compte Sentry, un outil de ton travail) va dans
`mcp.local.yaml`, à côté : même forme, jamais versionné, et une mise à jour de Nova n'y touche pas. Les appels ne sortent pas de la machine ; seul ce que fait le serveur lui-même
peut aller sur internet.

Un serveur en ligne (adresse https://…, connexion à ton compte) passe par la passerelle
[`mcp-remote`](https://www.npmjs.com/package/mcp-remote), qui ouvre le navigateur pour te connecter la première fois :

```yaml
servers:
  sentry:
    command: npx
    args: ["-y", "mcp-remote@0.19.0", "https://mcp.sentry.dev/mcp"]
    targets: [local]
    expose: [find_projects, search_issues, get_issue_details]
```

N'importe quel serveur MCP qui se lance en ligne de commande (stdio) convient, par exemple ceux de
[l'annuaire officiel](https://github.com/modelcontextprotocol/servers). Un exemple, pour lire un dossier :

```yaml
servers:
  documents:
    command: npx
    args: ["-y", "@modelcontextprotocol/server-filesystem@2.4.3", "~/Documents"]
    targets: [local]                          # local, claude, gemini : qui y a accès
    expose: [list_directory, read_text_file]  # les seuls outils montrés au modèle local
    risk: {read_text_file: read}              # sinon déduit du nom (send, delete… = critique)
```

- **`expose`** compte beaucoup : un modèle de 9 à 12 milliards de paramètres se perd vite dans une longue liste
  d'outils. Garde les trois ou quatre utiles.
- Le modèle doit savoir appeler des outils : Gemma 4, Qwen 3 et Llama 3.1 ou plus récents le font.
- `requires` (un fichier) ou `requires_cmd` (une commande) font ignorer le serveur sur une machine où il ne peut
  pas marcher ; `enabled: false` le coupe sans l'effacer.
- Après une modification de `mcp.yaml` : **Réglages > Connecteurs (MCP) > Relire mcp.yaml**, sans redémarrer
  Nova. Un fichier mal écrit est refusé et les serveurs qui tournent continuent.
- **Réglages > Connecteurs (MCP)** montre aussi l'état de chaque serveur pour l'IA locale (prêt et ses outils, en
  panne et pourquoi, ignoré et pourquoi), un interrupteur pour le couper ou le rallumer (choix gardé, `mcp.yaml`
  reste tel quel) et un bouton pour le relancer. Un serveur qui plante en plein travail est relancé tout seul au
  prochain appel ; un nom de `expose` que le serveur n'a pas est signalé.

Les autres clients d'IA locale savent aussi le faire (LM Studio, Open WebUI, Goose…), mais avec Nova, une seule
liste sert le modèle local, Claude et Gemini.
