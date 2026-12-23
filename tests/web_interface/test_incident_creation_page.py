"""Création d'un incident en deux étapes : choix de l'alerte, puis formulaire prérempli. Données synthétiques."""

import re
from uuid import uuid4

from sqlalchemy import select

from backend.core.criticality import CriticalityLevel
from backend.core.pagination import PaginationParameters
from backend.features.audit_journal import service as audit_journal_service
from backend.features.audit_journal.schemas import AuditEventListFilters
from backend.features.import_runs import service as import_runs_service
from backend.features.incidents.models import Incident
from backend.features.playbooks import service as playbooks_service
from backend.features.source_logs import service as source_logs_service
from tests.conftest import TEST_ADMINISTRATOR
from tests.synthetic_data import (
    build_synthetic_new_source_log,
    build_synthetic_playbook_request,
    store_synthetic_source_log,
)


def store_described_source_log(database_session, event_title="Échec VPN synthétique", identifier_suffix="decrit"):
    """Log dont les données d'origine nomment l'événement (`logdesc`), comme les vrais logs FortiGate."""
    import_run = import_runs_service.start_import_run(database_session)
    new_log = build_synthetic_new_source_log(import_run.id, identifier_suffix)
    new_log = new_log.model_copy(update={"donnees_brutes": {"logdesc": event_title, "srcip": "192.0.2.10"}})
    log_id = source_logs_service.store_source_log_if_new(database_session, new_log).source_log_id
    database_session.rollback()
    return log_id


def test_alert_selection_filters_by_type_and_severity(web_client, database_session) -> None:
    store_synthetic_source_log(database_session, "a", event_type="type_vpn")
    store_synthetic_source_log(
        database_session, "b", criticite_source=CriticalityLevel.MEDIUM, event_type="type_systeme"
    )
    database_session.rollback()

    all_alerts = web_client.get("/incidents/nouveau").text
    one_type = web_client.get("/incidents/nouveau?type_alerte=type_vpn&criticite=").text
    one_severity = web_client.get("/incidents/nouveau?criticite=moyenne").text

    assert all_alerts.count("aria-label=\"Choisir l'alerte") == 2
    assert one_type.count("Choisir l'alerte type_vpn") == 1 and "Choisir l'alerte type_systeme" not in one_type
    assert "Choisir l'alerte type_systeme" in one_severity and "Choisir l'alerte type_vpn" not in one_severity


def test_form_is_prefilled_from_the_alert(web_client, database_session) -> None:
    playbook = playbooks_service.create_playbook(database_session, build_synthetic_playbook_request())
    log_id = store_described_source_log(database_session)

    form_page = web_client.get(f"/incidents/nouveau?alerte={log_id}")

    assert form_page.status_code == 200
    assert 'name="titre" value="Échec VPN synthétique"' in form_page.text and "192.0.2.10" in form_page.text
    assert re.search(rf'<option value="synthetique_intrusion" selected>[^<]*{playbook.nom}', form_page.text)
    assert '<option value="critique" selected>' in form_page.text
    assert f'<option value="{TEST_ADMINISTRATOR.nom_utilisateur}" >Moi (Admin Test)' in form_page.text


def test_chosen_values_are_saved_and_the_author_is_audited(web_client, database_session) -> None:
    log_id = store_described_source_log(database_session)

    response = web_client.post(
        "/incidents",
        data={
            "log_id": str(log_id), "titre": "Titre choisi", "categorie": "synthetique_intrusion",
            "criticite_actuelle": "faible", "assigne_a": "analyste.synthetique",
        },
    )

    assert response.status_code == 303
    incident = database_session.scalars(select(Incident)).one()
    assert (incident.titre, incident.criticite_actuelle, incident.assigne_a) == (
        "Titre choisi", "faible", "analyste.synthetique",
    )
    source_log = source_logs_service.fetch_source_log_metadata(database_session, log_id)
    assert source_log.criticite_source == CriticalityLevel.CRITICAL
    creation_event = audit_journal_service.list_audit_events(
        database_session, AuditEventListFilters(identifiant_ressource=str(incident.id)), PaginationParameters()
    ).items[0]
    assert creation_event.acteur == TEST_ADMINISTRATOR.nom_utilisateur


def test_very_long_event_message_is_shortened_as_title(web_client, database_session) -> None:
    log_id = store_described_source_log(database_session, event_title="x" * 400)

    assert web_client.post("/incidents", data={"log_id": str(log_id)}).status_code == 303
    assert database_session.scalars(select(Incident)).one().titre == "x" * 255


def test_alert_with_an_incident_leads_to_that_incident(web_client, database_session) -> None:
    log_id = store_described_source_log(database_session)
    incident_url = web_client.post("/incidents", data={"log_id": str(log_id)}).headers["location"].split("?")[0]

    form_response = web_client.get(f"/incidents/nouveau?alerte={log_id}")
    second_creation = web_client.post("/incidents", data={"log_id": str(log_id)})

    for response in (form_response, second_creation):
        assert response.status_code == 303
        assert response.headers["location"] == f"{incident_url}?notice=incident_deja_existant"
    assert f'href="{incident_url}">Voir l\'incident' in web_client.get("/incidents/nouveau").text


def test_refused_creation_keeps_what_was_typed(web_client, database_session) -> None:
    log_id = store_described_source_log(database_session)

    response = web_client.post(
        "/incidents", data={"log_id": str(log_id), "titre": "Ma saisie", "criticite_actuelle": "inconnue"}
    )

    assert response.status_code == 422
    assert "Données invalides" in response.text and 'value="Ma saisie"' in response.text


def test_unknown_alert_is_a_404(web_client) -> None:
    assert web_client.get(f"/incidents/nouveau?alerte={uuid4()}").status_code == 404
