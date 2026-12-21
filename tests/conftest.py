"""Fixtures communes : base SQLite temporaire migrée par Alembic, sessions et client HTTP de test.

Ces tests valident la logique sur SQLite. Ils ne valident PAS le comportement PostgreSQL (verrous, concurrence réelle,
types natifs) : voir `tests/postgresql_integration/`.
"""

import contextlib
from collections.abc import Iterator
from pathlib import Path
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from backend.core.database import get_database_session
from backend.core.settings import get_application_settings
from backend.features.ai_assistant.ai_assistant_settings import get_ai_assistant_settings
from backend.features.log_collection import service as log_collection_service
from backend.features.raw_syslog_feed import service as raw_syslog_feed_service
from backend.features.user_accounts.authentication_dependencies import require_authenticated_api_caller
from backend.features.user_accounts.models import UserRole
from backend.features.user_accounts.schemas import SignedInUser
from backend.main import application
from web_interface import backend_gateway
from web_interface.authentication import require_signed_in_user
from web_interface.main import application as frontend_application

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Utilisateur des clients de test `web_client` et `api_client` : la connexion y est court-circuitée pour tester les
# pages elles-mêmes. La vraie authentification est testée avec `unauthenticated_web_client` (aucun court-circuit).
TEST_ADMINISTRATOR = SignedInUser(
    id=UUID("00000000-0000-4000-8000-000000000001"),
    nom_utilisateur="admin.test",
    nom_affiche="Admin Test",
    role=UserRole.ADMINISTRATOR,
)


def make_sqlite_transactions_reliable(sqlite_engine: Engine) -> None:
    """Corrige la gestion des transactions du pilote Python sqlite3 (recette officielle SQLAlchemy).

    Par défaut, le pilote ouvre les transactions lui-même et casse les SAVEPOINT utilisés par les services ;
    on lui retire ce rôle et SQLAlchemy émet BEGIN explicitement. Active aussi les clés étrangères.
    """

    @event.listens_for(sqlite_engine, "connect")
    def disable_driver_transaction_handling(dbapi_connection, _connection_record) -> None:
        dbapi_connection.isolation_level = None
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    @event.listens_for(sqlite_engine, "begin")
    def emit_explicit_begin(connection) -> None:
        connection.exec_driver_sql("BEGIN")


# Valeurs imposées à TOUS les tests, quel que soit le .env du poste : pas de tâche de fond, mode démonstration
# (jamais d'appel réseau vers un vrai FortiAnalyzer). Les variables d'environnement priment sur le fichier .env.
SETTINGS_FORCED_FOR_TESTS = {
    "AUTOMATIC_ESCALATION_INTERVAL_SECONDS": "0",
    "LOG_COLLECTION_INTERVAL_SECONDS": "0",
    "APP_IS_IN_DEMO": "true",
    # Seuil par défaut du code (niveaux moyenne, haute, critique), quel que soit le .env du poste.
    "LOG_COLLECTION_MINIMUM_CRITICALITY": "moyenne",
    # Assistant IA : jamais de vraie clé ni d'appel à Anthropic ; SQLite n'a pas le schéma ia_lecture (tables de base).
    "CLAUDE_CODE_OAUTH_TOKEN": "",
    "AI_READONLY_VIEWS_SCHEMA": "",
    "AI_ASSISTANT_MODEL": "claude-opus-5-5",
    "AI_ASSISTANT_EFFORT": "medium",
    "AI_ASSISTANT_QUESTIONS_PER_HOUR_PER_USER": "30",
    "AI_ASSISTANT_DAILY_TOKEN_BUDGET": "3000000",
    "AI_ASSISTANT_MAXIMUM_QUESTION_LENGTH": "4000",
    "AI_ASSISTANT_MAXIMUM_QUESTIONS_PER_CONVERSATION": "20",
    "AI_ASSISTANT_MAXIMUM_SEARCH_ROUNDS": "8",
    "AI_ASSISTANT_CONCURRENT_ANSWERS": "3",
}


@pytest.fixture(autouse=True)
def isolate_tests_from_local_env_file(monkeypatch, tmp_path) -> Iterator[None]:
    """Neutralise le .env local pour les réglages qui changeraient le comportement des tests. Les fichiers JSON des
    playbooks sont écrits dans un dossier temporaire propre à chaque test, jamais dans db/playbooks du projet."""
    for setting_name, setting_value in SETTINGS_FORCED_FOR_TESTS.items():
        monkeypatch.setenv(setting_name, setting_value)
    monkeypatch.setenv("PLAYBOOK_FILES_DIRECTORY", str(tmp_path / "playbooks"))
    get_application_settings.cache_clear()
    get_ai_assistant_settings.cache_clear()
    yield
    get_application_settings.cache_clear()
    get_ai_assistant_settings.cache_clear()


@pytest.fixture
def migrated_sqlite_database_engine(tmp_path, monkeypatch) -> Iterator[Engine]:
    """Base SQLite temporaire créée en appliquant réellement les migrations Alembic."""
    database_url = f"sqlite:///{tmp_path / 'test.db'}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    get_application_settings.cache_clear()
    command.upgrade(Config(str(PROJECT_ROOT / "alembic.ini")), "head")
    # check_same_thread=False : le client de test exécute les routes dans un autre thread.
    sqlite_engine = create_engine(database_url, connect_args={"check_same_thread": False})
    make_sqlite_transactions_reliable(sqlite_engine)
    yield sqlite_engine
    sqlite_engine.dispose()
    get_application_settings.cache_clear()


@pytest.fixture
def database_session_factory(migrated_sqlite_database_engine) -> sessionmaker[Session]:
    # Mêmes réglages que la fabrique de l'application (backend/core/database.py).
    return sessionmaker(bind=migrated_sqlite_database_engine, expire_on_commit=False)


@pytest.fixture
def database_session(database_session_factory) -> Iterator[Session]:
    with database_session_factory() as session:
        yield session


@pytest.fixture
def api_client(database_session_factory) -> Iterator[TestClient]:
    """Client HTTP de l'API JSON (préfixe /api) ; chaque requête utilise une session sur la base SQLite de test."""

    def open_test_database_session() -> Iterator[Session]:
        with database_session_factory() as session:
            yield session

    application.dependency_overrides[get_database_session] = open_test_database_session
    application.dependency_overrides[require_authenticated_api_caller] = lambda: TEST_ADMINISTRATOR
    # httpx ajoute les chemins relatifs à base_url : `api_client.get("/incidents")` appelle /api/incidents.
    with TestClient(application, base_url="http://testserver/api") as client:
        yield client
    application.dependency_overrides.clear()


@pytest.fixture
def web_client(database_session_factory, monkeypatch) -> Iterator[TestClient]:
    """Client HTTP de l'interface web (pages HTML à la racine), sur la base SQLite de test, connecté en administrateur.

    Les redirections ne sont pas suivies automatiquement : les tests vérifient la redirection (303) puis la page.
    """
    with _open_web_client(database_session_factory, monkeypatch, signed_in_user=TEST_ADMINISTRATOR) as client:
        yield client


@pytest.fixture
def unauthenticated_web_client(database_session_factory, monkeypatch) -> Iterator[TestClient]:
    """Client de l'interface SANS court-circuit de connexion : sessions, rôles et redirections réels."""
    with _open_web_client(database_session_factory, monkeypatch, signed_in_user=None) as client:
        yield client


@contextlib.contextmanager
def _open_web_client(database_session_factory, monkeypatch, signed_in_user: SignedInUser | None):

    def open_test_database_session() -> Iterator[Session]:
        with database_session_factory() as session:
            yield session

    def read_collection_configuration():
        return log_collection_service.describe_collection_configuration(get_application_settings())

    def read_raw_syslog_feed(filters):
        return raw_syslog_feed_service.read_raw_syslog_feed(get_application_settings(), filters)

    def read_raw_syslog_statistics():
        return raw_syslog_feed_service.read_raw_syslog_statistics(get_application_settings())

    def run_log_collection():
        with database_session_factory() as database_session:
            return log_collection_service.collect_fortianalyzer_logs_from_configured_source(database_session)

    monkeypatch.setattr(backend_gateway, "read_collection_configuration", read_collection_configuration)
    monkeypatch.setattr(backend_gateway, "read_raw_syslog_feed", read_raw_syslog_feed)
    monkeypatch.setattr(backend_gateway, "read_raw_syslog_statistics", read_raw_syslog_statistics)
    monkeypatch.setattr(backend_gateway, "run_log_collection", run_log_collection)
    frontend_application.dependency_overrides[get_database_session] = open_test_database_session
    if signed_in_user is not None:

        def use_test_signed_in_user(request: Request) -> SignedInUser:
            request.state.signed_in_user = signed_in_user
            return signed_in_user

        frontend_application.dependency_overrides[require_signed_in_user] = use_test_signed_in_user
    with TestClient(frontend_application, follow_redirects=False) as client:
        yield client
    frontend_application.dependency_overrides.clear()
