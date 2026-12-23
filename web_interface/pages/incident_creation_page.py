"""Création d'un incident (`/incidents/nouveau`), en deux étapes sur la même adresse.

1. Sans `?alerte=` : choisir l'alerte d'origine (types en onglets, filtre de sévérité, liste paginée).
2. Avec `?alerte=<id>` : vérifier le formulaire prérempli, puis créer (`POST /incidents`).

Les boutons « Créer l'incident » de la page Alertes mènent directement à l'étape 2. Une alerte qui a déjà un incident
renvoie vers cet incident au lieu d'afficher une erreur.
"""

from typing import Annotated, Any
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from backend.core.criticality import CriticalityLevel
from backend.core.database import get_database_session
from backend.core.domain_errors import DomainError
from backend.core.pagination import MAXIMUM_PAGE_SIZE, PaginationParameters
from backend.features.incidents import service as incidents_service
from backend.features.incidents.schemas import IncidentCreationRequest
from backend.features.playbooks import service as playbooks_service
from backend.features.playbooks.schemas import PlaybookListFilters
from backend.features.source_logs import service as source_logs_service
from backend.features.source_logs.schemas import SourceLogListFilters
from backend.features.user_accounts import service as user_accounts_service
from backend.features.user_accounts.schemas import SignedInUser
from web_interface.application_layout import build_application_layout_context
from web_interface.authentication import require_signed_in_user
from web_interface.form_values import convert_blank_to_none, describe_action_error
from web_interface.page_number_navigation import RequestedPageNumber, compute_page_offset
from web_interface.template_rendering import render_page

incident_creation_page_router = APIRouter()

DatabaseSession = Annotated[Session, Depends(get_database_session)]
CurrentUser = Annotated[SignedInUser, Depends(require_signed_in_user)]

ALERTS_PER_PAGE = 15


@incident_creation_page_router.get("/incidents/nouveau", response_class=HTMLResponse)
def show_incident_creation_page(
    request: Request,
    database_session: DatabaseSession,
    signed_in_user: CurrentUser,
    alerte: UUID | None = None,
    type_alerte: Annotated[str | None, Query(max_length=255)] = None,
    criticite: str | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    page: RequestedPageNumber = None,
):
    """Étape 1 (choisir une alerte) ou, si `alerte` est donnée, étape 2 (vérifier et créer)."""
    if alerte is None:
        # « Toutes les sévérités » envoie `criticite=` (vide) ; une valeur inconnue est ignorée de la même façon.
        criticality = CriticalityLevel(criticite) if criticite in set(CriticalityLevel) else None
        return render_alert_selection_page(
            request,
            database_session,
            convert_blank_to_none(type_alerte),
            criticality,
            compute_page_offset(page, offset, ALERTS_PER_PAGE),
        )
    existing_incident_redirection = _redirect_to_existing_incident(database_session, alerte)
    if existing_incident_redirection is not None:
        return existing_incident_redirection
    return render_incident_form_page(request, database_session, signed_in_user, alerte)


@incident_creation_page_router.post("/incidents", response_class=HTMLResponse)
def create_incident_from_form(
    request: Request,
    database_session: DatabaseSession,
    signed_in_user: CurrentUser,
    log_id: Annotated[str, Form()],
    titre: Annotated[str, Form()] = "",
    categorie: Annotated[str, Form()] = "",
    criticite_actuelle: Annotated[str, Form()] = "",
    assigne_a: Annotated[str, Form()] = "",
):
    """Crée l'incident puis ouvre sa fiche ; en cas de refus, réaffiche le formulaire avec le motif et la saisie."""
    try:
        creation_request = IncidentCreationRequest(
            log_id=log_id,
            titre=convert_blank_to_none(titre),
            categorie=convert_blank_to_none(categorie),
            criticite_actuelle=convert_blank_to_none(criticite_actuelle),
            assigne_a=convert_blank_to_none(assigne_a),
        )
        incident = incidents_service.create_incident_from_source_log(
            database_session, creation_request, acteur=signed_in_user.nom_utilisateur
        )
    except (DomainError, ValidationError) as creation_error:
        database_session.rollback()
        return _render_refused_creation(
            request,
            database_session,
            signed_in_user,
            log_id,
            {"titre": titre, "categorie": categorie, "criticite_actuelle": criticite_actuelle, "assigne_a": assigne_a},
            describe_action_error(creation_error),
        )
    return RedirectResponse(f"/incidents/{incident.id}?notice=incident_cree", status_code=303)


def render_alert_selection_page(
    request: Request,
    database_session: Session,
    alert_type: str | None = None,
    criticality: CriticalityLevel | None = None,
    offset: int = 0,
    error_message: str | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    """Étape 1 : alertes les plus récentes d'abord. Celles qui ont déjà un incident restent visibles, avec son lien."""
    type_counts = sorted(
        source_logs_service.count_source_logs_by_type(database_session, criticality),
        key=lambda type_count: (-type_count.total, type_count.type),
    )
    alerts_page = source_logs_service.list_source_logs(
        database_session,
        SourceLogListFilters(criticite_source=criticality, type=alert_type),
        PaginationParameters(limit=ALERTS_PER_PAGE, offset=offset),
    )
    alert_ids = [alert.id for alert in alerts_page.items]
    severity_filter = {"criticite": criticality.value} if criticality else {}
    type_filter = {"type_alerte": alert_type} if alert_type else {}
    return render_page(
        request,
        "incident_alert_selection.html",
        {
            **build_application_layout_context(
                database_session,
                "incidents",
                "Nouvel incident",
                "Étape 1 sur 2 : choisissez l'alerte à traiter.",
                error_message=error_message,
            ),
            "alerts_page": alerts_page,
            "type_tabs": [
                {
                    "label": label,
                    "total": total,
                    "url": "/incidents/nouveau?" + urlencode({**tab_filter, **severity_filter}),
                    "is_active": tab_filter == type_filter,
                }
                for label, total, tab_filter in [
                    ("Toutes", sum(type_count.total for type_count in type_counts), {}),
                    *((count.type, count.total, {"type_alerte": count.type}) for count in type_counts),
                ]
            ],
            "selected_type": alert_type,
            "selected_criticality": criticality,
            "filter_query": urlencode({**type_filter, **severity_filter}),
            "incident_id_by_alert_id": incidents_service.fetch_incident_ids_by_log_ids(database_session, alert_ids),
            "event_description_by_alert_id": source_logs_service.describe_source_log_events(
                database_session, alert_ids
            ),
        },
        status_code=status_code,
    )


def render_incident_form_page(
    request: Request,
    database_session: Session,
    signed_in_user: SignedInUser,
    alert_id: UUID,
    entered_values: dict[str, str] | None = None,
    error_message: str | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    """Étape 2 : formulaire prérempli depuis l'alerte, ou avec la saisie refusée. Lève ResourceNotFoundError (404)."""
    alert = source_logs_service.fetch_source_log_metadata(database_session, alert_id)
    form_values = {
        "titre": incidents_service.suggest_incident_title(database_session, alert),
        "categorie": alert.type,
        "criticite_actuelle": alert.criticite_source.value,
        "assigne_a": "",
    }
    # Un champ laissé vide reprend la valeur proposée (comme le ferait le service).
    form_values.update({name: value for name, value in (entered_values or {}).items() if value.strip()})
    return render_page(
        request,
        "incident_creation_form.html",
        {
            **build_application_layout_context(
                database_session,
                "incidents",
                "Nouvel incident",
                "Étape 2 sur 2 : vérifiez, corrigez si besoin, puis créez.",
                error_message=error_message,
            ),
            "alert": alert,
            "event_description": source_logs_service.describe_source_log_events(database_session, [alert_id])[alert_id],
            "form_values": form_values,
            "category_options": _list_category_options(database_session, alert.type, form_values["categorie"]),
            "assignee_options": _list_assignee_options(database_session, signed_in_user),
        },
        status_code=status_code,
    )


def _list_category_options(database_session: Session, alert_type: str, selected_category: str) -> list[dict[str, Any]]:
    """Catégories proposées : celle de l'alerte d'abord, puis celles des playbooks.

    Une liste, et non une saisie libre : le playbook est retrouvé par égalité exacte de la catégorie, une faute de
    frappe donnait donc un incident sans plan de réponse.
    """
    playbooks = playbooks_service.list_playbooks(
        database_session, PlaybookListFilters(), PaginationParameters(limit=MAXIMUM_PAGE_SIZE)
    ).items
    playbook_name_by_category = {playbook.categorie: playbook.nom for playbook in playbooks if playbook.categorie}
    # dict.fromkeys : sans doublon, en gardant l'ordre. `selected_category` couvre une valeur envoyée hors liste.
    categories = dict.fromkeys([alert_type, selected_category, *playbook_name_by_category])
    return [
        {
            "category": category,
            "playbook_name": playbook_name_by_category.get(category),
            "is_alert_type": category == alert_type,
        }
        for category in categories
    ]


def _list_assignee_options(database_session: Session, signed_in_user: SignedInUser) -> list[dict[str, str]]:
    """Comptes de l'application, l'utilisateur connecté en premier. Valeur : l'identifiant, unique et stable."""
    other_accounts = [
        account
        for account in user_accounts_service.list_user_accounts(database_session)
        if account.nom_utilisateur != signed_in_user.nom_utilisateur
    ]
    return [
        {"value": signed_in_user.nom_utilisateur, "label": f"Moi ({signed_in_user.nom_affiche})"},
        *({"value": account.nom_utilisateur, "label": account.nom_affiche} for account in other_accounts),
    ]


def _redirect_to_existing_incident(database_session: Session, alert_id: UUID) -> RedirectResponse | None:
    incident_id = incidents_service.fetch_incident_ids_by_log_ids(database_session, [alert_id]).get(alert_id)
    if incident_id is None:
        return None
    return RedirectResponse(f"/incidents/{incident_id}?notice=incident_deja_existant", status_code=303)


def _render_refused_creation(
    request: Request,
    database_session: Session,
    signed_in_user: SignedInUser,
    submitted_alert_id: str,
    entered_values: dict[str, str],
    error_message: str,
):
    """Alerte déjà traitée → son incident ; alerte inconnue → étape 1 ; sinon étape 2 avec la saisie conservée."""
    try:
        alert_id = UUID(submitted_alert_id)
        source_logs_service.fetch_source_log_metadata(database_session, alert_id)
    except (ValueError, DomainError):
        return render_alert_selection_page(request, database_session, error_message=error_message, status_code=422)
    return _redirect_to_existing_incident(database_session, alert_id) or render_incident_form_page(
        request, database_session, signed_in_user, alert_id, entered_values, error_message, status_code=422
    )
