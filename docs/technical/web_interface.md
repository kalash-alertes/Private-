# Interface web (`web_interface/`)

## Décision

L'interface des analystes n'est **pas** OpenSearch Dashboards ni un frontend React : elle est rendue **en
Python** (FastAPI + Jinja2), sans JavaScript métier, dans un conteneur Docker `frontend` séparé du backend. Le visuel initial reprend la maquette React de l'équipe
(`dashboard/` sur la branche `main`, thème sombre « FAnalyzer IR ») : couleurs, typographie (DM Sans / Manrope),
menu latéral, cartes, pastilles et tableaux. Le CSS de la maquette a été découpé dans `static/css/`, les icônes
lucide extraites de son build (`icon_shapes.py`, généré), le graphique recharts remplacé par un SVG produit en Python
(`activity_chart_svg.py`).

Conséquences :
- le frontend sert pages et CSS sur `http://localhost:8001` ; le backend sert l'API sur `http://localhost:8002/api` ;
- le frontend ne démarre ni réception syslog ni collecte périodique : ces données de processus restent dans le backend ;
- `web_interface/backend_gateway.py` appelle l'API backend pour `/collecte/configuration`, `/collecte`, `/logs-bruts`
  et `/logs-bruts/statistiques` (compteurs de réception de la page Alertes : lus dans le processus frontend, ils
  restaient à 0 puisque seul le backend écoute le syslog) ;
- les autres pages exécutent les services publics Python avec leur propre connexion PostgreSQL ;
- l'API JSON reste sous **`/api`** sur le backend ; la racine `/` appartient au frontend ;
- les pages accèdent aux données PostgreSQL par les `service.py` publics, sans HTTP interne ; seules les données
  propres au processus backend passent par `backend_gateway.py` (en-tête `X-Service-Interne`, voir
  [user_accounts.md](user_accounts.md)). Le thème global « Intell_Fanalyzer » (menu vert foncé, accent vert) et les
  graphiques de synthèse sont des SVG produits en Python, sans JavaScript ;
- toutes les pages sauf `/connexion` exigent une session ; toute la section Paramètres (`/parametres/...`) exige le
  rôle administrateur.

## Routes des pages

| Page | GET | POST (formulaires) |
|---|---|---|
| Tableau de bord | `/` | — ; les cartes ouvrent Alertes, Incidents ouverts ou Incidents traités |
| Incidents | `/incidents?vue=en_cours\|traites&recherche=&criticite=&statut=&offset=` | — |
| Nouvel incident | `/incidents/nouveau?type_alerte=&criticite=&offset=&page=` (étape 1) puis `/incidents/nouveau?alerte={id}` (étape 2) | `/incidents` (`log_id`, `titre`, `categorie`, `criticite_actuelle`, `assigne_a`) |
| Fiche incident | `/incidents/{id}` | `/incidents/{id}/statut`, `/criticite`, `/assignation`, `/titre-categorie`, `/faux-positif`, `/playbook`, `/playbook/etapes/{etape_id}`, `/checklist/{item_id}`, `/conclusion` |
| Rapport d'incidents | `/incidents/rapport?incident={id}&incident={id}` (incidents traités seulement) | — ; cases à cocher dans l'onglet « Traités », ou bouton « Rapport » de la fiche |
| Alertes | `/alertes?criticite=&groupe=&offset=&page=` | — (bouton « Créer l'incident » → `/incidents/nouveau?alerte={id}`) ; rubriques dépliables par type, indicateurs par sévérité et graphiques |
| Log original d'une alerte | `/alertes/{source_log_id}` | — ; copie des champs conservés et lien vers l'incident éventuel |
| Journaux | `/journaux?statut=&offset=` (historique des imports, pertes système UDP) | — |
| Logs bruts | `/logs-bruts?criticite=&enregistrement=&recherche=` ; fragment `/logs-bruts/nouveaux?apres=N` | — (voir [raw_syslog_feed.md](raw_syslog_feed.md)) |
| Paramètres | `/parametres` → `/parametres/reponse-incidents` | `/parametres/reponse-incidents/delais/{criticite}`, `/parametres/reponse-incidents/escalade` |
| Playbooks | `/parametres/playbooks`, `/nouveau`, `/{id}/modifier` | `/nouveau`, `/{id}/modifier`, `/{id}/supprimer`, `/synchroniser` (relit les fichiers JSON) |
| Journal d'audit | `/parametres/journal-audit?type_evenement=&offset=` | — |
| Accès à Claude | `/parametres/acces-claude` ; JSON `/demandes/{id}` | `/test`, `/synchronisation` (JSON, JavaScript nécessaire) — voir [ai_assistant.md](ai_assistant.md) §7 |
| Assistant IA | `/ia?conversation=` (plein écran) ; `/ia/historique` ; flux SSE `/ia/reponses/{id}/flux?apres=N`, repli JSON `/progression` | `/ia/questions` (JSON) — voir [ai_assistant.md](ai_assistant.md) ; pages à CSP stricte ; conversations rattachées au compte connecté |
| Connexion | `/connexion?suivant=` (seule page publique) | `/connexion`, `/deconnexion` — voir [user_accounts.md](user_accounts.md) |
| Utilisateurs (administrateur) | `/parametres/utilisateurs` | `/parametres/utilisateurs`, `/{id}/mot-de-passe`, `/{id}/suppression` |

Colonnes de la liste des incidents (demande de l'équipe) : référence, sévérité, titre/catégorie, statut + ouvert/traité,
alertes, plan (étapes réalisées / total), délai (dépassé, respecté, date limite), responsable, mis à jour. Un clic sur
une ligne ouvre la fiche, dont le premier panneau est le **playbook** de l'incident (étapes à cocher).

## Fonctionnement sans JavaScript

`static/js/raw_syslog_feed.js` (page Logs bruts) ajoute les nouveaux logs toutes les 3 s à partir
d'un fragment HTML rendu par Jinja2 ; sans lui, la page fonctionne avec un rechargement manuel.
`static/js/application_theme.js` gère uniquement l'apparence clair/sombre ; sans lui, le thème clair reste utilisable
et son bouton est masqué.

- **POST → redirection 303 → GET** : succès ⇒ redirection avec `?notice=<clé>` ; seules les clés de
  `page_notices.py` sont affichées (aucun texte de l'URL n'est recopié dans la page).
- **Refus** (règle métier ou validation) : la page est réaffichée avec le motif, code 422, sans rien modifier
  (`form_values.describe_action_error` ; les valeurs saisies ne sont pas recopiées dans le message).
- **Fenêtres** (confirmation de suppression d'un playbook) : sélecteur CSS `:target` (`#supprimer-playbook`).
- **Menu mobile** : case à cocher `#sidebar-toggle` + `label`.
- **Menu déroulant et boutons de sous-menu** : `NavigationItem.sub_items` (tuple de `NavigationSubItem`,
  `application_layout.py`) transforme l'entrée en menu déroulant natif (`<details class="nav-dropdown">`, sans
  JavaScript, ouvert d'office sur ses pages ; l'entrée parente ouvre/ferme, elle ne navigue plus) ; ses boutons sont
  rendus dessous (`partials/sidebar.html`, `.nav-sub-buttons`), sur toutes les pages. Le bouton
  actif vient de la variable de contexte `active_navigation_sub_key` (absente = aucun). Assistant IA : « Nouvelle
  conversation » (`/ia`) et « Historique ». Un `NavigationSubItem` avec `popup_list_url` ouvre une **mini-fenêtre**
  (`static/js/sidebar_popup_list.js`, chargé par le gabarit commun) à droite du menu : la liste
  `[{url, titre, detail}]` est relue à chaque ouverture (Historique : `GET /ia/historique/liste`) et affichée avec
  textContent. Fermeture : second clic, clic dehors, Échap. Sans JavaScript, le bouton mène à `url` (`/ia/historique`).
  Les boutons n'imposent pas de couleur de texte (le thème force `.sidebar * { color: inherit }`).
- **Taille de l'interface** : `--interface-zoom` (`foundation.css`, 1.2 = +20 %) agrandit tout (textes, icônes,
  espacements) par `html { zoom: … }` : le CSS est en px fixes, un facteur unique garde les proportions. Pièges traités :
  les tailles en `vh`/`vw` sont divisées par le facteur (sans quoi `100vh` déborde de 20 %) ; les scripts qui placent un
  élément en px (mini-fenêtre du menu) divisent leurs mesures par le facteur ; la barre du haut reste sur une ligne
  (fil d'Ariane sans retour à la ligne, recherche à largeur variable). Les `@media` restent en px d'écran : ils se
  déclenchent un peu plus tard qu'avant. Pour revenir à la taille d'origine : `--interface-zoom: 1`.
- **Pages plein écran** : le gabarit commun expose les blocs `body_classes`, `page_heading` et `page_footer`. Une page
  qui ajoute `is-full-height-page` et vide les deux autres occupe toute la hauteur sous la barre du haut
  (`application_shell.css`), sans défilement de la page ; ses zones internes défilent seules. Utilisé par `/ia`
  (discussion façon ChatGPT : fil centré de 800 px, bulle à droite pour la question, réponse sans bulle, zone de
  saisie arrondie avec bouton rond, titre de conversation et état du worker dans une barre fine). Deux couleurs
  distinctes : question de l'analyste en bulle verte (`--accent`, texte blanc) à droite, réponse de Claude dans une
  carte gris-vert clair (`#eef5f0`, `#1a2a21` en sombre) avec l'avatar vert.
- **Formulaire de playbook** : « Ajouter une étape » / « Supprimer » sont des boutons d'envoi `action=...` ; le
  serveur réaffiche le formulaire modifié sans enregistrer. Un bouton « Enregistrer » caché est placé en premier pour
  que la touche Entrée enregistre. Chaque étape garde son `id` caché (préserve son suivi dans les incidents).
- **Lignes cliquables** : le lien du titre s'étend sur toute la ligne (`::after`).
- **Cartes du tableau de bord** : incidents ouverts → `/incidents?vue=en_cours`, alertes à traiter → `/alertes`,
  incidents traités et temps moyen → `/incidents?vue=traites`.
- **Checklist de réponse** : chaque incident reçoit sept tâches suggérées, indépendantes du playbook et stockées dans
  `incident_response_checklist`. Une case est enregistrée par formulaire POST ; les changements effectifs sont datés,
  audités et bloqués après clôture. C'est un aide-mémoire générique, à adapter aux règles internes, et non une procédure
  officielle.

## Erreurs

`web_interface_registration.py` remplace les gestionnaires d'erreurs : chemins sous `/api` (et `/static`) ⇒ JSON
habituel ; pages ⇒ `templates/pages/error.html` (403, 404, 409, 422). La page d'erreur n'interroge pas la base.
Accès refusé : non connecté ⇒ 303 vers `/connexion` (navigation) ou 401 JSON (fetch, SSE, POST) ; analyste sur une
page administrateur ⇒ 403.

## Sécurité

- Échappement HTML automatique de Jinja2 : titres, logs, descriptions sont toujours affichés comme du texte.
- Pas de JavaScript métier ni de nouvelle dépendance externe ; Google Fonts reste utilisé comme dans la maquette.
  Le script du thème gère l'apparence locale, sans requête réseau ni écriture métier.
- **Authentification par session** (cookie `soc_session` HttpOnly, SameSite=Lax) : `require_signed_in_user` est posé
  au niveau de chaque routeur de pages, `require_administrator` sur tous les routeurs de la section Paramètres
  (`ADMINISTRATOR_PAGE_ROUTERS`). Le contrôle est fait côté
  serveur ; masquer l'onglet n'est qu'un confort. Détails : [user_accounts.md](user_accounts.md).
- **CSRF** : tout POST/PUT/PATCH/DELETE dont l'`Origin` (ou le `Referer`) ne correspond pas à l'hôte est refusé (403).
- En-têtes `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin` sur toutes les
  réponses. Servir l'application en HTTPS et passer `SESSION_COOKIE_IS_SECURE=true` avant toute exposition réseau.

## Affichage

- La liste Alertes présente une rubrique native HTML `details` / `summary` par valeur exacte de `logs.type`
  (par exemple `vpn`, `forward`), triée par effectif décroissant et repliée initialement. À effectifs égaux, le type
  exact départage alphabétiquement les rubriques. Le tri utilise tous les logs correspondant au filtre courant,
  pas seulement les 25 lignes affichées. Elle fonctionne au clavier et sans
  JavaScript. Ce regroupement est visuel : aucune création, fusion ou modification d'incident.
- `source_logs.count_source_logs_by_type` calcule les effectifs en SQL sur tous les logs conservés, après filtre
  de criticité. Les types ne sont pas déduits d'une seule page de 25 logs : même un type ancien reste accessible.
  Chaque rubrique charge au plus 25 métadonnées, triées par date d'événement puis UUID décroissants, avec les mêmes
  liens vers le log original et les incidents qu'avant. Chaque ligne a pour titre l'événement du log, suivi de ses
  précisions (`source_logs.describe_source_log_events`, règles dans [source_logs.md](./source_logs.md)).
- Accès direct à une page : sur Alertes, Incidents, Journaux et Journal d'audit, `pagination_footer` affiche un champ
  numérique (formulaire GET sans JavaScript, filtres repris en champs cachés). `page` (1 à 1 000 000) est converti en
  décalage par `page_number_navigation.py` et prime sur `offset` ; une valeur invalide donne 422. Le navigateur
  refuse un numéro au-delà de la dernière page ; saisi dans l'URL, il donne une liste vide.
- `groupe` désigne le type exact (1 à 255 caractères) auquel appliquer `offset` ; les autres rubriques restent
  sur leur première page. Les liens conservent le type et la criticité, et la rubrique paginée est automatiquement
  ouverte après navigation. Un filtre soumis remet les pages à zéro. Les caractères des types sont échappés dans
  le HTML et encodés dans les URL. Un offset sans groupe ne déplace aucune rubrique.
  Les compteurs et graphiques globaux, la collecte et son seuil restent inchangés ; aucune migration nécessaire.
- Dates stockées en UTC, affichées en `Europe/Paris` (`display_formatting.DISPLAY_TIMEZONE`, repli UTC si la base
  des fuseaux manque ; `tzdata` est dans `requirements.txt` pour l'image Docker).
- Libellés : `haute` s'affiche « Haute » (la maquette disait « Élevée ») pour rester aligné sur la base.
- Sur la page Alertes, les sévérités sont regroupées sans modifier leur valeur source : **Critique** inclut `critique`
  et `haute`, **Moyenne** inclut `moyenne`, et **Faible** inclut `faible` et `information`. Les badges précisent le
  niveau source lorsqu'il est regroupé. Le total des groupes est calculé à partir des comptes filtrés par niveau.
- `alert_charts_svg.py` dessine le graphique en barres et l'anneau circulaire à partir de ces trois comptes. Les SVG
  portent un nom accessible ; la légende HTML expose les comptes même sans interprétation visuelle du graphique.
- Chaque alerte propose « Voir le log original ». `alerts_page.py` appelle le service public
  `source_logs.fetch_source_log_detail` avec son UUID ; `alert_source_log.html` affiche ses métadonnées et
  `donnees_brutes` en JSON indenté via `tojson` (caractères HTML échappés, structures imbriquées conservées).
  Il s'agit des champs reçus et stockés, pas d'une reconstruction du texte syslog exact, qui n'est pas conservé en
  base. `None` est signalé explicitement ; un dictionnaire vide reste affiché comme `{}`. Un UUID inconnu donne 404,
  un UUID invalide 422, via les pages d'erreur existantes. Aucun changement de schéma ni écriture en base.
- Page Alertes sans rechargement (`static/js/alerts_page.js`, amélioration progressive : sans JavaScript, les liens
  et formulaires gardent leur navigation classique) :
  - fragment `GET /alertes/groupe?groupe=&criticite=&offset=&page=` (`partials/alert_type_group_body.html`) : le
    tableau et la pagination d'une seule rubrique. Les flèches et le champ « Aller » d'une rubrique remplacent
    seulement son contenu, puis `history.replaceState` met l'adresse à jour (`/alertes?groupe=...`) pour qu'un
    rechargement retombe sur la même page. Route déclarée avant `/alertes/{source_log_id}` ;
  - fragment `GET /alertes/{id}/apercu` (`partials/alert_source_log_preview.html`) : « Voir le log original » ouvre un
    panneau latéral droit (Échap, croix ou clic sur le fond le ferment) ; il contient le bouton « Voir dans la page du
    log » (`/alertes/{id}`) et, si besoin, « Voir l'incident ». HTML rendu par Jinja2, valeurs des logs échappées ;
  - rubrique dépliée : ouverture et fermeture animées (Web Animations, désactivées si `prefers-reduced-motion`),
    zone `.alert-group-scroll` haute de `min(72vh, 820px)` à défilement propre (`overscroll-behavior: contain` : la
    molette dans la rubrique fait défiler ses alertes, hors de la rubrique elle fait défiler la page), en-tête de
    tableau collant, pied de pagination toujours visible sous la zone.
- Fichiers statiques servis avec `Cache-Control: no-cache` (`RevalidatedStaticFiles`) : le navigateur revalide par ETag
  (304) et ne garde plus une ancienne feuille de style après une mise à jour.
- `static/css/application_theme.css` (ex-`pink_theme.css`), chargée en dernier dans le layout commun (avant
  `dark_theme.css`), applique la charte et les couleurs de texte à contraste élevé sur toutes les pages. Les
  indicateurs de criticité conservent leurs couleurs sémantiques.

### Charte « Intell_Fanalyzer » (2026-12-21)

Mise en page inspirée de deux maquettes de tableau de bord fournies par l'équipe (`interface_design.jpg`,
`interface_design2.jpg`) : seul le **visuel** est repris, pas leur contenu ; menus, pages et options restent ceux de
l'application. **Couleurs : l'équipe a gardé sa palette verte** (un premier essai orange/bleu nuit a été abandonné).

- Jetons (`foundation.css`) : fond gris-vert clair `--bg: #eef3ef`, cartes blanches (`--panel`), bordures `#e0e9e3`,
  texte `#1f2a23`, accent vert `--accent: #2f7a4d` (porte du texte blanc, contraste ≥ 4,5:1) et `--accent-bright:
  #3f9a63` (élément actif du menu, texte gras), `--accent-soft: #e6f3ea` (fonds légers), ombre douce
  `--shadow-panel`, angle `--radius-panel: 16px`. La criticité « haute » et l'icône orange gardent leur orange
  (couleurs de sens, pas de charte).
- Menu latéral `--sidebar: #11221a` (vert forêt foncé) **dans les deux modes**, textes clairs, élément actif en dégradé
  vert avec texte blanc, compteurs en pastilles sombres. Logo Intelligentsia (`static/images/intelligentsia_emblem.png`,
  recadré depuis le logo officiel du site intelligentsia.biz) sur une tuile blanche ; favicon
  `intelligentsia_favicon.png`. Nom affiché : `APPLICATION_NAME = "Intell_Fanalyzer"` (`application_layout.py`).
- Bas du menu : utilisateur connecté (`.sidebar-user` : initiales, nom affiché, rôle) et bouton de déconnexion
  (formulaire POST `/deconnexion`). L'ancien avatar de la barre du haut et le pied de page « FAnalyzer IR • Centre de
  réponse aux incidents » ont été retirés (le bloc `page_footer` du gabarit reste disponible mais vide).
- Croix de fermeture du menu et bouton ☰ : réservés à l'affichage mobile (≤ 900 px). `components.css` donnait
  `display: grid` à tout `.icon-button` et les affichait aussi sur grand écran ; `application_shell.css` les masque
  désormais par des sélecteurs à deux classes (`.topbar .mobile-menu`, `.sidebar .sidebar-close`).
- Boutons primaires verts (`--accent`), secondaires blancs bordés ; onglets en boutons, celui de la page ouverte rempli de vert ; pastilles
  de sévérité et de statut sur fonds teintés clairs (texte foncé de la même teinte).
- Photographie de fond d'origine (`static/images/application_background.jpg`, forêt) remise à la demande de l'équipe :
  derrière le contenu (voile clair `#eef3ef73`, voile `#0c1510cc` en sombre), derrière le menu (voile vert foncé
  `#11221ad9`) et sur la page de connexion. **Pas d'effet verre** : cartes, en-tête de page (`.page-heading`, désormais
  une carte) et barre du haut restent opaques, le texte ne repose jamais sur la photo. Remplacer l'image : écraser le
  fichier (même nom) puis Ctrl+F5.
- **Champs de saisie** (fin de `application_theme.css`) : tout champ modifiable est **blanc** avec une bordure nette
  (`#9fb3a6`, plus foncée au survol, verte au focus) et une légère ombre intérieure ; un champ non modifiable
  (`readonly`, `disabled`) est gris avec une bordure pointillée et le curseur « interdit ». Les conteneurs de
  recherche et de filtres suivent la même règle (leur champ intérieur reste transparent, sélecteurs à spécificité
  renforcée pour l'emporter sur la règle générale). En mode sombre : surface `#24382c` nettement plus claire que les
  cartes. La page de connexion applique la même règle dans `sign_in.css`.
- **Bouton « œil »** des mots de passe (`static/js/password_visibility.js`, chargé par le gabarit commun et la page de
  connexion) : enveloppe chaque `input[type=password]` dans `.password-field` et ajoute un bouton `type="button"`
  (`aria-pressed`, libellé « Afficher / Masquer le mot de passe »). Le champ repasse masqué à l'envoi du formulaire.
  Sans JavaScript, champ mot de passe ordinaire.
- **Menu** : deux groupes seulement, « Espace de travail » (qui contient maintenant Assistant IA et Playbooks, l'ancien
  groupe « Investigation » ayant été fusionné) et « Administration ».
- `body * { color: var(--text) !important; }` reste en tête de `application_theme.css` : les anciennes feuilles
  (thème sombre d'origine) imposaient des couleurs claires ; les exceptions (menu, pastilles, boutons) sont rétablies
  ensuite, elles aussi en `!important`.

### Typographie et tailles

- `foundation.css` conserve DM Sans pour le texte, avec repli Segoe UI/sans-serif si la police distante est
  indisponible ; Manrope reste la police des titres. Aucun nouveau téléchargement ni dépendance.
- Texte courant/descriptions : 15 px ; tableaux/champs : 14 px ; détails des logs : 13 px et police monospace ;
  titres de panneaux : 16 px, titres de page : 22 px ; plancher de 13 px pour les textes restés aux tailles de
  l'ancien thème. Le tout est agrandi de 20 % par `--interface-zoom`.
- Boutons : hauteur minimale 40 px (36 px pour les petits). Champs de recherche et de filtrage : focus vert visible
  sur leur conteneur. `prefers-reduced-motion` supprime les animations de pulsation et d'apparition.
- Mobile : barre supérieure sur deux lignes si nécessaire, recherche toujours disponible, tableaux larges défilant
  dans leur conteneur. `pages/error.html` charge aussi le thème, sans requête en base.

### Mode sombre

- `partials/application_theme_toggle.html` (barre du haut et page d'erreur) : bouton natif, `aria-pressed` indique le
  mode sombre ; son libellé annonce le mode à activer.
- `application_theme.js` est chargé dans le `<head>` avant les styles : il lit `fAnalyzerInterfaceTheme` dans
  `localStorage` et applique `html[data-theme="light|dark"]` avant le rendu (pas d'éclair clair). Par défaut : clair.
  Stockage indisponible : avertissement en console, le bouton marche dans la page et son titre le signale.
- `dark_theme.css`, chargé en dernier : contenu vert très foncé (`--bg: #0c1510`, cartes `#13201a`, champs `#1d2e24`),
  texte `#e5efe8`, même accent vert (texte d'accent éclairci `#7fd19b`), pastilles sur fonds sombres teintés. Le menu
  latéral ne change pas.
- Tests : toutes les pages en clair **et sombre** à 320/390/1440 px, contrastes, clavier, navigation/rechargement,
  page d'erreur, stockage bloqué et bouton absent visuellement sans JavaScript.

### Dashboard

- `templates/pages/dashboard.html`, organisé en **rubriques** (`.dashboard-section`, titre `.dashboard-section-heading`
  opaque car posé sur la photo de fond) :
  1. guide repliable `<details class="dashboard-guide">` (4 étapes, fermé par défaut) ;
  2. rubrique **Incidents** (`#rubrique-incidents`) : cartes `<a class="stat-card stat-card-link">` (ouverts, en retard,
     traités, temps moyen), puis `.dashboard-incident-grid` = incidents ouverts récents + répartition par sévérité ;
  3. rubrique **Alertes et logs** (`#rubrique-alertes`) : cartes `<a class="summary-card alert-summary-…">` (à traiter,
     critique et haute, moyenne, faible et information), graphique d'activité 7 jours, graphique circulaire.
  Le résumé des alertes était en tête de la page Alertes ; il est calculé par `web_interface/alert_severity_overview.py`
  (`build_alert_severity_overview`) : hors démonstration, compteurs des logs **reçus** depuis le démarrage (via
  `backend_gateway.read_raw_syslog_statistics`), en démonstration ceux des alertes en base. Les règles CSS
  correspondantes sont passées de `alerts.css` à `dashboard.css`. Aucun chiffre n'est inventé.
- **Pas de détail technique à l'écran** (application déployée pour toute l'équipe) : ni variable d'environnement, ni
  `.env`, ni commande, ni nom de conteneur, ni modèle ou jetons de l'assistant. Les encadrés explicatifs (Journaux,
  Logs bruts, Paramètres, Playbooks, journal d'audit) ont été retirés ; les pannes affichent « prévenez un
  administrateur » et la consigne technique est écrite dans les journaux du service concerné. Test :
  `test_pages_no_longer_show_developer_details`.
- Le bandeau de contexte affiche `alert_source_indicator` (`.source-context.alert-source-<mode>`) : les trois modes
  de source (démo, écoute active, écoute inactive) restent visibles sur le dashboard comme sur les autres pages.
- `static/css/dashboard.css` porte la composition responsive ; les couleurs viennent de `application_theme.css`
  (thème global). L'ancien thème noir/blanc propre au dashboard (`dashboard_theme.css`/`.js`, blocs
  `document_attributes` et `page_head_scripts` du layout) a été retiré lors de la fusion des branches
  `analyzer_connected` et `feature/fortianalyzer-collector` : il entrait en conflit avec le thème global
  (`application_theme.css` force les couleurs avec `!important`).
- `application_theme.css` contient aussi les versions claires de l'indicateur de source (bandeau démo, badge du haut,
  statut du menu), définies d'abord en sombre dans `application_shell.css`.

## Ajustements du 2026-12-22

- En-tête de chaque page : remplacé le 2026-12-23, voir ci-dessous.
- Journaux : plus de bouton « Lancer une collecte » ni de route `POST /journaux/collecte` (collecte automatique ;
  `POST /api/collecte` reste pour l'exploitation).
- Logs bruts : le détail d'un log n'affiche plus que « N° … » (ni protocole, ni émetteur, ni devenir : la colonne
  « enregistré / écarté » le dit déjà).
- Paramètres > Utilisateurs : avatar de 40 px à gauche du nom, nom en 15 px, boutons « Mot de passe » et « Supprimer »
  côte à côte (`settings.css`).
- Fiche d'incident : zone « Supprimer l'incident » avec glissière de confirmation (`static/js/slide_to_confirm.js`,
  détails dans docs/technical/incidents.md).

## Ajustements du 2026-12-23

- En-tête de chaque page (`.page-heading`) : bandeau pleine largeur et bas (titre et explication sur la même ligne quand
  la place le permet, environ 60 px au lieu de 130 à 150). Le sur-titre « CENTRE DE SÉCURITÉ » est retiré.
- Onglets `.settings-tab` et `.view-tab` : même apparence de bouton, définie dans `application_theme.css`. L'onglet ouvert
  est rempli (`--accent`, texte blanc) et porte `aria-current="page"`.
- Zones de saisie : fond teinté `--form-surface` (création d'incident, actions, conclusion, playbook, compte, délais), pour
  que les champs blancs ressortent. Une nouvelle zone de saisie s'ajoute à la liste en fin d'`application_theme.css`. En
  mode sombre, la zone est plus foncée que la carte et les champs plus clairs.
- Fiche d'incident : playbook et aide-mémoire en 16 à 18 px, texte sur toute la largeur et bouton en dessous. Une étape
  faite n'est plus barrée.
- Icônes : `body svg *` hérite de la couleur de l'icône (les icônes des boutons verts étaient noires).
- Rapport (`incident_report.css`) : la feuille redéfinit ses jetons de couleur, elle reste claire en mode sombre et à
  l'impression. `incident_report_selection.js` gère les cases de l'onglet « Traités ».
- `describe_incident_audit_event` (`display_formatting.py`) traduit les événements d'un incident pour l'historique et le
  rapport (« Statut : Nouveau → Résolu » au lieu des codes internes).

## Indicateur de source des alertes

`application_layout.build_alert_source_indicator()` (sans accès à la base, via
`log_collection.service.describe_collection_configuration`) fournit `alert_source_indicator` (`mode`, `badge_label`,
`description`) à toutes les pages. `mode` ∈ `demo` / `live` / `live-inactive` sert de classe CSS : `body.alert-source-page-<mode>`
(liseré fixe de 3 px), badge `.alert-source-badge` dans `partials/topbar.html`, ligne dans `partials/sidebar.html`, et
bandeau `.demo-mode-ribbon` (seulement en `demo`, `layouts/application_layout.html`). Styles :
`static/css/application_shell.css` ; animation du point vert désactivée si `prefers-reduced-motion`. La page d'erreur,
autonome, ne l'affiche pas.

## Données de démonstration

`python -m scripts.load_synthetic_demo_data` (base migrée, `APPLICATION_ENVIRONMENT` ≠ `production`) : 3 playbooks,
8 alertes, 6 incidents, un import. Tout est synthétique et marqué comme tel.

## Tests

`tests/web_interface/test_web_pages.py` : chaque page s'affiche sur une base vide, liens des cartes du tableau de bord,
parcours complets via les formulaires (création, actions, étapes, checklist, playbook, délais, escalade), erreurs HTML
vs JSON, messages limités aux clés connues.
`test_application_theme_browser.py` charge les réponses du client de test dans Chromium, sans réseau réel
(polices distantes bloquées, repli typographique testé). Il couvre les pages peuplées, formulaires et erreurs à
320/390/1440 px : débordement global ≤ 1 px, texte courant ≥ 15 px, boutons ≥ 36 px et ≥ 13 px,
contraste primaire ≥ 4,5:1, recherche et navigation mobiles conservées, croix et ☰ masqués sur grand écran, menu
vert foncé avec élément actif lisible, absence de pied de page.
`test_raw_syslog_feed_browser.py` vérifie l'ancrage et la pause avec les feuilles de style réellement chargées.
Exécution : `$env:PLAYWRIGHT_BROWSER_CHANNEL = "chrome"; python -m pytest tests/web_interface` si Chrome est installé,
sinon Chromium Playwright. Sans Playwright ou moteur disponible, seuls les tests navigateur sont ignorés.
- Les rubriques Alertes ont un en-tête contrasté clair/sombre, un titre Manrope 18 px / 800, un accent latéral
  et une flèche encadrée. Les logs restent à 14 px / 500 et le tableau est en retrait de 18 px.
  Une marge de 14 px et un contour arrondi séparent les rubriques ; ces repères ne dépendent pas du texte.
  Les tests navigateur vérifient l'écart typographique, le fond distinct, le retrait et la séparation en clair/sombre.
- En mode réel, les trois compteurs de sévérité et les deux graphiques Alertes utilisent
  `raw_syslog_feed.read_raw_syslog_statistics`, avant filtrage, sur une période commune depuis le démarrage
  du récepteur. Ils ne dépendent pas des 2 000 messages conservés pour affichage. Faible inclut faible et information ;
  les niveaux inconnus sont signalés hors graphique. Les compteurs sont volatils et repartent à zéro au redémarrage,
  y compris lors du rechargement du backend. Une écoute inactive est explicitement signalée.
  Le total en base, les rubriques et les actions restent fondés sur les logs stockés. En mode démo,
  les graphiques gardent leurs comptes historiques en base. Aucun abaissement du seuil, aucune nouvelle écriture,
  aucune création automatique d'incident. Les faibles ne deviennent pas des alertes à traiter.
