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

### Un fond photographique et un effet verre

Une photographie de forêt apparaît derrière les menus, cartes et champs translucides. Ils gardent les mêmes
contenus, liens et actions ; un léger flou et un voile clair permettent de lire les textes.
Le menu latéral est plus sombre, avec la photo visible derrière, des textes blancs et un fond vert pour la rubrique
ouverte, comme dans la référence visuelle. Tous ses liens et compteurs sont conservés.
Un contour translucide discret souligne le menu. La sidebar passe elle aussi en clair ou en sombre, tout en gardant
la photo en arrière-plan. Le bouton **Mode sombre / Mode clair**, en haut de l'écran, change
l'apparence de toute l'application tout en conservant la photo. Votre choix est mémorisé sur ce navigateur et
reste actif quand vous changez de page. Sans JavaScript, l'interface reste en clair et ce bouton n'apparaît pas.

Pour personnaliser le fond, remplacez [application_background.jpg](../../web_interface/static/images/application_background.jpg)
par votre propre photo **JPEG**, en gardant le même nom, puis faites **Ctrl+F5**. Pas besoin de modifier le code.
Si votre navigateur ne sait pas afficher le flou, les cartes restent opaques et lisibles.

## Les écrans

| Écran | Ce qu'on y fait |
|---|---|
| **Tableau de bord** | Voir d'un coup d'œil : incidents ouverts (et en retard), alertes à traiter, temps moyen de traitement, activité des 7 derniers jours, répartition par sévérité. Les cartes ouvrent directement la bonne liste : alertes, incidents en cours ou incidents traités. |
| **Incidents** | Deux onglets : **En cours** et **Traités**. Pour chaque incident : référence, sévérité, titre, catégorie, statut, alertes, avancement du plan, délai (respecté ou dépassé), responsable, dernière mise à jour. Recherche et filtres. |
| **Fiche d'un incident** | Un clic sur un incident ouvre **son playbook** et une checklist de réponse de sept points, cochable et mémorisée pour cet incident. À côté : les informations, les actions (statut, sévérité, responsable, faux positif…) et l'historique. La checklist est un aide-mémoire à adapter aux procédures internes. |
| **Alertes** | Un graphique en barres et un diagramme circulaire montrent les alertes critiques, moyennes et faibles. Par défaut, seuls les logs de dangerosité moyenne, haute et critique sont collectés : la case Faible indique alors « Non collectées ». La liste présente le niveau de chaque alerte ; « Voir le log original » ouvre les champs conservés à la collecte, et un bouton crée l'incident correspondant. Les niveaux « haute » sont regroupés avec les critiques, et les niveaux « information » avec les faibles, sans changer leur niveau source. |
| **Journaux** | L'historique des imports depuis FortiAnalyzer : réussis, échoués, combien d'alertes. |
| **Logs bruts** | Tout ce que FortiAnalyzer envoie, en direct et avant le tri par dangerosité ; un clic déplie un log sur tous ses champs. Explique l'écart avec FortiAnalyzer ([détails](raw_logs_and_reference_playbooks.md)). |
| **Paramètres** | Clients (prévu), **Réponse aux incidents** (délais, escalade, playbooks), Utilisateurs (prévu), **Journal d'audit**. |

## Le tableau de bord

Le tableau de bord utilise le même thème sauge clair que les autres écrans. Chaque carte est cliquable et ouvre
la bonne liste : incidents ouverts, alertes à traiter ou incidents traités. Le graphique couvre les sept derniers
jours, et la liste du bas ouvre directement chaque incident. En haut à droite, un petit indicateur rappelle d'où
viennent les alertes (démonstration, FortiAnalyzer en direct, ou réception inactive) et mène à la page Journaux.

## Dérouler les alertes par type

Dans **Alertes**, chaque type apparaît une seule fois, avec son nombre d'alertes : par exemple **vpn** ou
**forward**. Les rubriques avec le plus d'alertes sont en premier ; le classement s'adapte au filtre de sévérité.
Cliquez sur la rubrique pour afficher ses alertes, puis cliquez à nouveau pour la replier.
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

- La **connexion des utilisateurs** : pour l'instant, tout le monde arrive directement sur l'application, et le
  responsable d'un incident est un nom saisi librement. Ne pas ouvrir l'application en dehors d'un poste de
  développement.
- Les sections Paramètres > Clients et Utilisateurs (jugées non prioritaires).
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
