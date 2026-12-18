# Feature `source_logs`

**Rôle** : logs connus de l'application (niveaux au-dessus du seuil de collecte) (table `logs`), déduplication via `identifiant_source`.
Aucune route d'ingestion : l'enregistrement passe par `service.store_source_log_if_new` (collecteur).
`service.count_source_logs_by_type` fournit les effectifs par type exact, filtrables par criticité,
pour les rubriques dépliables de la page Alertes ; aucun changement des logs ni des incidents.
`service.describe_source_log_events` dit de quoi parle chaque log (titre et précisions lus dans `logdesc`, `reason`,
`status`, `action`...) ; règles dans `source_log_event_description.py`.

**Fichiers** : `models.py` · `schemas.py` (`NewSourceLogData`, `SourceLogMetadataRead`, `SourceLogDetailRead`, filtres) ·
`repository.py` (`INSERT ... ON CONFLICT DO NOTHING`) · `service.py` · `router.py` (`GET /logs[/{id}]`).

**Tester** : `python -m pytest tests/features/source_logs`.

**Doc** : [docs/technical/source_logs.md](../../../docs/technical/source_logs.md). Suivre [AGENTS.md](../../../AGENTS.md).
**Attention** : ne jamais modifier `criticite_source` d'un log existant.
