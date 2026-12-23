# L'interface des analystes — vue d'ensemble

## À quoi elle sert

C'est l'écran de travail de l'équipe SOC : voir les alertes, ouvrir et suivre les incidents, suivre les procédures
(playbooks) et régler l'application. Elle s'ouvre dans un navigateur à l'adresse du conteneur frontend
(`http://localhost:8001` en développement).

Son apparence utilise un thème sauge clair et reposant, avec des couleurs de sévérité distinctes pour rester facile à lire.
Le frontend est démarré automatiquement avec Docker, séparément du backend qui collecte les alertes et expose l'API
sur `http://localhost:8002`. Aucun outil externe comme OpenSearch Dashboards n'est nécessaire pour traiter les incidents.

## Une présentation plus lisible

Toutes les pages partagent la même présentation : textes plus grands (encore agrandis légèrement pour faciliter
la lecture), titres mieux distincts, cartes aérées,
ombres discrètes et boutons plus confortables. Les logs gardent une police adaptée aux données techniques et leurs
couleurs de gravité restent reconnaissables.

Sur téléphone, les boutons se réorganisent, la recherche reste accessible et les grands tableaux défilent dans leur
cadre. Au clavier, le champ ou bouton sélectionné est entouré d'un contour visible. Si vous avez choisi de réduire
les animations dans votre appareil, les effets animés sont désactivés.

Cette refonte ne change ni la collecte, ni le filtrage, ni les chiffres des graphiques. Après une mise à jour,
un rechargement forcé du navigateur (**Ctrl+F5**) permet de charger le nouveau style.

### L'apparence « Intell_Fanalyzer »

L'application s'appelle désormais **Intell_Fanalyzer** et porte le logo d'Intelligentsia en haut du menu. Son allure
s'inspire de deux maquettes de tableau de bord choisies par l'équipe, sans changer les menus ni les pages :

- un **menu à gauche vert forêt foncé**, avec la rubrique ouverte surlignée en **vert** (l'équipe a gardé ses couleurs vertes) ;
- un fond gris clair et des **cartes blanches** aux coins arrondis, avec une ombre légère ;
- **votre nom et votre rôle** en bas du menu, avec le bouton de déconnexion juste à côté ;
- la **photo de forêt d'origine** en fond, derrière le menu et le contenu (les cartes restent opaques, donc nettes).

Les **champs où l'on peut écrire sont blancs**, posés sur un fond vert pâle pour qu'on les voie tout de suite ; un champ qu'on ne peut pas modifier est
gris, avec un cadre en pointillés. Chaque champ de mot de passe (connexion, comptes) a un **œil** à droite pour
afficher ce qu'on a tapé. Le menu n'a plus que deux parties : **Espace de travail** (qui inclut l'assistant IA et les
playbooks) et **Administration**.

Le bouton **Mode sombre / Mode clair**, en haut de l'écran, passe le contenu en vert très foncé (le menu reste identique).
Votre choix est mémorisé sur ce navigateur. Sans JavaScript, l'interface reste en clair et ce bouton n'apparaît pas.

La croix et le bouton ☰ du menu n'apparaissent que sur petit écran (téléphone, fenêtre étroite), là où le menu se
replie. Dans l'assistant IA, vos questions s'affichent dans une bulle verte et les réponses de Claude dans une carte
gris-vert clair : on voit d'un coup d'œil qui parle.

## Les écrans

| Écran | Ce qu'on y fait |
|---|---|
| **Tableau de bord** | Tout le résumé de l'application, rangé en rubriques : **Incidents** (ouverts, en retard, traités, temps moyen, répartition par sévérité, incidents récents) puis **Alertes et logs** (alertes à traiter, compteurs par niveau, activité des 7 derniers jours, répartition circulaire). Un petit guide repliable rappelle les 4 étapes du travail. Chaque carte ouvre la bonne liste. |
| **Incidents** | Deux onglets : **En cours** et **Traités**. Pour chaque incident : référence, sévérité, titre, catégorie, statut, alertes, avancement du plan, délai (respecté ou dépassé), responsable, dernière mise à jour. Recherche et filtres. |
| **Nouvel incident** | Deux étapes : choisir l'alerte (rangées par type, filtre de sévérité), puis vérifier le formulaire prérempli et créer. Le plan de réponse de chaque catégorie est affiché avant de créer. |
| **Fiche d'un incident** | Un clic sur un incident ouvre **son playbook** et une checklist de réponse de sept points, cochable et mémorisée pour cet incident. À côté : les informations, les actions (statut, sévérité, responsable, faux positif…) et l'historique. La checklist est un aide-mémoire à adapter aux procédures internes. |
| **Rapport d'incidents** | Depuis la fiche d'un incident traité, ou en cochant plusieurs incidents dans l'onglet **Traités**. Le document s'enregistre en PDF ou s'imprime. |
| **Alertes** | Uniquement la liste des alertes, rangée par type (le résumé chiffré est dans le tableau de bord). La liste présente le niveau de chaque alerte ; « Voir le log original » ouvre les champs conservés à la collecte, et un bouton ouvre la création de l'incident, déjà remplie. Les niveaux « haute » sont regroupés avec les critiques, et les niveaux « information » avec les faibles, sans changer leur niveau source. |
| **Journaux** | L'état de la réception des logs FortiAnalyzer et l'historique des collectes : réussies, échouées, combien d'alertes. La collecte est automatique (toutes les 30 s) : pas de bouton pour la lancer. |
| **Logs bruts** | Tout ce que FortiAnalyzer envoie, en direct et avant le tri par dangerosité ; un clic déplie un log sur tous ses champs. Pendant qu'on lit (ligne dépliée ou liste défilée), rien ne bouge : les nouveaux logs attendent derrière le bouton « N nouveaux logs · afficher » ([détails](raw_logs_and_reference_playbooks.md)). |
| **Paramètres** (administrateurs seulement) | **Réponse aux incidents** (délais, escalade, playbooks), **Utilisateurs** (comptes), **Accès à Claude** (tester Claude, recopier sa clé), **Journal d'audit**. |

## Le tableau de bord

Le tableau de bord regroupe tous les chiffres de l'application, en deux rubriques (Incidents, puis Alertes et
logs), chacune avec un lien vers sa page. Chaque carte est cliquable et ouvre la bonne liste. Un petit guide
repliable (« Comment utiliser l'espace de travail ») explique le parcours : repérer une alerte, ouvrir un incident,
suivre le playbook, enquêter avec l'assistant IA.

Les écrans ne montrent que ce qui sert aux utilisateurs : aucun nom de variable, de fichier de configuration ou de
commande. En cas de panne (réception arrêtée, assistant indisponible), le message dit simplement de prévenir un
administrateur ; le détail technique est dans les journaux des services. En haut à droite, un petit indicateur rappelle d'où
viennent les alertes (démonstration, FortiAnalyzer en direct, ou réception inactive) et mène à la page Journaux.

## Dérouler les alertes par type

Dans **Alertes**, chaque type apparaît une seule fois, avec son nombre d'alertes : par exemple **vpn** ou
**forward**. Les rubriques avec le plus d'alertes sont en premier ; le classement s'adapte au filtre de sévérité.
Cliquez sur la rubrique pour afficher ses alertes, puis cliquez à nouveau pour la replier.
Une rubrique dépliée a sa propre barre de défilement ; arrivé tout en haut ou tout en bas de la liste, la molette
continue sur la page. Chaque alerte affiche un seul identifiant, celui à donner à l'assistant IA.
Au clavier, sélectionnez la rubrique avec Tab et ouvrez-la avec Entrée ou Espace.

Chaque alerte dit de quoi elle parle, avec les mots du FortiGate : par exemple « IPsec phase 1 error », la raison
(« peer SA proposal not match local policy »), l'utilisateur et les adresses concernées. L'application n'interprète
pas : plusieurs échecs de connexion VPN à la suite s'affichent comme des échecs, pas comme un « brute force ».

Chaque rubrique affiche 25 alertes à la fois, les plus récentes en premier. Les flèches passent à la page voisine ;
pour aller directement à une page, tapez son numéro puis Entrée (ou **Aller**). Ce champ existe aussi dans
Incidents, Journaux et Journal d'audit.
Changer de page dans une rubrique ne recharge que cette rubrique : le reste de la page ne bouge pas. Une rubrique
dépliée s'ouvre en glissant et forme un grand panneau : la molette fait défiler ses alertes quand la souris est
dessus, et la page quand elle est à côté. L'en-tête du tableau et la pagination restent visibles.
« Voir le log original » ouvre le log dans un panneau à droite, sans quitter la liste. Le bouton **Voir dans la page
du log** l'ouvre en pleine page, et **Voir l'incident** apparaît s'il existe. Échap ou la croix referment le panneau.
Le filtre de sévérité s'applique à toutes les rubriques et à leurs nombres.
Ce rangement ne regroupe pas les alertes en incidents et ne modifie ni les logs stockés ni les graphiques.

## Démonstration ou vraies alertes ?

Le haut de chaque page le dit, avec une couleur :

| Ce qu'on voit | Signification |
|---|---|
| Bandeau rayé **orange** « MODE DÉMONSTRATION », badge « MODE DÉMO » | Les alertes sont inventées (`APP_IS_IN_DEMO=true`). |
| Badge **vert** « EN DIRECT », point qui pulse | Vraies alertes : l'application écoute FortiAnalyzer. |
| Badge **rouge** « SYSLOG INACTIF » | Mode réel, mais l'écoute n'a pas démarré : aucune alerte ne peut arriver (motif dans Journaux). |

Un liseré de la même couleur borde le haut de la fenêtre, et le bas du menu rappelle la source. Un clic mène à Journaux.

## Ce que l'utilisateur en retire

- Il sait toujours quoi faire ensuite : le playbook de l'incident est la première chose affichée.
- Il voit tout de suite les incidents en retard.
- Chaque action est enregistrée dans le journal d'audit : on peut retrouver ce qui s'est passé.

## Ce qui manque encore

- À la création, le responsable se choisit parmi les comptes ; sur la fiche, c'est encore un nom saisi librement.
- Les vraies alertes : elles arriveront quand le collecteur FortiAnalyzer sera branché. En attendant, des données de
  démonstration (inventées) peuvent être chargées pour voir les écrans remplis.
Les rubriques se distinguent par un bandeau coloré, un titre plus grand et une flèche encadrée.
Les logs sont plus sobres et légèrement en retrait ; un espace sépare chaque groupe du suivant.
Ces repères restent visibles en mode clair comme en mode sombre.
En mode réel, les graphiques et les trois compteurs de sévérité incluent aussi les messages faibles reçus,
uniquement pour information. Ils couvrent la période depuis le démarrage de l'écoute et repartent à zéro
au redémarrage. Les faibles ne sont pas ajoutés aux alertes à traiter et le seuil d'enregistrement reste inchangé.
Le total en base et les rubriques portent toujours sur les alertes enregistrées. Un lien ouvre les logs faibles
dans Logs bruts. En mode démonstration, les graphiques restent basés sur les données conservées.
