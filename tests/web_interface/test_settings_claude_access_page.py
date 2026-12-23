"""Page Paramètres > Accès à Claude : boutons, demandes JSON et résultat relu par le script."""

from datetime import UTC, datetime, timedelta

from backend.features.ai_assistant import repository
from backend.features.ai_assistant.models import AiConnectionRequest, AiMessageStatus

PAGE_URL = "/parametres/acces-claude"


def start_fake_worker(database_session, can_synchronize_token: bool = True) -> None:
    now = datetime.now(UTC)
    repository.save_service_state(
        database_session, now, True, "modele-test", can_synchronize_token, now + timedelta(hours=2) if can_synchronize_token else None
    )
    database_session.commit()


def test_page_shows_test_custom_message_and_synchronization(web_client, database_session) -> None:
    start_fake_worker(database_session)
    page = web_client.get(PAGE_URL).text

    assert "Lancer le test" in page and "Message personnalisé" in page and "Expire le" in page
    assert "Service en marche" in page
    assert "disabled" not in page.split('id="claude-synchronize-button"')[1].split(">")[0]


def test_synchronize_button_is_disabled_with_a_fixed_token(web_client, database_session) -> None:
    start_fake_worker(database_session, can_synchronize_token=False)
    page = web_client.get(PAGE_URL).text

    assert "disabled" in page.split('id="claude-synchronize-button"')[1].split(">")[0]
    assert web_client.post(f"{PAGE_URL}/synchronisation", json={}).status_code == 422


def test_custom_message_is_stored_and_its_result_is_read(web_client, database_session) -> None:
    start_fake_worker(database_session)
    created = web_client.post(f"{PAGE_URL}/test", json={"message": "Bonjour Claude"})
    assert created.status_code == 202 and created.json()["statut"] == "en_attente"
    assert web_client.post(f"{PAGE_URL}/test", json={}).status_code == 409

    stored = database_session.query(AiConnectionRequest).one()
    assert stored.message == "Bonjour Claude" and stored.demande_par
    stored.statut, stored.reponse = AiMessageStatus.DONE.value, "<b>Bonjour</b>"
    stored.debut_traitement = stored.fin_traitement = datetime.now(UTC)
    database_session.commit()

    result = web_client.get(f"{PAGE_URL}/demandes/{created.json()['id']}").json()
    assert result["statut"] == "termine" and result["reponse"] == "<b>Bonjour</b>" and result["expiration_cle_affichee"]


def test_invalid_requests_are_explained(web_client, database_session) -> None:
    assert "arrêté" in web_client.post(f"{PAGE_URL}/test", json={}).json()["detail"]
    start_fake_worker(database_session)
    for message in ("   ", "a" * 1001):
        assert web_client.post(f"{PAGE_URL}/test", json={"message": message}).status_code == 422
    assert web_client.get(f"{PAGE_URL}/demandes/00000000-0000-4000-8000-000000000000").status_code == 404
