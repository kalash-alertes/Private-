"""Connexion (`/connexion`) et déconnexion (`POST /deconnexion`).

Seules routes de l'interface accessibles sans session (avec /health et /static). Le cookie de session :
- `HttpOnly` : aucun script de la page ne peut le lire (un script injecté ne peut pas voler la session) ;
- `SameSite=Lax` : il n'accompagne pas un formulaire envoyé depuis un autre site (CSRF) ;
- `Secure` si SESSION_COOKIE_IS_SECURE=true (application servie en HTTPS).
La page dit seulement « identifiant ou mot de passe incorrect » : elle ne révèle pas si un compte existe.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from backend.core.database import get_database_session
from backend.core.settings import get_application_settings
from backend.features.user_accounts import service as user_accounts_service
from backend.features.user_accounts.authentication_dependencies import SESSION_COOKIE_NAME
from backend.features.user_accounts.service import SignInRefusedError
from web_interface.application_layout import APPLICATION_NAME
from web_interface.authentication import (
    is_safe_redirect_target,
    read_client_ip_address,
    reject_cross_site_form_submission,
)
from web_interface.template_rendering import render_page

sign_in_page_router = APIRouter()

DatabaseSession = Annotated[Session, Depends(get_database_session)]
SIGN_IN_PAGE_HEADERS = {"Cache-Control": "no-store"}


@sign_in_page_router.get("/connexion", response_class=HTMLResponse)
def show_sign_in_page(request: Request, database_session: DatabaseSession, suivant: str | None = None):
    """Formulaire de connexion ; un utilisateur déjà connecté est renvoyé vers la page demandée."""
    if user_accounts_service.read_signed_in_user(database_session, request.cookies.get(SESSION_COOKIE_NAME)):
        return RedirectResponse(suivant if is_safe_redirect_target(suivant) else "/", status_code=303)
    return _render_sign_in_page(request, suivant)


@sign_in_page_router.post("/connexion")
def sign_in_from_form(
    request: Request,
    database_session: DatabaseSession,
    nom_utilisateur: Annotated[str, Form(max_length=255)] = "",
    mot_de_passe: Annotated[str, Form(max_length=1024)] = "",
    suivant: Annotated[str, Form(max_length=2048)] = "",
):
    """Ouvre une session et redirige vers la page demandée, ou réaffiche le formulaire avec l'erreur (401)."""
    reject_cross_site_form_submission(request)
    try:
        sign_in_result = user_accounts_service.sign_in(
            database_session, nom_utilisateur, mot_de_passe, read_client_ip_address(request)
        )
    except SignInRefusedError as refused_error:
        return _render_sign_in_page(
            request, suivant, error_message=refused_error.message, typed_user_name=nom_utilisateur, status_code=401
        )
    response = RedirectResponse(suivant if is_safe_redirect_target(suivant) else "/", status_code=303)
    settings = get_application_settings()
    response.set_cookie(
        SESSION_COOKIE_NAME,
        sign_in_result.session_token,
        max_age=int(settings.user_session_duration_hours * 3600),
        httponly=True,
        samesite="lax",
        secure=settings.session_cookie_is_secure,
        path="/",
    )
    return response


@sign_in_page_router.post("/deconnexion")
def sign_out_from_form(request: Request, database_session: DatabaseSession) -> RedirectResponse:
    """Ferme la session en base (le jeton ne vaut plus rien même s'il a été copié) et efface le cookie."""
    reject_cross_site_form_submission(request)
    user_accounts_service.sign_out(
        database_session, request.cookies.get(SESSION_COOKIE_NAME), read_client_ip_address(request)
    )
    response = RedirectResponse("/connexion", status_code=303)
    response.delete_cookie(SESSION_COOKIE_NAME, path="/")
    return response


def _render_sign_in_page(
    request: Request,
    redirect_target: str | None,
    error_message: str | None = None,
    typed_user_name: str = "",
    status_code: int = 200,
) -> HTMLResponse:
    response = render_page(
        request,
        "sign_in.html",
        {
            "application_name": APPLICATION_NAME,
            "redirect_target": redirect_target if is_safe_redirect_target(redirect_target) else "",
            "error_message": error_message,
            # L'identifiant saisi est réaffiché (échappé par Jinja) ; le mot de passe, jamais.
            "typed_user_name": typed_user_name[:64],
        },
        status_code=status_code,
    )
    response.headers.update(SIGN_IN_PAGE_HEADERS)
    return response
