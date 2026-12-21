"""Appels HTTP du frontend vers l'API du backend pour les données propres au processus backend."""

from typing import Any

import httpx
from fastapi import HTTPException

from backend.core.settings import get_application_settings
from backend.features.log_collection.schemas import LogCollectionConfigurationRead, LogCollectionResultRead
from backend.features.raw_syslog_feed.schemas import (
    RawSyslogFeedFilters,
    RawSyslogFeedRead,
    RawSyslogFeedStatisticsRead,
)
from backend.features.user_accounts.authentication_dependencies import (
    INTERNAL_SERVICE_HEADER_NAME,
    read_internal_service_token,
)

BACKEND_REQUEST_TIMEOUT_SECONDS = 10.0


def read_collection_configuration() -> LogCollectionConfigurationRead:
    """Retourne l'état de collecte du backend, y compris l'écoute syslog et ses compteurs."""
    response = _request_backend("GET", "/collecte/configuration")
    return LogCollectionConfigurationRead.model_validate(response.json())


def read_raw_syslog_feed(filters: RawSyslogFeedFilters) -> RawSyslogFeedRead:
    """Retourne le flux brut conservé en mémoire par le backend."""
    response = _request_backend(
        "GET",
        "/logs-bruts",
        params=filters.model_dump(mode="json", exclude_none=True),
    )
    return RawSyslogFeedRead.model_validate(response.json())


def read_raw_syslog_statistics() -> RawSyslogFeedStatisticsRead:
    """Retourne les compteurs de réception syslog par niveau, tenus en mémoire par le backend qui écoute."""
    response = _request_backend("GET", "/logs-bruts/statistiques")
    return RawSyslogFeedStatisticsRead.model_validate(response.json())


def run_log_collection() -> LogCollectionResultRead:
    """Demande au backend d'exécuter une collecte immédiate."""
    response = _request_backend("POST", "/collecte")
    return LogCollectionResultRead.model_validate(response.json())


def _request_backend(method: str, path: str, **request_arguments: Any) -> httpx.Response:
    """Exécute une requête interne et rend les indisponibilités backend explicites dans l'interface."""
    backend_url = get_application_settings().backend_api_url.rstrip("/")
    try:
        # L'API exige une session ou le jeton interne : le frontend s'identifie comme service (pas comme l'utilisateur).
        internal_service_headers = {INTERNAL_SERVICE_HEADER_NAME: read_internal_service_token()}
        with httpx.Client(timeout=BACKEND_REQUEST_TIMEOUT_SECONDS, headers=internal_service_headers) as client:
            response = client.request(method, f"{backend_url}{path}", **request_arguments)
            response.raise_for_status()
            return response
    except httpx.RequestError as request_error:
        raise HTTPException(
            status_code=502,
            detail="L'interface ne peut pas joindre l'API du backend.",
        ) from request_error
    except httpx.HTTPStatusError as status_error:
        raise HTTPException(
            status_code=502,
            detail=f"L'API du backend a refusé la requête ({status_error.response.status_code}).",
        ) from status_error
