"""Paramètres > Accès à Claude (`/parametres/acces-claude`) : tester Claude et recopier sa clé tout de suite.

RÉSERVÉ AUX ADMINISTRATEURS (routeur dans ADMINISTRATOR_PAGE_ROUTERS). La page ne parle jamais à Claude : elle dépose
une demande que le worker IA traite, et le script `static/js/claude_access_page.js` relit le résultat (JSON).
"""

from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from backend.core.database import get_database_session
from backend.core.domain_errors import DomainError
from backend.core.http_error_handlers import find_http_status_code_for_domain_error
from backend.features.ai_assistant import claude_connection_service
from backend.features.ai_assistant.schemas import (
    MAXIMUM_CONNECTION_TEST_MESSAGE_LENGTH,
    AiConnectionRequestRead,
    ConnectionTestCreate,
)
from backend.features.user_accounts.schemas import SignedInUser
from web_interface.application_layout import build_application_layout_context
from web_interface.authentication import require_administrator
from web_interface.display_formatting import format_datetime_for_display
from web_interface.template_rendering import render_page

settings_claude_access_page_router = APIRouter()

DatabaseSession = Annotated[Session, Depends(get_database_session)]
SignedInAdministrator = Annotated[SignedInUser, Depends(require_administrator)]


@settings_claude_access_page_router.get("/parametres/acces-claude", response_class=HTMLResponse)
def show_claude_access_page(request: Request, database_session: DatabaseSession) -> HTMLResponse:
    """État de la connexion, test, message personnalisé et copie de la clé."""
    return render_page(
        request,
        "settings_claude_access.html",
        {
            **build_application_layout_context(database_session, "parametres", "Paramètres", "Accès à Claude"),
            "active_settings_section": "acces_claude",
            "claude_access": claude_connection_service.read_claude_access_state(database_session),
            "maximum_message_length": MAXIMUM_CONNECTION_TEST_MESSAGE_LENGTH,
        },
    )


@settings_claude_access_page_router.post("/parametres/acces-claude/test")
def start_connection_test(
    database_session: DatabaseSession,
    administrator: SignedInAdministrator,
    message: Annotated[str | None, Body(embed=True)] = None,
) -> JSONResponse:
    """Demande un test. Sans `message` : petite question par défaut. 202 + demande, ou {detail} avec 409 / 422."""
    try:
        test_to_create = ConnectionTestCreate(message=message)
    except ValidationError:
        return JSONResponse(
            {"detail": f"Message vide ou trop long ({MAXIMUM_CONNECTION_TEST_MESSAGE_LENGTH} caractères au plus)."},
            status_code=422,
        )
    return _build_request_response(
        lambda: claude_connection_service.request_connection_test(
            database_session, test_to_create, administrator.nom_utilisateur
        ),
        status_code=202,
    )


@settings_claude_access_page_router.post("/parametres/acces-claude/synchronisation")
def start_token_synchronization(database_session: DatabaseSession, administrator: SignedInAdministrator) -> JSONResponse:
    """Demande la copie immédiate de la clé. 202 + demande, ou {detail} avec 409 / 422."""
    return _build_request_response(
        lambda: claude_connection_service.request_token_synchronization(database_session, administrator.nom_utilisateur),
        status_code=202,
    )


@settings_claude_access_page_router.get("/parametres/acces-claude/demandes/{request_id}")
def read_connection_request(request_id: UUID, database_session: DatabaseSession) -> JSONResponse:
    """Avancement d'une demande ; une fois terminée, son résultat et la date d'expiration de la clé."""
    return _build_request_response(
        lambda: claude_connection_service.read_connection_request(database_session, request_id),
        status_code=200,
        read_token_expiration=lambda: claude_connection_service.read_claude_access_state(database_session).expiration_cle,
    )


def _build_request_response(
    run_service_call: Callable[[], AiConnectionRequestRead], status_code: int, read_token_expiration: Callable | None = None
) -> JSONResponse:
    try:
        connection_request = run_service_call()
    except DomainError as domain_error:
        return JSONResponse(
            {"detail": domain_error.message}, status_code=find_http_status_code_for_domain_error(domain_error)
        )
    content = connection_request.model_dump(mode="json")
    if read_token_expiration is not None:
        token_expiration = read_token_expiration()
        content["expiration_cle_affichee"] = format_datetime_for_display(token_expiration) if token_expiration else None
    return JSONResponse(content, status_code=status_code)
