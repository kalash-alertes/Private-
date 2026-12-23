"""Rapport de fin de traitement sur un ou plusieurs incidents (explain_project.md, section 11).

Règles :
- seuls les incidents traités (résolus ou clôturés) entrent dans un rapport : avant, le contenu peut encore changer ;
- le rapport ne contient que des données enregistrées (faits, étapes cochées, conclusion de l'analyste, journal d'audit).
  Ce qui manque est signalé comme manquant, jamais complété ;
- PROVISOIRE : il est généré à la demande et n'est pas archivé. Rouvrir puis modifier un incident change donc le rapport.
"""

from collections.abc import Iterable
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.orm import Session

from backend.core.domain_errors import BusinessRuleViolationError
from backend.core.pagination import MAXIMUM_PAGE_SIZE, PaginationParameters
from backend.features.audit_journal import service as audit_journal_service
from backend.features.audit_journal.schemas import AuditEventListFilters, AuditEventRead
from backend.features.incidents.incident_playbook_progress import fetch_incident_playbook
from backend.features.incidents.incident_response_checklist import fetch_incident_response_checklist
from backend.features.incidents.models import IncidentStatus
from backend.features.incidents.schemas import IncidentReportEntryRead, IncidentReportRead
from backend.features.incidents.service import fetch_incident_detail
from backend.features.source_logs import service as source_logs_service

# Garde-fou : chaque incident coûte plusieurs requêtes, et un document plus long ne serait plus lisible.
MAXIMUM_INCIDENT_COUNT_PER_REPORT = 50


def build_incident_report(database_session: Session, incident_ids: Iterable[UUID]) -> IncidentReportRead:
    """Construit le rapport (un identifiant répété ne compte qu'une fois).

    Lève ResourceNotFoundError (incident absent), BusinessRuleViolationError (aucun incident, trop d'incidents, ou un
    incident encore ouvert).
    """
    unique_incident_ids = set(incident_ids)
    if not unique_incident_ids:
        raise BusinessRuleViolationError("Choisissez au moins un incident traité pour créer un rapport.")
    if len(unique_incident_ids) > MAXIMUM_INCIDENT_COUNT_PER_REPORT:
        raise BusinessRuleViolationError(
            f"Un rapport contient au plus {MAXIMUM_INCIDENT_COUNT_PER_REPORT} incidents : réduisez la sélection."
        )
    entries = sorted(
        (_build_report_entry(database_session, incident_id) for incident_id in unique_incident_ids),
        key=lambda entry: entry.incident.numero_reference,
    )
    durations = [entry.duree_traitement_minutes for entry in entries if entry.duree_traitement_minutes is not None]
    return IncidentReportRead(
        genere_le=datetime.now(UTC),
        incidents=entries,
        nombre_faux_positifs=sum(entry.incident.faux_positif for entry in entries),
        nombre_delais_depasses=sum(entry.incident.delai_depasse is True for entry in entries),
        duree_moyenne_traitement_minutes=sum(durations) / len(durations) if durations else None,
    )


def _build_report_entry(database_session: Session, incident_id: UUID) -> IncidentReportEntryRead:
    incident = fetch_incident_detail(database_session, incident_id)
    if incident.est_ouvert:
        raise BusinessRuleViolationError(
            f"{incident.reference} est encore en cours : passez-le à « Résolu » ou « Clôturé » avant de créer un rapport."
        )
    chronology = _fetch_full_chronology(database_session, incident_id)
    return IncidentReportEntryRead(
        incident=incident,
        evenement=source_logs_service.describe_source_log_events(database_session, [incident.log_id])[incident.log_id],
        prise_en_charge_le=_find_handling_start(chronology),
        duree_traitement_minutes=(
            (incident.traite_le - incident.created_at).total_seconds() / 60 if incident.traite_le else None
        ),
        playbook=fetch_incident_playbook(database_session, incident_id).playbook,
        checklist=fetch_incident_response_checklist(database_session, incident_id),
        chronologie=chronology,
    )


def _fetch_full_chronology(database_session: Session, incident_id: UUID) -> list[AuditEventRead]:
    """Tous les événements de l'incident, du plus ancien au plus récent (le journal les donne dans l'ordre inverse)."""
    filters = AuditEventListFilters(type_ressource="incident", identifiant_ressource=str(incident_id))
    audit_events: list[AuditEventRead] = []
    while True:
        audit_events_page = audit_journal_service.list_audit_events(
            database_session, filters, PaginationParameters(limit=MAXIMUM_PAGE_SIZE, offset=len(audit_events))
        )
        audit_events.extend(audit_events_page.items)
        if not audit_events_page.items or len(audit_events) >= audit_events_page.total:
            return audit_events[::-1]


def _find_handling_start(chronology: list[AuditEventRead]) -> datetime | None:
    for audit_event in chronology:
        details = audit_event.details or {}
        if details.get("champ") == "statut" and details.get("apres") != IncidentStatus.NEW.value:
            return audit_event.date_evenement
    return None
