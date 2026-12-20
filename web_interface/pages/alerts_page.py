"""Page « Alertes » (`/alertes`) : logs importés de FortiAnalyzer (tous niveaux), avec leur incident éventuel.

Les cinq niveaux source sont rangés dans trois cases (ALERT_SEVERITY_GROUP_LEVELS) : Critique = critique + haute,
Moyenne = moyenne, Faible = faible + information. Le niveau source n'est jamais modifié, il reste affiché.

Une alerte sans incident est « à traiter » : un bouton crée l'incident (formulaire vers `POST /incidents`).

Deux fragments HTML servent la page sans la recharger (static/js/alerts_page.js) :
- `/alertes/groupe` : le contenu d'une seule rubrique (tableau + pagination), pour changer de page dans un type ;
- `/alertes/{id}/apercu` : le log original d'une alerte, affiché dans le panneau latéral droit.
Sans JavaScript, les mêmes liens mènent à la page complète (`/alertes?groupe=...`, `/alertes/{id}`).
"""

from dataclasses import dataclass
from typing import Annotated
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from backend.core.criticality import CriticalityLevel, is_at_least_as_severe
from backend.core.database import get_database_session
from backend.core.pagination import PaginatedResponse, PaginationParameters
from backend.core.settings import get_application_settings
from backend.features.dashboard import service as dashboard_service
from backend.features.incidents import service as incidents_service
from backend.features.source_logs import service as source_logs_service
from backend.features.source_logs.schemas import SourceLogListFilters, SourceLogMetadataRead
from web_interface.alert_charts_svg import AlertSeverityCounts, build_alert_chart_svgs
from web_interface import backend_gateway
from web_interface.application_layout import build_application_layout_context
from web_interface.page_number_navigation import RequestedPageNumber, compute_page_offset
from web_interface.template_rendering import page_templates, render_page

alerts_page_router = APIRouter()

ALERTS_PER_PAGE = 25
ALERT_SEVERITY_GROUP_LEVELS = {
    "critique": (CriticalityLevel.CRITICAL, CriticalityLevel.HIGH),
    "moyenne": (CriticalityLevel.MEDIUM,),
    "faible": (CriticalityLevel.LOW, CriticalityLevel.INFORMATION),
}


@dataclass(frozen=True)
class AlertTypeGroup:
    """Rubrique dépliable et liens de pagination conservant son type et le filtre courant."""

    type: str
    page: PaginatedResponse[SourceLogMetadataRead]
    query: str


def build_alert_type_group(
    database_session: Session, alert_type: str, criticite: CriticalityLevel | None, offset: int
) -> AlertTypeGroup:
    """Page `offset` des alertes d'un type (filtre de sévérité compris) et filtres à garder dans ses liens."""
    return AlertTypeGroup(
        type=alert_type,
        page=source_logs_service.list_source_logs(
            database_session,
            SourceLogListFilters(criticite_source=criticite, type=alert_type),
            PaginationParameters(limit=ALERTS_PER_PAGE, offset=offset),
        ),
        query=urlencode({"groupe": alert_type, **({"criticite": criticite.value} if criticite else {})}),
    )


def build_alert_rows_context(database_session: Session, alert_ids: list[UUID]) -> dict:
    """Incident éventuel et description lisible de l'événement pour chaque alerte affichée."""
    return {
        "incident_id_by_alert_id": incidents_service.fetch_incident_ids_by_log_ids(database_session, alert_ids),
        "event_description_by_alert_id": source_logs_service.describe_source_log_events(database_session, alert_ids),
    }


@alerts_page_router.get("/alertes", response_class=HTMLResponse)
def show_alerts_page(
    request: Request,
    database_session: Annotated[Session, Depends(get_database_session)],
    criticite: CriticalityLevel | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    page: RequestedPageNumber = None,
    groupe: Annotated[str | None, Query(min_length=1, max_length=255)] = None,
) -> HTMLResponse:
    """Liste des types dépliables, avec pagination indépendante des alertes de chaque type."""
    requested_offset = compute_page_offset(page, offset, ALERTS_PER_PAGE)
    type_counts = sorted(
        source_logs_service.count_source_logs_by_type(database_session, criticite),
        key=lambda type_count: (-type_count.total, type_count.type),
    )
    alert_groups = [
        build_alert_type_group(
            database_session, type_count.type, criticite, requested_offset if groupe == type_count.type else 0
        )
        for type_count in type_counts
    ]
    displayed_alert_ids = [alert.id for group in alert_groups for alert in group.page.items]
    source_alert_counts = {
        criticality: source_logs_service.list_source_logs(
            database_session,
            SourceLogListFilters(criticite_source=criticality),
            PaginationParameters(limit=1),
        ).total
        for criticality in CriticalityLevel
    }
    severity_counts = AlertSeverityCounts(
        critical=sum(source_alert_counts[level] for level in ALERT_SEVERITY_GROUP_LEVELS["critique"]),
        medium=sum(source_alert_counts[level] for level in ALERT_SEVERITY_GROUP_LEVELS["moyenne"]),
        low=sum(source_alert_counts[level] for level in ALERT_SEVERITY_GROUP_LEVELS["faible"]),
    )
    settings = get_application_settings()
    # Les compteurs de réception vivent dans le processus backend (qui écoute le syslog), pas dans ce conteneur.
    reception_statistics = backend_gateway.read_raw_syslog_statistics()
    charts_show_received_logs = not settings.app_is_in_demo
    chart_counts = severity_counts
    if charts_show_received_logs:
        received_counts = {level: 0 for level in CriticalityLevel}
        for distribution in reception_statistics.repartition_par_niveau:
            if distribution.criticite_source is not None:
                received_counts[distribution.criticite_source] += distribution.nombre
        chart_counts = AlertSeverityCounts(
            critical=sum(received_counts[level] for level in ALERT_SEVERITY_GROUP_LEVELS["critique"]),
            medium=sum(received_counts[level] for level in ALERT_SEVERITY_GROUP_LEVELS["moyenne"]),
            low=sum(received_counts[level] for level in ALERT_SEVERITY_GROUP_LEVELS["faible"]),
        )
    dashboard = dashboard_service.build_dashboard(database_session, activity_day_count=1)
    # Seuil de collecte : la case Faible indique « non collectées » quand faible et information sont écartés
    # (défaut `moyenne`), pour qu'un 0 ne soit pas pris pour une panne.
    minimum_collected_criticality = CriticalityLevel(get_application_settings().log_collection_minimum_criticality)
    return render_page(
        request,
        "alerts.html",
        {
            **build_application_layout_context(
                database_session,
                "alertes",
                "Alertes",
                "Déroulez un type pour consulter ses alertes et créer un incident si nécessaire.",
            ),
            "alert_groups": alert_groups,
            "filtered_alert_total": sum(type_count.total for type_count in type_counts),
            "expanded_group": groupe,
            **build_alert_rows_context(database_session, displayed_alert_ids),
            "selected_criticality": criticite,
            "severity_counts": chart_counts,
            "charts_show_received_logs": charts_show_received_logs,
            "reception_is_listening": reception_statistics.est_a_l_ecoute,
            "unclassified_received_count": (
                reception_statistics.nb_messages_lisibles - chart_counts.total
                if charts_show_received_logs else 0
            ),
            "minimum_collected_criticality": minimum_collected_criticality,
            "is_low_case_collected": is_at_least_as_severe(CriticalityLevel.LOW, minimum_collected_criticality),
            "alert_charts": build_alert_chart_svgs(chart_counts, "logs reçus" if charts_show_received_logs else "alertes"),
            "alert_counts": {
                "total": dashboard.nombre_alertes,
                "critiques": severity_counts.critical,
                "a_traiter": dashboard.nombre_alertes_a_traiter,
                "traitees": dashboard.nombre_alertes - dashboard.nombre_alertes_a_traiter,
            },
        },
    )


# Déclarée avant `/alertes/{source_log_id}` : sinon « groupe » serait lu comme un identifiant de log (422).
@alerts_page_router.get("/alertes/groupe", response_class=HTMLResponse)
def show_alert_type_group_fragment(
    request: Request,
    database_session: Annotated[Session, Depends(get_database_session)],
    groupe: Annotated[str, Query(min_length=1, max_length=255)],
    criticite: CriticalityLevel | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    page: RequestedPageNumber = None,
) -> HTMLResponse:
    """Fragment : contenu d'une seule rubrique (tableau + pagination), pour changer de page sans recharger la liste."""
    alert_group = build_alert_type_group(
        database_session, groupe, criticite, compute_page_offset(page, offset, ALERTS_PER_PAGE)
    )
    return page_templates.TemplateResponse(
        request=request,
        name="partials/alert_type_group_body.html",
        context={
            "group": alert_group,
            **build_alert_rows_context(database_session, [alert.id for alert in alert_group.page.items]),
        },
    )


@alerts_page_router.get("/alertes/{source_log_id}/apercu", response_class=HTMLResponse)
def show_alert_source_log_preview_fragment(
    request: Request,
    source_log_id: UUID,
    database_session: Annotated[Session, Depends(get_database_session)],
) -> HTMLResponse:
    """Fragment du panneau latéral : log original d'une alerte ; lève ResourceNotFoundError si absent."""
    source_log = source_logs_service.fetch_source_log_detail(database_session, source_log_id)
    return page_templates.TemplateResponse(
        request=request,
        name="partials/alert_source_log_preview.html",
        context={
            "source_log": source_log,
            "event_description": source_logs_service.describe_source_log_events(
                database_session, [source_log_id]
            ).get(source_log_id),
            "incident_id": incidents_service.fetch_incident_ids_by_log_ids(
                database_session, [source_log_id]
            ).get(source_log_id),
        },
    )


@alerts_page_router.get("/alertes/{source_log_id}", response_class=HTMLResponse)
def show_alert_source_log_page(
    request: Request,
    source_log_id: UUID,
    database_session: Annotated[Session, Depends(get_database_session)],
) -> HTMLResponse:
    """Affiche les données originales conservées du log d'une alerte ; lève ResourceNotFoundError si absent."""
    source_log = source_logs_service.fetch_source_log_detail(database_session, source_log_id)
    return render_page(
        request,
        "alert_source_log.html",
        {
            **build_application_layout_context(
                database_session,
                "alertes",
                "Log original de l'alerte",
                "Les champs d'origine conservés lors de la collecte, sans modification de la criticité source.",
            ),
            "source_log": source_log,
            "incident_id": incidents_service.fetch_incident_ids_by_log_ids(
                database_session, [source_log_id]
            ).get(source_log_id),
        },
    )
