# Brief pour la session Claude Code sur le PC fixe Windows

À coller tel quel dans Claude Code, ouvert **en administrateur** dans le dossier du dépôt `nova` cloné sur le PC.

---

Tu prépares ce PC Windows (Ryzen 7 7800X3D, RX 7900 XT 20 Go, 32 Go DDR5) comme nœud de calcul de Nova,
un assistant local-first dont le backend tourne sur un MacBook. Le Mac joint ce PC uniquement par Tailscale.
Tout le code est déjà écrit dans `windows_node/` ; ton travail est de l'exécuter, de vérifier et de corriger
ce qui coince sur CETTE machine. Ne modifie pas le backend Mac.

0. Pilote graphique : AMD Software (Adrenalin) à jour, sinon Ollama peut retomber sur le processeur.
   Vérifier la version installée et la proposer à la mise à jour si elle date de plus de six mois.
1. Prérequis : Tailscale installé et connecté au même tailnet que le Mac (`tailscale status`), câble Ethernet branché.
   Sinon : `winget install Tailscale.Tailscale`, puis connexion par l'utilisateur.
2. Lance : `powershell -ExecutionPolicy Bypass -File .\windows_node\setup_windows.ps1`
   (options : `-SkipModels`, `-RotateToken`, `-Models gemma4:26b,bge-m3`).
   Ollama doit être en version 0.40.25 ou plus (exigée par gemma4 ; apporte les corrections de l'accélération MTP de Qwen4) : `ollama -v`, sinon `winget upgrade Ollama.Ollama`.
3. Vérifie, et corrige le script si une étape échoue :
   - `Get-Service OllamaService, NovaPowerAgent` : les deux `Running`, démarrage automatique.
   - `C:\ProgramData\OllamaService\OllamaService.log` : la RX 7900 XT (gfx1100) est détectée en ROCm, pas de repli CPU.
     Si l'iGPU du 7800X3D est pris à la place, ajuste `HIP_VISIBLE_DEVICES` (ou désactive l'iGPU dans le BIOS).
   - `ollama run gemma4:26b "bonjour"` répond, puis `ollama ps` montre `100% GPU`.
   - `Invoke-RestMethod http://<IP_TAILSCALE>:8421/health` répond `ok`.
   - `powercfg /waketimers` ne liste rien d'actif (minuteurs de réveil coupés par le script).
   - `powercfg /a` liste « Veille (S3) ». Si seul « Veille moderne (S0) » apparaît, le signaler : le WoL depuis la veille
     ne marchera pas de façon fiable, il faudra régler le BIOS.
   - Règles pare-feu « Nova … (Tailscale) » limitées à 100.64.0.0/10, et aucune autre règle n'ouvre 11434 au LAN.
4. Test de veille (prévenir l'utilisateur avant, la machine va s'endormir) :
   `Invoke-RestMethod -Method Post -Uri http://<IP>:8421/sleep -Headers @{Authorization="Bearer <jeton>"} -Body '{}' -ContentType application/json`
5. Rends à l'utilisateur, en français : l'IP Tailscale, l'adresse MAC Ethernet, le jeton (à copier dans `~/.nova/power_token`
   sur le Mac), les modèles installés avec leur occupation VRAM, et tout ce que tu as dû corriger.

Réglages BIOS à faire à la main (le script ne peut pas) : Wake on LAN / « Power On By PCI-E » activé, ErP désactivé.
