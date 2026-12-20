# Tests

## Lancer

```powershell
python -m pytest            # tests SQLite ; les tests PostgreSQL sont ignorés (« skipped ») sans base de test
python -m pytest -rs        # affiche la raison des tests ignorés
```

## Deux niveaux

| Niveau | Dossier | Base | Ce qui est validé |
|---|---|---|---|
| Unitaires / fonctionnels | `tests/` (hors `postgresql_integration`) | SQLite temporaire, **vraies migrations Alembic** | règles métier, routes, contraintes CHECK/UNIQUE/FK, idempotence séquentielle |
| Intégration PostgreSQL | `tests/postgresql_integration/` | PostgreSQL réel | types natifs (UUID, JSONB, TIMESTAMPTZ), migrations aller-retour, contraintes, **concurrence** (verrous, ON CONFLICT, UNIQUE) |

Un test SQLite réussi **n'est pas** une validation PostgreSQL : SQLite ignore `SELECT ... FOR UPDATE`, sérialise toutes
les écritures et ne conserve pas les fuseaux horaires.

## Interface web

`tests/web_interface/` (fixture `web_client` : pages à la racine, redirections non suivies pour vérifier les 303).
`api_client` appelle l'API sous `/api` (`base_url` du client de test). Avec SQLite, terminer la transaction de la
session du test (`database_session.rollback()`) avant d'appeler une page qui écrit, sinon « database is locked ».
Les nouvelles fonctionnalités (playbooks, délais/escalade, journal d'audit, tableau de bord) et la migration 0003 sur
des données existantes sont couvertes ; l'escalade concurrente sur PostgreSQL n'a pas encore de test dédié.

## Activer les tests PostgreSQL

La base est **vidée** par les tests : utiliser une base dédiée dont le nom contient `test` (garde-fou dans `conftest.py`).

```powershell
docker compose up -d database
docker compose exec database createdb -U soc soc_incidents_test
$env:TEST_POSTGRESQL_DATABASE_URL = "postgresql+psycopg://soc:change_me_locally@localhost:5432/soc_incidents_test"
python -m pytest tests/postgresql_integration -rs
```

(Adapter utilisateur / mot de passe aux valeurs de votre `.env`.)

**Docker installé dans WSL** : préfixer les commandes Docker par `wsl --cd /mnt/c/Users/saoul/folder/Intelligentsia_SOC`.
WSL arrête sa machine virtuelle (et donc Docker et PostgreSQL) dès qu'aucune commande `wsl` n'est active : garder une
session ouverte, par exemple en lançant la base au premier plan dans un terminal dédié
(`wsl --cd /mnt/c/Users/saoul/folder/Intelligentsia_SOC docker compose up database`). Le port 5432 est joignable depuis
Windows via `127.0.0.1`.

**Lancer les tests dans l'image Docker** (sur ce poste, la politique Windows « Application Control » bloque une DLL
de SQLAlchemy dans le Python Windows). Le code est copié en mémoire dans le conteneur : lire le dossier monté depuis
`C:` est trop lent depuis WSL (plus de 15 min, contre 26 s ainsi) :

```bash
tar cf - --exclude=__pycache__ backend web_interface db tests scripts alembic.ini pytest.ini \
  | wsl docker run -i --rm --tmpfs /work:exec,size=300m intelligentsia_soc-application \
    sh -c 'cd /work && tar xf - && python -m pytest -q -p no:cacheprovider --basetemp=/work/pt'
```

**Rôles de l'assistant IA** : `test_ai_assistant_database_roles.py` change le mot de passe des rôles `soc_ia_lecteur`
et `soc_ia_redacteur`, puis les désactive. Un rôle vaut pour tout le serveur PostgreSQL : si la base de test est sur le
même serveur que l'application, lancer ensuite `docker compose restart backend ia_worker` (mots de passe du `.env`).

L'assistant IA ne lance jamais Claude Code en test : `tests/features/ai_assistant/ai_assistant_test_helpers.py` fournit
`FakeClaudeCodeClient`, qui rejoue une session scriptée (texte, recherches, plafond de tours, panne). Sans PostgreSQL,
les signaux n'existent pas : le flux et le worker retombent sur leur relecture périodique.

## Dernière validation PostgreSQL

2026-12-20 : PostgreSQL 16 — 11/11 tests d'intégration réussis : droits réels des rôles de l'assistant IA (lecture
des seules vues `ia_lecture`, aucune écriture) et signaux `ia_nouvelle_question`, `ia_fragment`, `ia_reponse_terminee`
envoyés à la validation seulement. Suite complète dans l'image : 278 réussis, 13 ignorés (PostgreSQL et navigateur).

2026-10-28 : PostgreSQL 16 (image `postgres:16-alpine`, Docker dans WSL) — 7/7 tests d'intégration réussis, 5 exécutions
consécutives ; migrations `0001` → `0002` appliquées sur la base principale ; parcours API complet (création d'incident,
doublon 409, réévaluation, clôture, réouverture) vérifié sur PostgreSQL avec des données synthétiques ensuite supprimées.

## Données synthétiques

`tests/synthetic_data.py` fabrique des logs **inventés** (identifiants préfixés `SYNTHETIQUE-`). Ils ne reflètent pas le
format FortiAnalyzer et ne prouvent pas qu'une collecte réelle fonctionne.

## Détails techniques

- `tests/conftest.py` corrige la gestion des transactions du pilote `sqlite3` (recette SQLAlchemy) pour que les SAVEPOINT
  fonctionnent comme sur PostgreSQL, et active les clés étrangères.
- Le client HTTP de test remplace la dépendance `get_database_session` par une session sur la base de test.
