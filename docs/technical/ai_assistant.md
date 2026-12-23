# Assistant IA (onglet « Assistant IA ») — documentation technique

L'analyste pose une question en français. **Claude Code**, connecté avec l'**abonnement Claude** (aucune clé API),
cherche dans la base de l'application avec des outils **en lecture seule**, puis répond en citant les logs lus.
La réponse s'affiche au fil de l'écriture. Questions, morceaux de réponse et fin de réponse passent par la base de
données, et des **signaux PostgreSQL** (LISTEN / NOTIFY) réveillent chaque étape.

Code : `backend/features/ai_assistant/`, `backend/integrations/claude_code/`, `web_interface/pages/ai_assistant_page.py`,
`web_interface/ai_answer_signal_hub.py`.

## 1. Choix d'architecture

| Option étudiée | Retenue ? | Pourquoi |
|---|---|---|
| Fichiers questions / réponses (idée de départ) | Non | Une base est plus rapide et plus sûre pour plusieurs postes : file d'attente transactionnelle, reprise après redémarrage, pas de lecture partielle de fichier. Le principe est gardé : le code est l'intermédiaire, Claude Code signale sa fin. |
| API Messages avec clé API | Non | Refusé par l'utilisateur : tout passe par Claude Code et l'abonnement. |
| **Claude Code (SDK Claude Agent) dans un conteneur isolé + base comme file + signaux PostgreSQL** | **Oui** | Claude Code ne reçoit **que** nos 7 recherches (tous ses outils intégrés sont coupés). La base sert de file et de canal de diffusion ; les signaux évitent l'attente active. |

**Abonnement et plusieurs utilisateurs.** Toutes les questions de tous les postes consomment le quota d'un seul
abonnement. Les conditions d'Anthropic réservent l'abonnement à l'usage personnel de son titulaire ; l'utilisateur a
choisi ce fonctionnement en connaissance de cause. Si le compte est limité, passer à une clé API ne demande que de
remplacer l'intégration `backend/integrations/claude_code/` (interface `ClaudeCodeAnswerClient`).

## 2. Flux d'une question et signaux

```
navigateur ──POST /ia/questions──► frontend ──INSERT + COMMIT──► ia_messages (question + réponse « en_attente »)
                                                     │ déclencheur ─► NOTIFY ia_nouvelle_question (id réponse)
ia_worker (LISTEN ia_nouvelle_question) ◄────────────┘
   │  prend la réponse (SELECT … FOR UPDATE SKIP LOCKED) ─► « en_cours »
   │  lance une session Claude Code (SDK Claude Agent, CLI embarquée)
   │    texte de Claude ─► ia_fragments_message (paquets 0,25 s / 400 car.) ─► NOTIFY ia_fragment
   │    Claude appelle une recherche ─► fragment « recherche » ─► exécution (rôle soc_ia_lecteur) ─► ia_appels_outils
   │  fin de la session = Claude a fini ─► réponse « termine » / « erreur » ─► NOTIFY ia_reponse_terminee
frontend (thread LISTEN ia_fragment, ia_reponse_terminee) ─► réveille le flux SSE de cette réponse
navigateur ◄──SSE GET /ia/reponses/{id}/flux── nouveaux morceaux, puis « fin » avec la réponse complète
```

- **Signaux** (migration `0006`) : déclencheurs `ia_messages_signaler` et `ia_fragments_message_signaler`. La charge
  utile est l'identifiant de la réponse, jamais une donnée de log. PostgreSQL n'envoie un signal qu'à la **validation**
  de la transaction : jamais pour une écriture annulée.
- **Secours** : un signal peut se perdre (connexion coupée, redémarrage). Le worker relit la file toutes les 2 s,
  le flux SSE toutes les 1 s (0,2 s sans PostgreSQL, en tests). `PostgresqlSignalListener` se reconnecte seul.
- **Repli navigateur** : si le flux SSE coupe, le script relit `GET /ia/reponses/{id}/progression?apres=N`.
- **Une réponse en cours par conversation** (409 sinon). Le worker rédige `AI_ASSISTANT_CONCURRENT_ANSWERS` réponses
  en parallèle (un thread et une session Claude Code chacune) ; les autres attendent dans la file.
- **Redémarrage du worker** : les réponses restées « en_cours » passent en « erreur » (« Reposez la question »).
- **Historique** : chaque session Claude Code est neuve (rien n'est gardé dans le conteneur). Les échanges réussis
  précédents sont rejoués en texte dans la consigne (`<conversation_precedente>`, 40 000 caractères au plus,
  le plus ancien coupé). Les paires en erreur sont omises.

## 3. Session Claude Code (`backend/integrations/claude_code/claude_code_session_client.py`)

Le paquet `claude-agent-sdk` (requirements.txt) embarque la commande `claude` : rien d'autre à installer.
**Sa version compte** : le service Claude refuse une version de Claude Code trop ancienne pour le modèle choisi
(`claude_code_version_too_old`, ex. `claude-opus-5-5` exige Claude Code ≥ 2.1.280). `claude-agent-sdk==0.2.200`
embarque Claude Code 2.1.353 (`claude_agent_sdk/_cli_version.py`). Après un changement de modèle ou de version :
mettre à jour `requirements.txt`, retélécharger `docker_wheels/`, reconstruire l'image. L'erreur affichée à l'analyste
reprend alors le message du service (plus d'« erreur inconnue » muette).
Options de chaque session :

| Option | Valeur | Effet |
|---|---|---|
| `tools` | `[]` | Aucun outil intégré : ni Bash, ni lecture/écriture de fichiers, ni web, ni sous-agent |
| `mcp_servers` | serveur « soc » **dans le processus** | Nos 7 recherches, exécutées par le worker (`run_tool`) |
| `allowed_tools` | `mcp__soc__*` | Seules ces recherches sont pré-autorisées |
| `disallowed_tools` | liste des outils intégrés | Refus redondant (défense en profondeur) |
| `can_use_tool` | refuse tout | Tout autre outil demandé est refusé et journalisé |
| `setting_sources` | `[]` | Aucun CLAUDE.md, réglage ni plugin lu sur le disque |
| `cwd` | dossier temporaire vide | Effacé à la fin de la session |
| `env` | `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_API_KEY=""`, mises à jour et télémétrie coupées | Connexion par l'abonnement uniquement |
| `max_turns` | `AI_ASSISTANT_MAXIMUM_SEARCH_ROUNDS + 1` | Au-delà : note « nombre maximal de recherches atteint » |
| `include_partial_messages` | `True` | Le texte arrive par morceaux (`text_delta`) |

La question est envoyée en mode flux (exigé par `can_use_tool`). Une erreur annoncée par Claude Code
(`authentication_failed`, `rate_limit`, `billing_error`…) est notée, le flux est lu jusqu'au bout, puis l'erreur est
levée en français (`ClaudeCodeUnavailableError`) ; elle apparaît sur la réponse.

## 4. Tables (migrations `0005_add_ai_assistant.py` et `0006_signal_ai_assistant_with_postgresql_notify.py`)

| Table | Rôle | Points notables |
|---|---|---|
| `ia_conversations` | Conversations d'un compte | `identifiant_utilisateur` = UUID du compte connecté (`utilisateurs.id`) ; avant la migration `0007`, c'était un cookie de navigateur (`soc_ia_utilisateur`), ces anciennes conversations ne sont plus rattachées à personne |
| `ia_messages` | Questions et réponses | `statut` ∈ en_attente, en_cours, termine, erreur (CHECK) ; `contenu_api` = trace de la session (moteur, identifiant de session, tours, recherches) ; jetons ; `references_verifiees` / `references_inconnues` |
| `ia_fragments_message` | Morceaux diffusés | `id` BIGINT auto-incrémenté = curseur du flux ; `type` ∈ texte, recherche, etat |
| `ia_appels_outils` | Audit de chaque recherche | outil, paramètres, nombre de résultats, identifiants de logs renvoyés, durée, erreur |
| `ia_demandes_connexion` | Tests de Claude et copies du jeton demandés par un administrateur | migration `0009` ; `type` ∈ test_connexion, synchronisation_cle ; mêmes statuts que `ia_messages` |
| `ia_etat_service` | Signe de vie du worker (1 ligne) | toutes les 5 s ; `claude_code_configure` (jeton présent) ; > 30 s = « service IA arrêté » |

Uniquement sur PostgreSQL (les tests SQLite utilisent les tables de base, sans signaux) :

- schéma **`ia_lecture`** : vues `logs`, `incidents`, `playbooks`, `etapes_playbook` (colonnes utiles seulement) ;
- rôle **`soc_ia_lecteur`** : SELECT sur ces vues seulement ; `default_transaction_read_only`, `statement_timeout = 5s` ;
  chaque recherche ouvre en plus une transaction `READ ONLY` ;
- rôle **`soc_ia_redacteur`** (worker) : tables ia_* seulement, aucun DELETE ; il fait aussi le `LISTEN` ;
- fonctions `ia_signaler_message()` / `ia_signaler_fragment()` et leurs déclencheurs (migration 0006).

Les rôles sont créés **NOLOGIN** ; `scripts/configure_ai_database_roles.py` (lancé par `scripts/start_backend.sh`) leur
donne un mot de passe depuis `AI_DATABASE_READER_PASSWORD` / `AI_DATABASE_WRITER_PASSWORD` (générés par `start-dev.sh`).

## 5. Outils proposés à Claude Code (`investigation_tools.py`)

| Outil | Ce qu'il fait | Limites |
|---|---|---|
| `resumer_base` | Volume, période, criticités, incidents par statut | — |
| `rechercher_logs` | Logs filtrés (texte, criticité min., type, IP, utilisateur, période) | 50 lignes max |
| `compter_logs` | Total et regroupement (type, criticité, IP, utilisateur, action, statut, description, jour, heure) | 50 groupes max |
| `lire_log` | Un log complet + incident lié, par identifiant interne (UUID) **ou** identifiant FortiAnalyzer `faz-…` (colonne `identifiant_source`, celui affiché sur la page Alertes) | 80 champs, 500 caractères par valeur |
| `rechercher_incidents` | Par statut, criticité, texte ou numéro INC | 50 lignes max |
| `lister_playbooks` / `lire_playbook` | Procédures avec leur **source** | seule origine autorisée d'une procédure |

Entrées validées par Pydantic (`extra="forbid"`, bornes) ; une erreur est rendue à Claude (`is_error`) au lieu de lever.

## 6. Sécurité

| Risque | Mesure |
|---|---|
| Claude Code agit hors de son périmètre | Outils intégrés coupés (4 barrières, § 3) ; ses seules actions sont nos 7 recherches. Il **écrit** seulement à travers le worker (fragments et réponse, rôle `soc_ia_redacteur`) et **lit** la question qu'on lui donne et les vues `ia_lecture` (rôle `soc_ia_lecteur`, sans écriture). Conteneur `ia_worker` : `read_only`, `/tmp` en mémoire (256 Mo), `cap_drop: ALL`, `no-new-privileges`, non-root, sans port, **sans `.env`** et sans accès aux fichiers du PC (seul `./backend` est monté, en lecture seule, en développement). |
| Injection de prompt via un log | Données encadrées `{"donnees_non_fiables": …}` + consigne système ; valeurs tronquées ; citations `[log:UUID]` comparées aux identifiants réellement renvoyés (référence inconnue en orange) ; procédures uniquement depuis les playbooks ; audit de chaque recherche. |
| Fuite par le navigateur | Rendu Markdown en `textContent` : aucun lien ni image créé. CSP : `connect-src 'self'`, `img-src 'self' data:`. |
| Consommation du quota | Questions/heure/compte, jetons/jour pour l'équipe, longueur de question, questions par conversation, nombre de tours. |
| Jeton de l'abonnement | Uniquement dans le `.env`, transmis au seul `ia_worker` (vidé pour backend et frontend) ; jamais journalisé (journaux du SDK au niveau WARNING). Révocable depuis le compte Claude. |
| Accès d'autres postes | Connexion obligatoire (session par compte, voir [user_accounts.md](user_accounts.md)) : chacun ne voit que ses conversations. N'ouvrir qu'à un réseau de confiance (`-AllowedRemoteAddresses`) et en HTTPS avant toute exposition plus large. |

Les extraits de logs lus par Claude (IP, utilisateurs…) partent vers les serveurs d'Anthropic.

## 7. Réglages (`.env`, section ASSISTANT IA)

`CLAUDE_CODE_OAUTH_TOKEN` (créé avec `claude setup-token`), `AI_ASSISTANT_MODEL`, `AI_ASSISTANT_EFFORT`
(low, medium, high, max), `AI_ASSISTANT_QUESTIONS_PER_HOUR_PER_USER`, `AI_ASSISTANT_DAILY_TOKEN_BUDGET`,
`AI_ASSISTANT_MAXIMUM_QUESTION_LENGTH`, `AI_ASSISTANT_MAXIMUM_QUESTIONS_PER_CONVERSATION`,
`AI_ASSISTANT_MAXIMUM_SEARCH_ROUNDS`, `AI_ASSISTANT_CONCURRENT_ANSWERS`, `AI_DATABASE_READER_PASSWORD`,
`AI_DATABASE_WRITER_PASSWORD`. Après modification : `docker compose up -d ia_worker`.

**Développement seulement (amovible) : jeton recopié à chaque expiration.** Si `CLAUDE_CODE_DEV_TOKEN_SYNC_DIRECTORY`
est réglé (fichier `docker-compose.dev-claude-token-sync.yml`, activé par `COMPOSE_FILE` dans le `.env`), le worker ne
lit plus `CLAUDE_CODE_OAUTH_TOKEN` mais le dossier partagé `.claude_token_sync/` (`token`, `expires_at` en ms), avant
chaque réponse (`backend/integrations/claude_code/development_token_file_source.py`). Jeton expiré (marge de 2 min) ou
refusé par Claude (`authentication_failed`) ⇒ fichier signal `refresh_request`, puis attente de 20 s au plus d'un jeton
valide. Le script Windows `dev_tools/claude_token_sync/sync_claude_token_to_ai_worker.py` recopie le jeton de
`%USERPROFILE%\.claude\.credentials.json` au démarrage, à chaque renouvellement par Claude Code, et à chaque signal ;
si le jeton Windows est lui-même expiré, il lance `claude -p` (modèle Haiku, au plus toutes les 5 min) pour que Claude
Code renouvelle sa session. Le client reçoit une « source de jeton » (`ClaudeCodeTokenSource`) : `FixedClaudeCodeToken`
en production. Retrait : `dev_tools/claude_token_sync/README.md`.

**Paramètres > Accès à Claude (`/parametres/acces-claude`, administrateurs).** L'interface n'a pas le jeton : elle dépose
une ligne dans `ia_demandes_connexion` (migration `0009`), le déclencheur envoie `ia_demande_connexion`, et le worker la
traite dans un fil à part (`claude_connection_request_processing.py`) : une copie du jeton peut attendre 45 s sans
retarder les réponses aux analystes. Le script `claude_access_page.js` relit la demande toutes les 0,7 s.

- `test_connexion` : vraie session Claude Code sans outil, effort `low`, un seul tour. Sans message : « Réponds seulement
  par le mot : OK ». Message libre : 1 000 caractères au plus ; réponse coupée à 2 000. Ces jetons ne sont pas comptés
  dans `AI_ASSISTANT_DAILY_TOKEN_BUDGET`.
- `synchronisation_cle` : dépose `refresh_request` même si le jeton est valide ; réussie quand le script Windows efface ce
  signal. Refusée (422) avec un jeton fixe : le bouton est alors désactivé.
- Une demande à la fois (409). Worker sans signe de vie depuis 30 s : refus (422). Demande de plus de 3 min, ou en cours au
  redémarrage du worker : passée en erreur.
- `ia_etat_service.cle_synchronisable` et `expiration_cle` sont écrits par le worker ; le jeton n'est jamais en base.
- Droits de `soc_ia_redacteur` sur la table : SELECT et UPDATE seulement.

## 8. Routes de l'interface

| Route | Rôle |
|---|---|
| `GET /ia[?conversation=…]` | Page plein écran (sans en-tête de page) ; session obligatoire, conversations du compte connecté ; CSP stricte |
| `GET /ia/historique` | Toutes les conversations du compte (50 au plus, `CONVERSATIONS_LISTED_MAXIMUM`) ; mêmes en-têtes. Repli sans JavaScript du bouton « Historique » |
| `GET /ia/historique/liste` | JSON `[{url, titre, detail}]` pour la mini-fenêtre « Historique » du menu (toutes les pages) ; 401 sans session |
| `POST /ia/questions` (JSON) | 201 + identifiants ; 404 / 409 / 422 avec `{detail}` |
| `GET /ia/reponses/{id}/flux?apres=N` | SSE réveillé par les signaux : `fragment` …, puis `fin` ; commentaire toutes les 15 s |
| `GET /ia/reponses/{id}/progression?apres=N` | Même contenu en JSON (repli) |
| `GET /parametres/acces-claude` | Page Accès à Claude (administrateurs) |
| `POST /parametres/acces-claude/test` (JSON `{message?}`) · `/synchronisation` | 202 + demande ; 409 / 422 avec `{detail}` |
| `GET /parametres/acces-claude/demandes/{id}` | État et résultat de la demande, date d'expiration de la clé |

API JSON (backend) : `/api/ia/questions`, `/api/ia/conversations`, `/api/ia/conversations/{id}`,
`/api/ia/reponses/{id}/progression`, `/api/ia/etat`.

## 9. Tests

- `tests/features/ai_assistant/` : faux client Claude Code (`FakeClaudeCodeClient`, aucun processus ni réseau) :
  service, outils, rédaction (outils proposés, flux, citations, historique, plafond de tours, erreur), worker (sans
  jeton, reprise), relais de signaux (`test_database_signals.py`).
- `tests/integrations/claude_code/` : lecture du flux, jetons, messages d'erreur, outils intégrés refusés.
- `tests/web_interface/test_ai_assistant_page.py` : page, cookie, CSP, SSE.
- `test_claude_connection_requests.py`, `test_settings_claude_access_page.py` : test, message libre, copie du jeton.
- `tests/postgresql_integration/` : droits réels des rôles, et signaux envoyés à la validation
  (`test_ai_assistant_signals.py`).
- Vérification manuelle faite dans le conteneur `ia_worker` : la CLI démarre, joint le service et renvoie un refus
  d'authentification lisible avec un jeton invalide.

## 10. Exploitation

- Logs du worker : `docker compose logs -f ia_worker` (« Signal reçu », erreurs ; jamais de jeton ni de question).
- **Réponse lente** : comparer `ia_messages.debut_traitement` et `ia_appels_outils.created_at` (les recherches durent
  quelques dizaines de ms). Le temps perdu est presque toujours réseau : sur le poste Windows + WSL, connexions vers
  Claude qui se bloquent (70 s à 8 min). Contournement temporaire : `HTTPS_PROXY` du worker
  (`AI_WORKER_HTTPS_PROXY`) vers le proxy de sortie par Windows (`docs/technical/tools.md`). Vide en production.
  Pour voir le journal détaillé de Claude Code, lancer une session avec `extra_args={"debug-to-stderr": None}`
  (lignes « Slow first byte », « API error », « first byte after »).
- Consommation : `SELECT date_trunc('day', created_at), sum(jetons_entree + jetons_sortie) FROM ia_messages GROUP BY 1;`
- Audit : `SELECT m.created_at, a.libelle, a.nombre_resultats FROM ia_appels_outils a JOIN ia_messages m ON m.id = a.message_id ORDER BY 1 DESC;`
- Écouter les signaux à la main : `docker compose exec database psql -U soc -d soc_incidents -c "LISTEN ia_fragment"`.

## Un seul identifiant de log affiché (2026-12-21)

Seul l'UUID (`logs.id`) est affiché dans l'application (page Alertes, aperçu et fiche du log, fiche d'incident) et
renvoyé à Claude ; c'est aussi lui que Claude cite (`[log:…]`). `logs.identifiant_source` (`faz-…`, empreinte du
log calculée à la collecte) reste en base uniquement comme **clé de déduplication** : c'est elle qui garantit qu'un
log réimporté ne crée pas de doublon (AGENTS.md §5, contrainte d'unicité). Elle n'est plus affichée nulle part ;
`lire_log` et la recherche texte l'acceptent encore par tolérance. Test :
`test_log_is_found_from_its_uuid_and_tolerates_the_deduplication_fingerprint`.

## Messages d'erreur affichés (2026-12-21)

L'écran ne montre que des phrases simples (« L'assistant IA n'est pas connecté à son abonnement pour le moment. Si le
problème persiste, prévenez un administrateur. »). La consigne technique (jeton `CLAUDE_CODE_OAUTH_TOKEN`,
`claude setup-token`, version de `claude-agent-sdk`, texte d'erreur du service) est écrite en `WARNING` dans les
journaux d'`ia_worker` : `wsl docker compose logs ia_worker`. Le modèle et le nombre de jetons de chaque réponse sont
toujours enregistrés en base mais ne sont plus affichés.
