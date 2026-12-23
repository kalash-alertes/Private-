"""Rapport d'incidents : contenu, ordre, refus, et conclusion rédigée par l'analyste. Données synthétiques."""

from uuid import uuid4

import pytest

from backend.core.domain_errors import BusinessRuleViolationError, ResourceConflictError, ResourceNotFoundError
from backend.features.incidents import incident_report
from backend.features.incidents import service as incidents_service
from backend.features.incidents.models import IncidentStatus
from backend.features.incidents.schemas import (
    IncidentConclusionChangeRequest,
    IncidentCreationRequest,
    IncidentFalsePositiveQualificationRequest,
    IncidentStatusChangeRequest,
)
from tests.synthetic_data import store_synthetic_source_log


def create_incident(database_session, identifier_suffix: str, *statuses: IncidentStatus):
    log_id = store_synthetic_source_log(database_session, identifier_suffix).source_log_id
    incident = incidents_service.create_incident_from_source_log(database_session, IncidentCreationRequest(log_id=log_id))
    for status in statuses:
        incidents_service.change_incident_status(
            database_session, incident.id, IncidentStatusChangeRequest(statut=status), "analyste.synthetique"
        )
    return incident


def test_report_gathers_the_recorded_facts_of_one_incident(database_session) -> None:
    incident = create_incident(database_session, "a")
    incidents_service.change_incident_conclusion(
        database_session, incident.id, IncidentConclusionChangeRequest(conclusion="  Conclusion synthétique.  ")
    )
    for status in (IncidentStatus.IN_PROGRESS, IncidentStatus.RESOLVED):
        incidents_service.change_incident_status(
            database_session, incident.id, IncidentStatusChangeRequest(statut=status), "analyste.synthetique"
        )

    entry = incident_report.build_incident_report(database_session, [incident.id]).incidents[0]

    assert entry.incident.conclusion == "Conclusion synthétique."
    assert entry.prise_en_charge_le is not None and entry.duree_traitement_minutes >= 0
    assert entry.playbook is None and len(entry.checklist) == 7
    status_authors = [event.acteur for event in entry.chronologie if (event.details or {}).get("champ") == "statut"]
    assert status_authors == ["analyste.synthetique"] * 2


def test_report_orders_incidents_by_reference_and_counts_them_once(database_session) -> None:
    first = create_incident(database_session, "a")
    incidents_service.change_incident_false_positive_qualification(
        database_session, first.id, IncidentFalsePositiveQualificationRequest(faux_positif=True, justification="Test")
    )
    incidents_service.change_incident_status(
        database_session, first.id, IncidentStatusChangeRequest(statut=IncidentStatus.CLOSED)
    )
    second = create_incident(database_session, "b", IncidentStatus.RESOLVED)

    report = incident_report.build_incident_report(database_session, [second.id, first.id, second.id])

    assert [entry.incident.id for entry in report.incidents] == [first.id, second.id]
    assert report.nombre_faux_positifs == 1 and report.duree_moyenne_traitement_minutes >= 0


def test_report_reads_a_chronology_longer_than_one_journal_page(database_session, monkeypatch) -> None:
    monkeypatch.setattr(incident_report, "MAXIMUM_PAGE_SIZE", 2)
    incident = create_incident(
        database_session, "a", IncidentStatus.IN_PROGRESS, IncidentStatus.ON_HOLD, IncidentStatus.IN_PROGRESS,
        IncidentStatus.RESOLVED,
    )

    entry = incident_report.build_incident_report(database_session, [incident.id]).incidents[0]

    assert len({event.id for event in entry.chronologie}) == 5


def test_report_is_refused_when_it_would_be_incomplete(database_session, monkeypatch) -> None:
    handled = create_incident(database_session, "a", IncidentStatus.RESOLVED)
    still_open = create_incident(database_session, "b", IncidentStatus.IN_PROGRESS)

    with pytest.raises(BusinessRuleViolationError, match="au moins un"):
        incident_report.build_incident_report(database_session, [])
    with pytest.raises(BusinessRuleViolationError, match=f"{still_open.reference} est encore en cours"):
        incident_report.build_incident_report(database_session, [handled.id, still_open.id])
    with pytest.raises(ResourceNotFoundError):
        incident_report.build_incident_report(database_session, [uuid4()])
    monkeypatch.setattr(incident_report, "MAXIMUM_INCIDENT_COUNT_PER_REPORT", 1)
    with pytest.raises(BusinessRuleViolationError, match="au plus 1"):
        incident_report.build_incident_report(database_session, [handled.id, still_open.id])


def test_conclusion_is_locked_once_the_incident_is_closed(database_session) -> None:
    incident = create_incident(database_session, "a", IncidentStatus.CLOSED)

    with pytest.raises(ResourceConflictError):
        incidents_service.change_incident_conclusion(
            database_session, incident.id, IncidentConclusionChangeRequest(conclusion="Trop tard")
        )


def test_report_and_conclusion_routes(api_client, database_session) -> None:
    incident = create_incident(database_session, "a", IncidentStatus.RESOLVED)
    database_session.rollback()

    saved = api_client.put(f"/incidents/{incident.id}/conclusion", json={"conclusion": "Terminé."})
    report = api_client.get(f"/incidents/rapport?incident={incident.id}")

    assert saved.status_code == 200 and report.status_code == 200
    assert report.json()["incidents"][0]["incident"]["conclusion"] == "Terminé."
    assert api_client.get("/incidents/rapport").status_code == 422
