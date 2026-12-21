"""Onglet Assistant IA : page, conversations propres à chaque compte, envoi d'une question, flux de la réponse (SSE)."""

import json
import re
from uuid import UUID

from fastapi import Request

from backend.features.ai_assistant import repository
from backend.features.ai_assistant.models import AiMessage, AiMessageStatus
from backend.features.user_accounts.models import UserRole
from backend.features.user_accounts.schemas import SignedInUser
from web_interface.authentication import require_signed_in_user
from web_interface.main import application as frontend_application

OTHER_ANALYST = SignedInUser(
    id=UUID("00000000-0000-4000-8000-000000000002"), nom_utilisateur="autre.analyste", nom_affiche="Autre", role=UserRole.ANALYST
)


def sign_in_as_other_analyst() -> None:
    """Les requêtes suivantes du client de test sont faites par un autre compte (analyste)."""

    def use_other_analyst(request: Request) -> SignedInUser:
        request.state.signed_in_user = OTHER_ANALYST
        return OTHER_ANALYST

    frontend_application.dependency_overrides[require_signed_in_user] = use_other_analyst


def read_server_sent_events(response_text: str) -> list[tuple[str, dict]]:
    events = []
    for block in response_text.split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line and not line.startswith(":"))
        if "event" in lines:
            events.append((lines["event"], json.loads(lines["data"])))
    return events


def test_page_has_strict_content_security_policy_and_sets_no_identity_cookie(web_client) -> None:
    response = web_client.get("/ia")

    assert response.status_code == 200
    assert "Assistant IA" in response.text and "ai_assistant_page.js" in response.text
    # L'identité vient de la session : plus de cookie propre à l'assistant.
    assert "soc_ia_utilisateur" not in response.cookies
    assert "connect-src 'self'" in response.headers["content-security-policy"]
    assert "img-src 'self' data:" in response.headers["content-security-policy"]
    # Sans worker actif, l'analyste le voit tout de suite, en langage simple (pas de nom de conteneur).
    assert "momentanément indisponible" in response.text and "ia_worker" not in response.text


def test_question_is_stored_and_answer_streamed_until_finished(web_client, database_session) -> None:
    web_client.get("/ia")
    created = web_client.post("/ia/questions", json={"question": "Combien d'échecs VPN ?", "identifiant_utilisateur": "pirate-0001"})
    assert created.status_code == 201
    answer_message_id = UUID(created.json()["reponse_message_id"])

    # Le worker est simulé : un fragment de texte puis la fin de la réponse.
    repository.add_fragment(database_session, answer_message_id, "texte", "Aucun échec trouvé.")
    answer = database_session.get(AiMessage, answer_message_id)
    answer.statut = AiMessageStatus.DONE.value
    answer.contenu = "Aucun échec trouvé."
    answer.fin_traitement = answer.created_at
    database_session.commit()

    stream = web_client.get(f"/ia/reponses/{answer_message_id}/flux")
    events = read_server_sent_events(stream.text)
    assert stream.headers["content-type"].startswith("text/event-stream")
    assert [event_name for event_name, _ in events] == ["fragment", "fin"]
    assert events[0][1]["contenu"] == "Aucun échec trouvé."
    assert events[1][1]["statut"] == "termine"

    # La conversation apparaît dans la page, et pas pour un autre compte.
    conversation_id = created.json()["conversation_id"]
    assert "Combien d&#39;échecs VPN ?" in web_client.get(f"/ia?conversation={conversation_id}").text
    sign_in_as_other_analyst()
    other_browser_page = web_client.get(f"/ia?conversation={conversation_id}")
    assert "Combien d&#39;échecs VPN ?" not in other_browser_page.text
    assert web_client.get(f"/ia/reponses/{answer_message_id}/progression").status_code == 404


def test_second_question_while_answer_pending_returns_conflict(web_client) -> None:
    web_client.get("/ia")
    created = web_client.post("/ia/questions", json={"question": "Première"}).json()

    conflict = web_client.post("/ia/questions", json={"question": "Deuxième", "conversation_id": created["conversation_id"]})
    empty_question = web_client.post("/ia/questions", json={"question": "   "})

    assert conflict.status_code == 409 and "déjà en cours" in conflict.json()["detail"]
    assert empty_question.status_code == 422


def test_assistant_menu_entry_is_in_the_sidebar(web_client) -> None:
    assert 'href="/ia"' in web_client.get("/").text


def test_sidebar_has_new_conversation_and_history_buttons_on_every_page(web_client) -> None:
    dashboard_page = web_client.get("/").text

    assert 'data-navigation-sub-item="nouvelle_conversation"' in dashboard_page
    # « Historique » ouvre une mini-fenêtre alimentée par /ia/historique/liste (repli sans JavaScript : la page).
    assert 'data-sidebar-popup-list="/ia/historique/liste"' in dashboard_page
    assert 'href="/ia/historique"' in dashboard_page and "sidebar_popup_list.js" in dashboard_page


def test_assistant_sub_menu_is_a_dropdown_open_only_on_assistant_pages(web_client) -> None:
    assert '<details class="nav-dropdown">' in web_client.get("/").text
    assert '<details class="nav-dropdown" open>' in web_client.get("/ia").text


def test_usage_quotas_are_not_displayed_in_the_chat(web_client) -> None:
    page = web_client.get("/ia").text

    assert "questions restantes" not in page and "jetons restants" not in page


def test_assistant_page_is_full_screen_chat_without_page_heading(web_client) -> None:
    page = web_client.get("/ia").text

    assert "is-full-height-page" in page
    assert "CENTRE DE SÉCURITÉ" not in page and "Posez vos questions en français" not in page
    assert 'id="ai-composer"' in page and 'id="ai-send-button"' in page
    # Sur une nouvelle conversation, le bouton « Nouvelle conversation » du menu est l'entrée active.
    assert re.search(r'class="nav-sub-button active"\s+data-navigation-sub-item="nouvelle_conversation"', page)


def test_conversation_is_listed_in_history_popup_and_history_page(web_client) -> None:
    assert web_client.get("/ia/historique/liste").json() == []
    web_client.get("/ia")
    conversation_id = web_client.post("/ia/questions", json={"question": "Quels incidents sont ouverts ?"}).json()[
        "conversation_id"
    ]

    popup_items = web_client.get("/ia/historique/liste").json()
    history_page = web_client.get("/ia/historique")

    assert popup_items[0]["url"] == f"/ia?conversation={conversation_id}"
    assert popup_items[0]["titre"] == "Quels incidents sont ouverts ?" and popup_items[0]["detail"]
    assert history_page.status_code == 200
    assert "Quels incidents sont ouverts ?" in history_page.text
    assert "connect-src 'self'" in history_page.headers["content-security-policy"]
    # Un autre compte ne voit rien.
    sign_in_as_other_analyst()
    assert web_client.get("/ia/historique/liste").json() == []
    assert "Quels incidents sont ouverts ?" not in web_client.get("/ia/historique").text