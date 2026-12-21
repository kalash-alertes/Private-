"""Point d'entrée de l'API FastAPI.

Pour brancher une nouvelle fonctionnalité : créer son `router.py`, puis l'ajouter avec `application.include_router(...)`
dans `create_application` ci-dessous.

L'API JSON est sous `/api` (documentation interactive : `/docs`). L'interface analyste est exécutée séparément
par `web_interface.main`.
"""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.core.database import get_database_session_factory
from backend.core.http_error_handlers import register_domain_error_handlers
from backend.core.settings import get_application_settings
from backend.features.ai_assistant.router import ai_assistant_router
from backend.features.audit_journal.router import audit_journal_router
from backend.features.dashboard.router import dashboard_router
from backend.features.import_runs.router import import_runs_router
from backend.features.incident_response_settings.router import incident_response_settings_router
from backend.features.incidents.automatic_escalation import run_automatic_escalation_periodically
from backend.features.incidents.router import incidents_router
from backend.features.log_collection import service as log_collection_service
from backend.features.log_collection.collection_scheduler import run_log_collection_periodically
from backend.features.log_collection.router import log_collection_router
from backend.features.raw_syslog_feed.router import raw_syslog_feed_router
from backend.features.playbooks import service as playbooks_service
from backend.features.playbooks.router import playbooks_router
from backend.features.source_logs.router import source_logs_router
from backend.features.user_accounts import service as user_accounts_service
from backend.features.user_accounts.authentication_dependencies import (
    require_administrator_api_caller,
    require_authenticated_api_caller,
)

API_PATH_PREFIX = "/api"


@contextlib.asynccontextmanager
async def run_background_tasks(_application: FastAPI) -> AsyncIterator[None]:
    """Démarre l'écoute syslog (mode réel) et les tâches périodiques activées (escalade, collecte des alertes) ;
    les arrête à l'extinction."""
    settings = get_application_settings()
    _create_initial_administrator_if_needed()
    _synchronize_playbook_files()
    log_collection_service.start_log_reception()
    background_tasks = []
    if settings.automatic_escalation_interval_seconds > 0:
        background_tasks.append(
            asyncio.create_task(
                run_automatic_escalation_periodically(
                    get_database_session_factory(), settings.automatic_escalation_interval_seconds
                )
            )
        )
    if settings.log_collection_interval_seconds > 0:
        background_tasks.append(
            asyncio.create_task(
                run_log_collection_periodically(get_database_session_factory(), settings.log_collection_interval_seconds)
            )
        )
    yield
    for background_task in background_tasks:
        background_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await background_task
    log_collection_service.stop_log_reception()


def _create_initial_administrator_if_needed() -> None:
    """Premier démarrage : crée l'administrateur INITIAL_ADMINISTRATOR_* du .env si aucun compte n'existe. Ne bloque
    jamais le démarrage ; le mot de passe n'est jamais journalisé (seul l'identifiant l'est)."""
    settings = get_application_settings()
    try:
        with get_database_session_factory()() as database_session:
            is_created = user_accounts_service.create_initial_administrator_if_no_user_exists(
                database_session,
                settings.initial_administrator_username,
                settings.initial_administrator_display_name,
                settings.initial_administrator_password,
            )
        if is_created:
            logging.getLogger(__name__).info(
                "Premier administrateur créé : %s.", settings.initial_administrator_username.strip().lower()
            )
    except Exception as creation_error:
        # Pas de logger.exception : la trace pourrait contenir les valeurs validées (dont le mot de passe).
        logging.getLogger(__name__).error(
            "Création du premier administrateur impossible (%s) : vérifier INITIAL_ADMINISTRATOR_* dans le .env.",
            type(creation_error).__name__,
        )


def _synchronize_playbook_files() -> None:
    """Enregistre en base les fichiers JSON de playbooks ajoutés ou modifiés hors de l'application. Ne bloque jamais
    le démarrage : un échec (base indisponible...) est journalisé ; le bouton « Synchroniser » permet de relancer."""
    try:
        with get_database_session_factory()() as database_session:
            report = playbooks_service.synchronize_playbooks_with_files(database_session)
        logging.getLogger(__name__).info(
            "Playbooks synchronisés avec leurs fichiers : %s créé(s), %s mis à jour, %s fichier(s) écrit(s), %s refusé(s).",
            len(report.created), len(report.updated), len(report.files_written), len(report.errors),
        )
    except Exception:
        logging.getLogger(__name__).exception("Synchronisation des fichiers de playbooks impossible au démarrage.")


def create_application() -> FastAPI:
    settings = get_application_settings()
    logging.basicConfig(level=settings.log_level)

    application = FastAPI(title="Intelligentsia SOC - Gestion des alertes et incidents", lifespan=run_background_tasks)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allowed_origins_list,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    register_domain_error_handlers(application)
    # Toute route de l'API exige une session ouverte (cookie) ou le jeton interne du frontend (en-tête X-Service-Interne) :
    # voir backend/features/user_accounts/authentication_dependencies.py. Seul /api/health reste ouvert.
    # Les routes de paramètres (/api/parametres/...) refusent en plus les sessions d'analyste, comme l'interface.
    # L'API JSON vit sous /api ; l'interface web est un processus séparé.
    for feature_router in [
        import_runs_router,
        source_logs_router,
        incidents_router,
        dashboard_router,
        log_collection_router,
        raw_syslog_feed_router,
        ai_assistant_router,
    ]:
        application.include_router(
            feature_router, prefix=API_PATH_PREFIX, dependencies=[Depends(require_authenticated_api_caller)]
        )
    for settings_router in [playbooks_router, incident_response_settings_router, audit_journal_router]:
        application.include_router(
            settings_router, prefix=API_PATH_PREFIX, dependencies=[Depends(require_administrator_api_caller)]
        )

    @application.get(f"{API_PATH_PREFIX}/health", tags=["system"])
    def report_application_health() -> dict[str, str]:
        """Indique que l'API répond (ne teste pas la base)."""
        return {"status": "ok"}

    return application


application = create_application()
