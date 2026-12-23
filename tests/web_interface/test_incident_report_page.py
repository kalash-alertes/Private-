"""Rapport d'incidents dans l'interface : accès depuis la fiche et la liste, contenu affiché. Données synthétiques."""

from sqlalchemy import select

from backend.features.incidents.models import Incident
from tests.conftest import TEST_ADMINISTRATOR
from tests.web_interface.test_incident_creation_page import store_described_source_log


def create_incidents(web_client, database_session, count: int) -> list[str]:
    for index in range(count):
        log_id = store_described_source_log(database_session, f"Événement synthétique {index}", str(index))
        web_client.post("/incidents", data={"log_id": str(log_id)})
    incident_ids = [
        str(incident_id)
        for incident_id in database_session.scalars(select(Incident.id).order_by(Incident.numero_reference))
    ]
    database_session.rollback()
    return incident_ids


def test_one_incident_report_from_its_page(web_client, database_session) -> None:
    [incident_id] = create_incidents(web_client, database_session, 1)
    report_link = f'href="/incidents/rapport?incident={incident_id}"'
    assert report_link not in web_client.get(f"/incidents/{incident_id}").text

    saved = web_client.post(f"/incidents/{incident_id}/conclusion", data={"conclusion": "Bloqué <b>au pare-feu</b>"})
    web_client.post(f"/incidents/{incident_id}/statut", data={"statut": "resolu"})
    report_page = web_client.get(f"/incidents/rapport?incident={incident_id}")

    assert saved.headers["location"].endswith("notice=conclusion_enregistree")
    assert report_link in web_client.get(f"/incidents/{incident_id}").text
    assert report_page.status_code == 200
    assert "<title>Rapport d&#39;incident INC-000001 |" in report_page.text
    assert "Événement synthétique 0" in report_page.text and "192.0.2.10" in report_page.text
    assert "Bloqué &lt;b&gt;au pare-feu&lt;/b&gt;" in report_page.text
    assert "Statut : Nouveau → Résolu" in report_page.text
    assert f"<td>{TEST_ADMINISTRATOR.nom_utilisateur}</td>" in report_page.text


def test_several_handled_incidents_are_selected_in_the_list(web_client, database_session) -> None:
    incident_ids = create_incidents(web_client, database_session, 3)
    for incident_id in incident_ids[:2]:
        web_client.post(f"/incidents/{incident_id}/statut", data={"statut": "cloture"})

    handled_list = web_client.get("/incidents?vue=traites").text
    report_page = web_client.get("/incidents/rapport", params={"incident": incident_ids[:2]})

    assert handled_list.count("data-report-incident") == 2 and "data-report-incident" not in web_client.get("/incidents").text
    assert "Synthèse" in report_page.text and "Rapport sur 2 incidents" in report_page.text
    assert report_page.text.count("Aucune conclusion n&#39;a été rédigée") + report_page.text.count("Aucune conclusion n'a été rédigée") == 2


def test_report_refusals_explain_why(web_client, database_session) -> None:
    [incident_id] = create_incidents(web_client, database_session, 1)

    empty_selection = web_client.get("/incidents/rapport")
    open_incident = web_client.get(f"/incidents/rapport?incident={incident_id}")

    assert empty_selection.status_code == 422 and "au moins un incident" in empty_selection.text
    assert open_incident.status_code == 422 and "encore en cours" in open_incident.text


def test_steps_and_changes_are_signed_by_the_connected_user(web_client, database_session) -> None:
    [incident_id] = create_incidents(web_client, database_session, 1)
    web_client.post(f"/incidents/{incident_id}/criticite", data={"criticite_actuelle": "faible"})

    incident_page = web_client.get(f"/incidents/{incident_id}").text

    assert "Sévérité : Critique → Faible" in incident_page
    assert f"· {TEST_ADMINISTRATOR.nom_utilisateur}</small>" in incident_page
