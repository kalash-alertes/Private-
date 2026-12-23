# `web_interface` — interface des analystes

**Rôle** : les écrans de l'application, rendus **en Python** côté serveur (FastAPI + gabarits Jinja2), sans React ni
JavaScript métier. Toutes les pages partagent un thème sauge clair, une typographie lisible et des contrôles
adaptés au clavier et au mobile. Elle tourne dans le conteneur Docker `frontend`
(`http://localhost:8001/`). L'API JSON reste dans le conteneur `backend`, sur `http://localhost:8002/api`.

## Organisation

| Dossier / fichier | Contenu |
|---|---|
| `pages/` | **un fichier Python par page** : routes HTTP + préparation des données (appelle les `service.py` publics) |
| `templates/layouts/` | mise en page commune (menu latéral avec sous-menus, barre du haut) ; blocs `page_heading` / `page_footer` / `body_classes` pour les pages plein écran (Assistant IA) |
| `templates/partials/` | morceaux réutilisés : menu, barre du haut, onglets des Paramètres, macros (pastilles, pagination) |
| `templates/pages/` | **un gabarit HTML par page** |
| `static/css/` | styles par zone ; `foundation` définit les jetons et la police, `application_theme` harmonise toutes les pages en dernier, `dark_theme` le mode sombre |
| `application_layout.py` | menu (groupes, liens, compteurs) et contexte commun |
| `template_rendering.py` | configuration Jinja2 + filtres d'affichage |
| `page_number_navigation.py` | accès direct à une page de liste par son numéro (`?page=`) |
| `display_formatting.py` | libellés français, classes des pastilles, dates (Europe/Paris), durées |
| `icons.py` / `icon_shapes.py` | icônes SVG (lucide) ; `icon_shapes.py` est généré depuis la maquette |
| `activity_chart_svg.py` | graphique d'activité du tableau de bord en SVG |
| `alert_charts_svg.py` | graphiques Alertes (barres et cercle), générés côté serveur |
| `form_values.py`, `page_notices.py` | lecture des formulaires, messages de confirmation |
| `main.py` | point d'entrée FastAPI du conteneur `frontend` |
| `backend_gateway.py` | appels HTTP vers le backend pour la collecte, son état et les logs bruts en mémoire |
| `web_interface_registration.py` | branchement sur l'application, pages d'erreur HTML, redirection vers la connexion, en-têtes de sécurité |
| `authentication.py` | session obligatoire, rôle administrateur, refus des formulaires envoyés depuis un autre site |

## Pages

`/` tableau de bord · `/incidents` (onglets En cours / Traités) · `/incidents/nouveau` (création en deux étapes) · `/incidents/{id}` (playbook de l'incident + actions) · `/incidents/rapport` (rapport à enregistrer en PDF)
· `/alertes` · `/alertes/{source_log_id}` (champs originaux conservés, en lecture seule) · `/logs-bruts` (flux en direct)
· `/journaux` (imports) · `/parametres/reponse-incidents` · `/parametres/playbooks` ·
`/parametres/journal-audit` · `/parametres/utilisateurs` · `/parametres/acces-claude` (toute la section Paramètres : administrateurs) ·
`/connexion` (seule page publique).

## Principes

- Les parcours métier restent sans JavaScript : formulaires HTML (POST → redirection → GET), fenêtres via
  `:target`, menu mobile via une case à cocher. JavaScript sert au flux Logs bruts et au choix local clair/sombre ;
  sans lui, le flux reste consultable avec un rechargement manuel et le thème reste clair.
- Les règles métier restent dans les services Python du backend. Les pages partagent actuellement leur code
  transactionnel avec le backend pour les données PostgreSQL ; l'état qui vit en mémoire du backend (écoute syslog,
  statistiques et logs bruts) passe par `backend_gateway.py`.
- Ajouter une page : un fichier dans `pages/`, un gabarit dans `templates/pages/`, l'ajouter à `PAGE_ROUTERS`
  (`web_interface_registration.py`), et au menu si besoin (`application_layout.py`).
- Les cartes d'indicateurs du tableau de bord ouvrent la vue correspondante (incidents ouverts, alertes, incidents traités).
- La fiche d'incident présente le playbook et un aide-mémoire de réponse cochable, enregistré par incident.
- La page Alertes regroupe les niveaux en trois catégories d'affichage : « critique » rassemble critique et haute,
  « moyenne » conserve le niveau moyen, et « faible » rassemble faible et information. Les niveaux source restent
  inchangés et sont indiqués lorsqu'ils sont regroupés.
- En réel, les graphiques et compteurs de sévérité comptent les messages reçus depuis le démarrage de l'écoute,
  y compris les faibles et information avant filtrage. Compteurs volatils, sans écriture ni traitement supplémentaire.
  Le total en base et les rubriques restent historiques ; en démo les graphiques restent fondés sur la base.
- Chaque alerte ouvre sa copie originale conservée via `pages/alerts_page.py` et `templates/pages/alert_source_log.html`.
  Les données manquantes sont signalées, et le texte syslog exact n'est pas reconstruit.
- La liste Alertes utilise des rubriques HTML dépliables par type exact (`vpn`, `forward`...), accessibles sans
  JavaScript. Les effectifs portent sur tous les logs filtrés ; chaque rubrique a une pagination de 25 alertes.
  `groupe` et `offset` conservent ouverte la rubrique paginée. Aucun regroupement métier d'incidents.
  Les rubriques sont triées par effectif filtré décroissant, puis par type exact en cas d'égalité.
- `static/css/alerts.css` distingue les en-têtes (bandeau, accent latéral, titre 18 px / 800)
  des logs (14 px / 500, tableau en retrait), avec espacement entre groupes en clair/sombre.
- Logs bruts : `static/js/raw_syslog_feed.js` conserve la ligne visible après insertion et retrait des messages ;
  `static/css/raw_syslog_feed.css` désactive l'ancrage natif pour éviter une double compensation. Les filtres restent
  actifs en direct et Pause ignore les réponses encore en cours.
- Le thème est global (`static/css/application_theme.css`) ; les graphiques des pages restent rendus en SVG côté serveur.
- Le texte courant et les descriptions sont à 15 px, les tableaux à 14 px et les champs à 14 px ; les boutons font
  au moins 36 px de haut. Les couleurs de criticité et l'ancrage du flux restent inchangés. Les pages d'erreur
  chargent aussi le thème global, sans dépendre de la base.

**Voir l'interface remplie** (base de développement) : `python -m scripts.load_synthetic_demo_data` (données synthétiques).

**Tester** : `python -m pytest tests/web_interface`.
Les régressions navigateur utilisent Playwright avec Chromium et du HTTP simulé (aucun vrai appel FortiAnalyzer).
Si seul Chrome est installé : `$env:PLAYWRIGHT_BROWSER_CHANNEL = "chrome"` avant la commande.
Sans Playwright ou moteur disponible, ces seuls tests sont ignorés.
`test_application_theme_browser.py` vérifie toutes les pages avec des données synthétiques à 320, 390 et 1440 px :
absence de débordement global, lisibilité, boutons, contrastes, navigation mobile, menu vert foncé et élément actif vert.
Il teste aussi les rubriques Alertes au clavier et à la souris, sans JavaScript, en clair/sombre à 320 et 1440 px.
`test_web_pages.py` couvre les types hors première page, la pagination par type, les filtres et l'échappement HTML.

## Apparence

Charte « Intell_Fanalyzer » : menu vert forêt foncé, élément actif vert, contenu gris clair, cartes blanches. Jetons dans
`static/css/foundation.css`, application à toutes les pages par `static/css/application_theme.css`, variante sombre
dans `static/css/dark_theme.css` (bouton `templates/partials/application_theme_toggle.html`, choix mémorisé par
`static/js/application_theme.js`). Logo : `static/images/intelligentsia_emblem.png` ; favicon :
`static/images/intelligentsia_favicon.png`. Détails : [docs/technical/web_interface.md](../docs/technical/web_interface.md).

## Connexion et rôles

Toutes les pages sauf `/connexion` demandent une session (`authentication.py`, `require_signed_in_user` posé sur
chaque routeur de `PAGE_ROUTERS`). Toute la section Paramètres (`ADMINISTRATOR_PAGE_ROUTERS` : réponse aux incidents,
playbooks, journal d'audit, utilisateurs, accès à Claude) exige le rôle administrateur (`require_administrator`) : un analyste reçoit
403, même en tapant l'adresse, et ne voit pas ces entrées dans le menu.
Doc : [docs/technical/user_accounts.md](../docs/technical/user_accounts.md).

**Doc** : [docs/technical/web_interface.md](../docs/technical/web_interface.md).
