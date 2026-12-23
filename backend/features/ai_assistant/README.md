# Fonctionnalité : assistant IA

Onglet « Assistant IA » : l'analyste pose une question ; un signal PostgreSQL réveille le worker, qui lance Claude Code
(abonnement Claude, aucune clé API) ; Claude Code cherche dans la base (lecture seule) et répond en flux.
Doc technique : `docs/technical/ai_assistant.md` · doc utilisateur : `docs/overview/ai_assistant.md`.

## Fichiers

| Fichier | Rôle |
|---|---|
| `models.py` | Tables `ia_conversations`, `ia_messages`, `ia_fragments_message`, `ia_appels_outils`, `ia_demandes_connexion`, `ia_etat_service` |
| `schemas.py` | Entrées/sorties (question, conversation, progression d'une réponse, état du service) |
| `repository.py` | Accès aux tables ia_* (côté interface et côté worker, dont la file `FOR UPDATE SKIP LOCKED`) |
| `service.py` | Déposer une question (quotas, budget, une réponse à la fois), lire conversations et progression |
| `claude_connection_service.py` | Page Accès à Claude : déposer un test ou une copie du jeton, relire le résultat |
| `claude_connection_request_processing.py` | Traitement de ces demandes dans le worker |
| `claude_connection_repository.py` | Accès à `ia_demandes_connexion` |
| `router.py` | API JSON `/api/ia/...` |
| `ai_assistant_settings.py` | Réglages `CLAUDE_CODE_OAUTH_TOKEN`, `AI_ASSISTANT_*`, connexions du worker ; `CLAUDE_CODE_DEV_TOKEN_SYNC_DIRECTORY` (développement seulement : jeton recopié à chaque expiration, voir `dev_tools/claude_token_sync/`) |
| `investigation_query_repository.py` | Requêtes de recherche sur les vues `ia_lecture` (ou tables de base en test) |
| `investigation_tools.py` | Les 7 outils proposés à Claude : définitions, validation, exécution, encadrement des données |
| `assistant_system_prompt.py` | Consignes système (périmètre, citations, injection de prompt, sources) |
| `answer_generation.py` | Une session Claude Code par réponse : recherches tracées, écriture des fragments, vérification des citations |
| `database_signals.py` | Écoute des signaux PostgreSQL (`ia_nouvelle_question`, `ia_demande_connexion`, `ia_fragment`, `ia_reponse_terminee`) |
| `assistant_worker.py` | Processus du conteneur `ia_worker` (`python -m backend.features.ai_assistant.assistant_worker`) |

Intégration externe : `backend/integrations/claude_code/claude_code_session_client.py` (seul fichier qui lance Claude Code).
Interface : `web_interface/pages/ai_assistant_page.py`, `web_interface/ai_answer_signal_hub.py` (relais des signaux), `templates/pages/ai_assistant.html`,
`static/js/ai_assistant_page.js`, `static/css/ai_assistant.css`. Migrations : `0005_add_ai_assistant.py`, `0006_signal_ai_assistant_with_postgresql_notify.py`, `0009_add_claude_connection_requests.py`.
Page Accès à Claude : `web_interface/pages/settings_claude_access_page.py`, `static/js/claude_access_page.js`, `static/css/claude_access.css`.

## Tester

```
pytest tests/features/ai_assistant tests/integrations/claude_code tests/web_interface/test_ai_assistant_page.py
# Droits PostgreSQL réels (base de test dédiée) :
TEST_POSTGRESQL_DATABASE_URL=postgresql+psycopg://soc:...@localhost:5432/soc_incidents_test pytest tests/postgresql_integration
```

Les tests ne lancent jamais Claude Code : `tests/features/ai_assistant/ai_assistant_test_helpers.py` fournit `FakeClaudeCodeClient`.
