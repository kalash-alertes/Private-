"""Application FastAPI du frontend, exécutée dans son propre conteneur."""

import logging

from fastapi import FastAPI

from backend.core.http_error_handlers import register_domain_error_handlers
from backend.core.settings import get_application_settings
from web_interface.web_interface_registration import register_web_interface

API_PATH_PREFIX = "/api"


def create_frontend_application() -> FastAPI:
    """Crée le serveur des pages HTML ; les routes JSON restent sur le conteneur backend."""
    settings = get_application_settings()
    logging.basicConfig(level=settings.log_level)
    application = FastAPI(
        title="Intelligentsia SOC - Interface des analystes",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @application.get("/health", include_in_schema=False)
    def report_frontend_health() -> dict[str, str]:
        """Indique que le processus frontend répond, sans interroger le backend ni PostgreSQL."""
        return {"status": "ok", "service": "frontend"}

    register_domain_error_handlers(application)
    register_web_interface(application, API_PATH_PREFIX)
    return application


application = create_frontend_application()
