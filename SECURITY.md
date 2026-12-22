# Sécurité

## Signaler une faille

**Pas d'issue publique.** Utilise le signalement privé de GitHub : onglet **Security** du dépôt, puis
**Report a vulnerability** (<https://github.com/QuentinBastos/nova/security/advisories/new>). Seul le mainteneur le
lit ; vous échangez en privé jusqu'à la correction.

Indique :

- la version de Nova (`/api/health` ou Réglages > Entretien) et le système de la machine maison ;
- ce qu'une personne pourrait faire (lire, écrire, lancer une commande…) et depuis où (téléphone appairé, autre
  appareil du tailnet, réseau local, Internet) ;
- comment le reproduire, sans données personnelles (masque noms, adresses, jetons, nom de machine et de tailnet).

Tu recevras une réponse dès que possible. Une fois corrigée, la faille est décrite dans l'avis publié par GitHub,
avec ton nom si tu le souhaites.

## Ce qui compte comme une faille

Tout ce qui contourne ce que décrit la section [Sécurité du README](README.md#sécurité) : appairage, jetons, pages
web acceptées, validation des actions, données qui sortent de la machine. Nova tourne chez toi et ne doit être
joignable que par Tailscale : un port 8430 publié sur Internet par sa configuration n'est pas une faille de Nova.

## Versions suivies

Seule la dernière version de `main` est corrigée. Nova se met à jour depuis Réglages > Entretien.
