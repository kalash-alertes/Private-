# Assistant IA (onglet « Assistant IA ») — documentation technique

L'analyste pose une question en français ; Claude (API Anthropic) cherche dans la base de l'application avec des
outils **en lecture seule**, puis répond en citant les logs lus. La réponse s'affiche au fil de l'écriture.
Code : `backend/features/ai_assistant/`, `backend/integrations/anthropic_claude/`, `web_interface/pages/ai_assistant_page.py`.

## 1. Choix d'architecture

| Option étudiée | Retenue ? | Pourquoi |
|---|---|---|
| Fichiers questions / réponses lus et écrits par Claude Code (idée de départ) | Non | Le streaming par fichier est fragile (lecture partielle, verrous) et Claude Code est un agent généraliste (terminal, fichiers) qu'il faudrait ensuite brider. |
| Claude Code / Agent SDK en conteneur | Non (pour l'instant) | Utile pour un agent qui code ; ici il n'a besoin que de 7 recherches. Plus de surface d'attaque pour rien. Reste possible : l'intégration est derrière une interface (`ClaudeStreamingClient`). |
| **API Messages + outils définis par l'application, base de données comme file et canal de diffusion** | **Oui** | Claude ne peut *que* appeler nos 7 fonctions de recherche ; la base sert de file d'attente (multi-postes, reprise après redémarrage) et de canal de diffusion (fragments). |

Abonnement Claude (Pro/Max) : réservé à l'usage personnel de son titulaire. Dès que d'autres analystes utilisent
l'onglet, une **clé API** (console Anthropic, facturation à l'usage) est requise par les conditions d'Anthropic.

## 2. Flux d'une question

```
navigateur ──POST /ia/questions──► frontend ──INSERT──► ia_messages (question « termine » + réponse « en_attente »)
                                                                     │
ia_worker (boucle 0,5 s) ◄── SELECT … FOR UPDATE SKIP LOCKED ─────────┘   passe la réponse « en_cours »
   │  appelle Claude (streaming) ──► texte ──► ia_fragments_message (paquets de 0,25 s / 400 caractères)
   │  Claude demande une recherche ──► fragment « recherche » ──► exécution (rôle soc_ia_lecteur) ──► ia_appels_outils
   │  … jusqu'à 8 tours (le dernier interdit les outils) ──► réponse « termine » (ou « erreur »)
navigateur ◄──SSE GET /ia/reponses/{id}/flux── frontend relit les fragments toutes les 0,2 s, puis envoie « fin »
```

- **Repli** : si le flux SSE coupe (proxy, redémarrage), le script relit `GET /ia/reponses/{id}/progression?apres=N`
  chaque seconde, à partir du dernier fragment reçu : rien n'est perdu ni dupliqué.
- **Une réponse en cours par conversation** (409 sinon). Le worker rédige `AI_ASSISTANT_CONCURRENT_ANSWERS` réponses
  en parallèle (threads) ; les autres attendent dans la file.
- **Redémarrage du worker** : les réponses restées « en_cours » passent en « erreur » (« Reposez la question »).
- **Historique** : l'API est sans mémoire ; chaque question renvoie la conversation. Les échanges d'une réponse
  (`contenu_api`, blocs de réflexion compris) sont rejoués **à l'identique** (l'API refuse un historique modifié) ;
  la question est reconstruite à l'identique depuis son texte et sa date (`build_question_with_context`).
  Les paires question/réponse en erreur sont omises.

## 3. Tables (migration `0005_add_ai_assistant.py`)

| Table | Rôle | Points notables |
|---|---|---|
| `ia_conversations` | Une conversation par navigateur | `identifiant_utilisateur` = cookie `soc_ia_utilisateur` |
| `ia_messages` | Questions et réponses | `statut` ∈ en_attente, en_cours, termine, erreur (CHECK) ; `contenu_api` (JSON rejoué) ; jetons ; `references_verifiees` / `references_inconnues` ; unicité (conversation, numero_ordre) |
| `ia_fragments_message` | Morceaux diffusés | `id` BIGINT auto-incrémenté = curseur du flux ; `type` ∈ texte, recherche, etat |
| `ia_appels_outils` | Audit de chaque recherche | outil, paramètres, nombre de résultats, identifiants de logs renvoyés, durée, erreur |
| `ia_etat_service` | Signe de vie du worker (1 ligne) | toutes les 5 s ; > 30 s = « service IA arrêté » dans l'onglet |

Uniquement sur PostgreSQL (les tests SQLite utilisent les tables de base) :

- schéma **`ia_lecture`** : vues `logs`, `incidents`, `playbooks`, `etapes_playbook` (colonnes utiles seulement ;
  rien de `journal_audit`, `executions_import`, ni des tables ia_*) ;
- rôle **`soc_ia_lecteur`** : CONNECT + SELECT sur ces vues ; aucun droit sur `public` ; `default_transaction_read_only`,
  `statement_timeout = 5s`, `idle_in_transaction_session_timeout = 30s` ; chaque recherche ouvre en plus une
  transaction `READ ONLY` (`start_read_only_transaction`) ;
- rôle **`soc_ia_redacteur`** (worker) : SELECT/UPDATE `ia_messages`, SELECT/INSERT `ia_fragments_message` et
  `ia_appels_outils`, SELECT/INSERT/UPDATE `ia_etat_service` ; aucune autre table, aucun DELETE ;
- `REVOKE CONNECT, TEMPORARY ON DATABASE … FROM PUBLIC`.

Les rôles sont créés **NOLOGIN**. `scripts/configure_ai_database_roles.py` (lancé par `scripts/start_backend.sh` après
les migrations) leur donne `LOGIN PASSWORD` depuis `AI_DATABASE_READER_PASSWORD` / `AI_DATABASE_WRITER_PASSWORD`
(16 caractères minimum, littéral échappé par psycopg), ou les repasse NOLOGIN si la variable est vide.

## 4. Outils proposés à Claude (`investigation_tools.py`)

| Outil | Ce qu'il fait | Limites |
|---|---|---|
| `resumer_base` | Volume, période, criticités, incidents par statut | — |
| `rechercher_logs` | Logs filtrés (texte, criticité min., type, IP, utilisateur, période) | 50 lignes max ; 27 champs FortiGate utiles |
| `compter_logs` | Total et regroupement (type, criticité, IP source/destination, utilisateur, action, statut, description, jour, heure) | 50 groupes max |
| `lire_log` | Un log complet + incident lié | 80 champs, 500 caractères par valeur |
| `rechercher_incidents` | Par statut, criticité, texte ou numéro INC | 50 lignes max |
| `lister_playbooks` / `lire_playbook` | Procédures avec leur **source** | seule origine autorisée d'une procédure |

- Entrées validées par Pydantic (`extra="forbid"`, bornes) ; une erreur est renvoyée à Claude (`is_error`) au lieu
  de lever. Les schémas envoyés sont autonomes (pas de `$ref`) et fermés (`additionalProperties: false`).
- `eager_input_streaming` : les paramètres arrivent en flux ; un JSON illisible est retenté (2 fois au plus).

## 5. Sécurité

| Risque | Mesure |
|---|---|
| Claude agit hors de son périmètre | Aucun terminal, fichier, web ni SQL libre : 7 fonctions. Rôle PostgreSQL sans écriture. Conteneur `ia_worker` : `read_only`, `cap_drop: ALL`, `no-new-privileges`, non-root, sans port, mémoire et processus bornés, **sans `.env`** (ne connaît ni `DATABASE_URL` ni le mot de passe principal). |
| Injection de prompt via un log (nom d'utilisateur VPN, URL, User-Agent écrits par un attaquant) | Données encadrées `{"donnees_non_fiables": …}` + consigne système ; valeurs tronquées, caractères de contrôle retirés ; citations `[log:UUID]` comparées aux identifiants réellement renvoyés (référence inconnue signalée en orange) ; procédures uniquement depuis les playbooks avec leur source ; audit de chaque recherche. |
| Fuite de données par le navigateur (image ou lien piégé dans la réponse) | Rendu Markdown maison en `textContent` : **aucun lien ni image créé**. CSP de la page : `connect-src 'self'`, `img-src 'self' data:`, `frame-ancestors 'none'`. |
| Coût | Questions/heure/navigateur, budget de jetons/jour pour l'équipe, longueur de question, questions par conversation, 8 tours de recherche, `max_tokens`. Fixer aussi une limite de dépense dans la console Anthropic. |
| Clé API | Uniquement dans le `.env`, transmise au seul `ia_worker` (vidée pour backend et frontend) ; jamais journalisée (loggers `anthropic` et `httpx2` au niveau WARNING). |
| Accès d'autres postes | Pas d'authentification dans l'application : le cookie sépare les conversations mais **n'authentifie pas**. N'ouvrir qu'à un réseau de confiance, filtré au pare-feu (`-AllowedRemoteAddresses`). |

Données envoyées à Anthropic : les extraits de logs lus par Claude (IP, utilisateurs…). Conservés 30 jours par
Anthropic, non utilisés pour l'entraînement (conditions commerciales de l'API).

## 6. Appel à l'API (`claude_streaming_client.py`)

`client.beta.messages.stream(model, system, messages, tools, max_tokens, output_config={"effort": …},
cache_control={"type": "ephemeral"}, betas=["server-side-fallback-2026-07-01"], fallbacks="default")` ;
`tool_choice={"type": "none"}` au dernier tour. Pas de paramètre `thinking` (Opus 5.5 réfléchit toujours,
la profondeur se règle avec `AI_ASSISTANT_EFFORT`). `stop_reason` traité : `refusal` → erreur lisible ;
`max_tokens` → note « réponse tronquée » (ou erreur si une recherche était en cours). Erreurs typées du SDK
→ messages français (`ClaudeServiceUnavailableError`). 3 nouvelles tentatives automatiques du SDK.

## 7. Réglages (`.env`, section ASSISTANT IA)

`ANTHROPIC_API_KEY`, `AI_ASSISTANT_MODEL` (claude-opus-5-5 / claude-sonnet-5-5), `AI_ASSISTANT_EFFORT`,
`AI_ASSISTANT_QUESTIONS_PER_HOUR_PER_USER`, `AI_ASSISTANT_DAILY_TOKEN_BUDGET`, `AI_ASSISTANT_MAXIMUM_QUESTION_LENGTH`,
`AI_ASSISTANT_MAXIMUM_QUESTIONS_PER_CONVERSATION`, `AI_ASSISTANT_MAXIMUM_SEARCH_ROUNDS`, `AI_ASSISTANT_CONCURRENT_ANSWERS`,
`AI_DATABASE_READER_PASSWORD`, `AI_DATABASE_WRITER_PASSWORD`. Après modification : `docker compose up -d ia_worker`
(et `backend` pour les mots de passe).

## 8. Routes de l'interface

| Route | Rôle |
|---|---|
| `GET /ia[?conversation=…]` | Page ; pose le cookie `soc_ia_utilisateur` (HttpOnly, SameSite=Strict) ; CSP stricte |
| `POST /ia/questions` (JSON) | 201 + identifiants ; 404 / 409 / 422 avec `{detail}` |
| `GET /ia/reponses/{id}/flux?apres=N` | SSE : `fragment` …, puis `fin` (ou `erreur`) ; commentaire toutes les 15 s |
| `GET /ia/reponses/{id}/progression?apres=N` | Même contenu en JSON (repli) |

API JSON (backend) : `/api/ia/questions`, `/api/ia/conversations`, `/api/ia/conversations/{id}`,
`/api/ia/reponses/{id}/progression`, `/api/ia/etat` (l'identifiant d'utilisateur y est un paramètre).

## 9. Tests

`tests/features/ai_assistant/` (faux client Claude, aucun appel réseau) : service (quotas, cloisonnement, conflit),
outils (filtres, troncature, paramètres invalides), rédaction (flux, citations vérifiées, historique rejoué,
plafond de tours, refus, erreur), worker (sans clé, reprise). `tests/web_interface/test_ai_assistant_page.py` :
page, cookie, CSP, SSE. `tests/postgresql_integration/test_ai_assistant_database_roles.py` : droits réels des rôles.

## 10. Exploitation

- Logs du worker : `docker compose logs -f ia_worker` (jamais le contenu des questions ni la clé).
- Coût réel : `SELECT date_trunc('day', created_at), sum(jetons_entree + jetons_sortie) FROM ia_messages GROUP BY 1;`
- Audit : `SELECT m.created_at, a.libelle, a.nombre_resultats FROM ia_appels_outils a JOIN ia_messages m ON m.id = a.message_id ORDER BY 1 DESC;`
