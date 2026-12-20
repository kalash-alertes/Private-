# Fonctionnalité : assistant IA

Onglet « Assistant IA » : l'analyste pose une question, Claude cherche dans la base (lecture seule) et répond en flux.
Doc technique : `docs/technical/ai_assistant.md` · doc utilisateur : `docs/overview/ai_assistant.md`.

## Fichiers

| Fichier | Rôle |
|---|---|
| `models.py` | Tables `ia_conversations`, `ia_messages`, `ia_fragments_message`, `ia_appels_outils`, `ia_etat_service` |
| `schemas.py` | Entrées/sorties (question, conversation, progression d'une réponse, état du service) |
| `repository.py` | Accès aux tables ia_* (côté interface et côté worker, dont la file `FOR UPDATE SKIP LOCKED`) |
| `service.py` | Déposer une question (quotas, budget, une réponse à la fois), lire conversations et progression |
| `router.py` | API JSON `/api/ia/...` |
| `ai_assistant_settings.py` | Réglages `ANTHROPIC_API_KEY`, `AI_ASSISTANT_*`, connexions du worker |
| `investigation_query_repository.py` | Requêtes de recherche sur les vues `ia_lecture` (ou tables de base en test) |
| `investigation_tools.py` | Les 7 outils proposés à Claude : définitions, validation, exécution, encadrement des données |
| `assistant_system_prompt.py` | Consignes système (périmètre, citations, injection de prompt, sources) |
| `answer_generation.py` | Boucle Claude ↔ recherches, écriture des fragments, vérification des citations |
| `assistant_worker.py` | Processus du conteneur `ia_worker` (`python -m backend.features.ai_assistant.assistant_worker`) |

Intégration externe : `backend/integrations/anthropic_claude/claude_streaming_client.py` (seul fichier qui importe le SDK).
Interface : `web_interface/pages/ai_assistant_page.py`, `templates/pages/ai_assistant.html`,
`static/js/ai_assistant_page.js`, `static/css/ai_assistant.css`. Migration : `db/migrations/versions/0005_add_ai_assistant.py`.

## Tester

```
pytest tests/features/ai_assistant tests/web_interface/test_ai_assistant_page.py
# Droits PostgreSQL réels (base de test dédiée) :
TEST_POSTGRESQL_DATABASE_URL=postgresql+psycopg://soc:...@localhost:5432/soc_incidents_test pytest tests/postgresql_integration
```

Les tests n'appellent jamais Anthropic : `tests/features/ai_assistant/ai_assistant_test_helpers.py` fournit un faux client.
