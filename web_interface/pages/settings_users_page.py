"""Paramètres > Utilisateurs (`/parametres/utilisateurs`) : créer, supprimer un compte, changer un mot de passe.

RÉSERVÉ AUX ADMINISTRATEURS : chaque route dépend de `require_administrator` (un analyste reçoit 403, même en
appelant l'adresse ou en envoyant le formulaire lui-même). Les règles (dernier administrateur, son propre compte,
sessions fermées au changement de mot de passe) sont dans backend/features/user_accounts/service.py.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from backend.core.database import get_database_session
from backend.core.domain_errors import BusinessRuleViolationError, DomainError
from backend.features.user_accounts import service as user_accounts_service
from backend.features.user_accounts.authentication_dependencies import SESSION_COOKIE_NAME
from backend.features.user_accounts.models import UserRole
from backend.features.user_accounts.schemas import (
    MAXIMUM_PASSWORD_LENGTH,
    MINIMUM_PASSWORD_LENGTH,
    SignedInUser,
    UserAccountCreate,
    UserPasswordChange,
)
from web_interface.application_layout import build_application_layout_context
from web_interface.authentication import read_client_ip_address, require_administrator
from web_interface.template_rendering import render_page

settings_users_page_router = APIRouter()

DatabaseSession = Annotated[Session, Depends(get_database_session)]
SignedInAdministrator = Annotated[SignedInUser, Depends(require_administrator)]

# Messages français par champ : les messages de Pydantic sont en anglais et techniques.
ACCOUNT_FIELD_ERROR_MESSAGES = {
    "nom_utilisateur": "Identifiant : 3 à 64 caractères, lettres minuscules, chiffres, point, tiret ou tiret bas.",
    "nom_affiche": "Nom affiché : obligatoire (128 caractères au plus).",
    "role": "Rôle : administrateur ou analyste.",
    "mot_de_passe": (
        f"Mot de passe : {MINIMUM_PASSWORD_LENGTH} à {MAXIMUM_PASSWORD_LENGTH} caractères "
        "(une phrase de passe est plus sûre et plus facile à retenir)."
    ),
}


@settings_users_page_router.get("/parametres/utilisateurs", response_class=HTMLResponse)
def show_users_settings_page(
    request: Request, database_session: DatabaseSession, administrator: SignedInAdministrator, notice: str | None = None
) -> HTMLResponse:
    """Liste des comptes, formulaire de création et actions par compte."""
    return _render_users_settings_page(request, database_session, administrator, notice_key=notice)


@settings_users_page_router.post("/parametres/utilisateurs")
def create_user_account_from_form(
    request: Request,
    database_session: DatabaseSession,
    administrator: SignedInAdministrator,
    nom_utilisateur: Annotated[str, Form(max_length=255)] = "",
    nom_affiche: Annotated[str, Form(max_length=255)] = "",
    role: Annotated[str, Form(max_length=32)] = UserRole.ANALYST.value,
    mot_de_passe: Annotated[str, Form(max_length=1024)] = "",
    confirmation_mot_de_passe: Annotated[str, Form(max_length=1024)] = "",
):
    try:
        _check_password_confirmation(mot_de_passe, confirmation_mot_de_passe)
        user_accounts_service.create_user_account(
            database_session,
            UserAccountCreate(
                nom_utilisateur=nom_utilisateur, nom_affiche=nom_affiche, role=role, mot_de_passe=mot_de_passe
            ),
            administrator,
            read_client_ip_address(request),
        )
    except (DomainError, ValidationError) as action_error:
        database_session.rollback()
        return _render_users_settings_page(
            request,
            database_session,
            administrator,
            error_message=_describe_account_form_error(action_error),
            typed_values={"nom_utilisateur": nom_utilisateur[:64], "nom_affiche": nom_affiche[:128], "role": role},
            status_code=422,
        )
    return RedirectResponse("/parametres/utilisateurs?notice=utilisateur_cree", status_code=303)


@settings_users_page_router.post("/parametres/utilisateurs/{user_id}/mot-de-passe")
def change_user_password_from_form(
    request: Request,
    user_id: UUID,
    database_session: DatabaseSession,
    administrator: SignedInAdministrator,
    mot_de_passe: Annotated[str, Form(max_length=1024)] = "",
    confirmation_mot_de_passe: Annotated[str, Form(max_length=1024)] = "",
):
    try:
        _check_password_confirmation(mot_de_passe, confirmation_mot_de_passe)
        user_accounts_service.change_user_password(
            database_session,
            user_id,
            UserPasswordChange(mot_de_passe=mot_de_passe),
            administrator,
            request.cookies.get(SESSION_COOKIE_NAME),
            read_client_ip_address(request),
        )
    except (DomainError, ValidationError) as action_error:
        database_session.rollback()
        return _render_users_settings_page(
            request,
            database_session,
            administrator,
            error_message=_describe_account_form_error(action_error),
            status_code=422,
        )
    return RedirectResponse("/parametres/utilisateurs?notice=mot_de_passe_modifie", status_code=303)


@settings_users_page_router.post("/parametres/utilisateurs/{user_id}/suppression")
def delete_user_account_from_form(
    request: Request, user_id: UUID, database_session: DatabaseSession, administrator: SignedInAdministrator
):
    try:
        user_accounts_service.delete_user_account(
            database_session, user_id, administrator, read_client_ip_address(request)
        )
    except DomainError as action_error:
        database_session.rollback()
        return _render_users_settings_page(
            request, database_session, administrator, error_message=action_error.message, status_code=422
        )
    return RedirectResponse("/parametres/utilisateurs?notice=utilisateur_supprime", status_code=303)


def _check_password_confirmation(password: str, password_confirmation: str) -> None:
    if password != password_confirmation:
        raise BusinessRuleViolationError("Les deux mots de passe saisis ne sont pas identiques.")


def _describe_account_form_error(action_error: Exception) -> str:
    """Message lisible, sans jamais recopier la valeur saisie (le mot de passe ne doit apparaître nulle part)."""
    if isinstance(action_error, DomainError):
        return action_error.message
    invalid_fields = {
        str(validation_error["loc"][0])
        for validation_error in action_error.errors(include_url=False, include_input=False, include_context=False)
        if validation_error["loc"]
    }
    return " ".join(
        message for field_name, message in ACCOUNT_FIELD_ERROR_MESSAGES.items() if field_name in invalid_fields
    ) or "Données invalides."


def _render_users_settings_page(
    request: Request,
    database_session: Session,
    administrator: SignedInUser,
    notice_key: str | None = None,
    error_message: str | None = None,
    typed_values: dict[str, str] | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    response = render_page(
        request,
        "settings_users.html",
        {
            **build_application_layout_context(
                database_session,
                "parametres",
                "Paramètres",
                "Utilisateurs : comptes d'accès à l'application (administrateurs et analystes).",
                notice_key=notice_key,
                error_message=error_message,
            ),
            "active_settings_section": "utilisateurs",
            "user_accounts": user_accounts_service.list_user_accounts(database_session),
            "signed_in_user_id": administrator.id,
            "user_roles": [UserRole.ANALYST, UserRole.ADMINISTRATOR],
            "typed_values": typed_values or {"nom_utilisateur": "", "nom_affiche": "", "role": UserRole.ANALYST.value},
            "minimum_password_length": MINIMUM_PASSWORD_LENGTH,
            "maximum_password_length": MAXIMUM_PASSWORD_LENGTH,
        },
        status_code=status_code,
    )
    response.headers["Cache-Control"] = "no-store"
    return response
