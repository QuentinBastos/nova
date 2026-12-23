# Refonte design de Nova Studio — iOS / Liquid Glass

But : garder ce qui marche, mais **alléger**. Moins d'infos à l'écran, une hiérarchie claire,
du verre dépoli assumé, des gestes et transitions iOS. On ne refait pas l'app : on raffine,
**écran par écran**, sans rien casser.

Maquettes validées : [`docs/maquettes-refonte.html`](maquettes-refonte.html) (à ouvrir dans le
navigateur). Quand ce plan et les maquettes se contredisent, **les maquettes l'emportent**.

### Décisions prises avec les maquettes

- **Titre des vues** : grand titre à gauche, qui se réduit au centre de la barre quand on défile
  (comme les Réglages d'iOS), au lieu d'un titre centré partout.
- **Bouton menu à gauche dans toutes les vues**, actions à droite dans une seule capsule de verre.
- **Contenu en cellules opaques** (`cell`), verre réservé à ce qui flotte ; aucun dégradé.
- **Bouton central** : bulle neutre hors du Chat (ouvre le Chat), ondes bleues dans le Chat (parle à
  Nova), carré rouge pendant la conversation vocale (l'arrête). Le micro du champ ne sert qu'à dicter.
- **Pastilles d'onglet** : rouges, pour ce qui alerte seulement (ticket bloqué, tâche en retard).
- **Un seul bouton pour le cerveau et les permissions**, choix rangés par « Reste à la maison » et
  « Passe par internet ». Permission du milieu renommée « Équilibré » (« Auto » désignait aussi un
  cerveau). « Sans limite » pose un bouclier rouge sur le bouton.
- **Conversation vide** : les raccourcis près du pouce ; tickets et rappels restent dans Aujourd'hui.
- **Demande de validation** : la commande à lancer reste toujours lisible sans rien déplier ;
  « Toujours » n'est jamais proposé pour une action externe ou un secret.

---

## 1. Principes directeurs

1. **Une idée par écran.** Un seul élément dominant ; le reste se révèle au geste (tap, « voir
   plus »), pas tout en même temps.
2. **Le secondaire se cache.** Identifiant du modèle, tokens/s, badges techniques, détails d'outils :
   repliés par défaut, accessibles d'un tap.
3. **Verre dépoli hiérarchisé.** `glass-thick` pour les surfaces qui flottent (barre d'onglets,
   feuilles, tiroir), `glass` pour les boutons de barre et le champ du Chat, `glass-menu` pour les
   menus. Le contenu est en `cell`, opaque. Jamais deux niveaux de verre empilés.
4. **Typographie iOS.** Titres `text-headline`/`text-title`, corps `text-body`, secondaire
   `text-footnote` en `text-label-2`. Deux tailles max par bloc.
5. **Couleur = sens, pas décoration.** `sys-blue` = action, `sys-green` = actif/ok, `sys-orange` =
   attention, `sys-red` = erreur/stop. Le reste en gris (`label-*`). Jamais plus de 2 couleurs
   « système » visibles par carte.
6. **Respiration.** Marges généreuses (`px-4 py-3` mini), coins `rounded-card` (16) / `rounded-glass`
   (22), séparateurs `divide-inset` plutôt que des bordures pleines.
7. **Mouvement.** Transitions 160–300 ms `cubic-bezier(0.2,0.8,0.2,1)`, `motion-safe` seulement.
   Les feuilles montent, les cartes apparaissent, rien ne « saute ».

Tokens déjà en place à réutiliser (ne pas réinventer) : `glass`, `glass-thick`, `glass-thin`,
`glass-menu`, `glass-selected`, `cell`, `cell-press`, `divide-inset`, `hit-44`, `rounded-card`,
`rounded-[22px]`, couleurs `sys-*` et `label-*`/`fill-*` de `styles/globals.css`.

---

## 2. Chrome partagé (toutes les vues)

### Barre d'onglets (bas, téléphone) — `TabBar.tsx`
- **Garder** : 5 onglets, Chat au centre (micro). C'est bien.
- **Alléger** : libellés en `text-[10px]`, icône 22 px, pastille rouge pour ce qui alerte. Onglet
  actif : trait plus épais + `sys-blue`, inactifs `label-2` (contraste).
- Fond `glass-thick`, en gélule.

### En-tête de vue (haut, téléphone)
- Un seul modèle partout (`TopBar`, `PageHeader`) : **menu (gauche) · titre · actions (droite)**.
- Grand titre `text-large` et sous-titre dans le contenu ; au défilement, le titre `text-headline`
  apparaît au centre de la barre, sur un fond noir presque opaque.
- Boutons ronds `glass` de 40 px, `hit-44` ; plusieurs actions partagent une capsule.

### Cartes
- Modèle unique : `cell rounded-card`, titre `text-subhead` + valeur/état à droite, une ligne de
  détail `text-footnote text-label-2` max. « Voir plus » pour le reste.

---

## 3. Par vue

### 3.1 Chat — *priorité 1 (le plus chargé)*
Fichiers : `ChatThread.tsx`, `Composer.tsx`, `ActivityBar.tsx`, `ToolCard.tsx`, `AgentTrace.tsx`.

**Problèmes actuels**
- L'identifiant du modèle en toutes lettres (`hf.co/exemple/…:IQ3_M`) écrase le haut de chaque
  réponse.
- Les cartes d'outils (`memory_search`, `run_shell`…) empilées prennent toute la hauteur.
- Barre d'activité + badge moteur + sélecteurs moteur/permission dans le composer : beaucoup de
  commandes visibles d'un coup.

**Refonte**
- **En-tête de réponse discret** : juste une petite puce moteur (« PC à GPU ») en
  `text-footnote text-label-2`. L'identifiant complet du modèle se révèle au tap sur la puce
  (popover), plus jamais en pleine largeur.
- **Outils repliés** : par défaut, une seule ligne grise « Nova a utilisé 4 outils · voir » ;
  tap → la liste `ToolCard` se déplie. Pendant l'exécution, on montre seulement l'étape en cours
  (déjà le cas via `ActivityBar`).
- **Composer épuré** : une seule rangée — champ + micro + envoyer. Le choix du moteur et des
  permissions passe dans **un seul bouton compact à gauche** (puce « Auto · PC ») qui ouvre une
  `glass-menu` ; plus deux menus côte à côte.
- **Barre d'activité** : une ligne fine `glass-thin` au-dessus du champ, trois points + libellé
  court + chrono ; pas de cadre épais.
- Bulles utilisateur `sys-blue-fill`, réponses sans bulle (texte pleine largeur, déjà le cas), plus
  d'air entre les tours.

**Instructions**
- `ChatThread` : remplacer le bloc identifiant modèle par `<EnginePill engine model />` (nouveau,
  popover au tap). Regrouper `tools` dans un `<ToolDisclosure>` fermé par défaut.
- `Composer` : fusionner `modeOpt` + `permOpt` dans un composant `<EngineControl>` unique (puce +
  `glass-menu`). Garder dictée et envoi à droite.
- Supprimer les libellés redondants (« Cette conversation est avec X » → l'icône de la puce suffit).

### 3.2 Aujourd'hui — *priorité 2*
Fichiers : `work/TodayView.tsx`, `FlashPlayer.tsx`, `MiniPlayer`.

**Problèmes** : plusieurs blocs concurrents (brief, flash, musique, tâches urgentes) sans dominante.

**Refonte**
- **Salutation + date** en grand en haut (`text-title`), sobre.
- **Une carte « brief du matin »** dominante (verre), avec le flash info jouable en un bouton rond.
- En dessous, **au plus deux rappels** « à faire aujourd'hui » (les plus urgents), puis un lien
  « Tout voir » vers Todo. Pas la liste complète ici.
- Mini-player musique : seulement s'il y a une lecture en cours, en bas, discret.

**Instructions**
- `TodayView` : hiérarchiser en sections `max-w-3xl`, une seule carte principale, limiter les todos
  affichés à 2–3 (`slice`), bouton « Tout voir » → `setView('todo')`.

### 3.3 Tickets — *priorité 4*
Fichier : vue Tickets (board), `nova-work`.

**Refonte**
- Liste épurée par statut (À faire / En cours / Fait) en sections repliables, une puce de couleur
  par statut, titre + 1 ligne d'extrait. Masquer labels/métadonnées derrière le tap sur la fiche.
- En-tête : filtre discret (segment iOS) au lieu de boutons multiples.

### 3.4 Todo — *priorité 3*
**Refonte**
- Liste de cases à cocher iOS (grande zone de tap, 44), regroupées par échéance (Retard /
  Aujourd'hui / À venir) avec en-têtes `text-footnote` discrets.
- Champ d'ajout `glass` collant en bas, une seule ligne. Swipe pour supprimer (geste iOS) plutôt
  qu'une poubelle toujours visible.

### 3.5 Notes — *priorité 5*
Fichiers : `notes/`, `NotesView`.
**Refonte**
- Liste de notes en cartes `glass` (titre + date + 2 lignes d'aperçu). Éditeur plein écran épuré,
  barre d'outils minimale qui apparaît à la sélection. Enregistrement vocal : un seul bouton rond
  rouge pulsant.

### 3.6 Musique — *priorité 7*
Fichier : `MusicView.tsx`.
**Refonte**
- Pochette grande et centrée, contrôles iOS (précédent/lecture/suivant) en verre, titre + artiste
  sobres, barre de progression fine. Le reste (file d'attente, appareils) derrière un geste.

### 3.7 Sessions des IA — *priorité 8*
**Refonte**
- Liste de sessions en cartes : fournisseur (icône), titre, état (puce de couleur), dernière
  activité. Actions (ouvrir / passer la main) au tap, pas toutes visibles.

### 3.8 Réglages — *priorité 2 (très dense)*
Fichiers : `SettingsSheet.tsx`, `*Section.tsx`.

**Problèmes** : beaucoup de rubriques et de sous-infos listées d'emblée.

**Refonte**
- **Liste de rubriques iOS** (icône teintée + titre + chevron), groupées : *Nova* (IA locale,
  Connecteurs, Appareils), *Services* (Notifications, Musique/Spotify), *Système* (Entretien &
  MàJ). Une rubrique = une page.
- Dans chaque rubrique, **cartes `cell` avec `divide-inset`**, valeurs à droite, détails repliés.
- Entretien : un résumé (disque, bases, quota) en une carte, les erreurs récentes derrière
  « Voir les erreurs ».

### 3.9 Tiroir / Machines — *priorité 6*
Fichiers : `SidebarConversations.tsx`, `SidebarMachines.tsx`.
**Refonte**
- Conversations : liste épurée (titre tronqué 1–2 lignes + extrait), groupes par jour discrets,
  recherche en haut. Suppression au swipe.
- Machines : chaque machine une carte `glass` avec un **gros interrupteur iOS** et une ligne d'état
  (« Allumé · modèle chargé »), bouton « Libérer la mémoire » secondaire. Replier les détails
  techniques du modèle.

---

## 4. Ordre de mise en œuvre (écran par écran, sans tout casser)

1. **Système partagé** : composant `EnginePill`, `EngineControl`, en-tête de vue unifié, barre
   d'onglets allégée. (Base réutilisée partout.)
2. **Chat** (le plus visible et le plus chargé).
3. **Réglages** + **Aujourd'hui** (densité).
4. **Todo** + **Tickets**.
5. **Tiroir / Machines**.
6. **Notes**, **Sessions des IA**, **Musique**.

À chaque étape : maquette validée → implémentation → tests (navigateur + règles) → déploiement.
On garde l'existant comme filet : rien n'est supprimé sans équivalent plus simple.
