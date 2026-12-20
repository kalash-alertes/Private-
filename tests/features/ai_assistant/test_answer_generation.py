"""Rédaction d'une réponse et worker, avec un faux Claude (aucun appel réseau) sur la base SQLite migrée."""

from datetime import UTC, datetime, timedelta

from backend.features.ai_assistant import repository, service
from backend.features.ai_assistant.ai_assistant_settings import AiAssistantSettings
from backend.features.ai_assistant.answer_generation import AnswerGenerationContext, generate_answer
from backend.features.ai_assistant.assistant_worker import MISSING_API_KEY_ERROR_MESSAGE, AssistantWorker
from backend.features.ai_assistant.investigation_query_repository import build_investigation_tables
from backend.features.ai_assistant.models import AiMessage, AiMessageStatus, AiToolCall
from backend.features.ai_assistant.schemas import AiQuestionCreate
from backend.integrations.anthropic_claude.claude_streaming_client import ClaudeServiceUnavailableError
from tests.features.ai_assistant.ai_assistant_test_helpers import (
    TEST_USER_IDENTIFIER,
    FakeClaudeStreamingClient,
    ScriptedClaudeTurn,
    store_fortigate_log,
)

VPN_FAILURE_FIELDS = {
    "logdesc": "SSL VPN login fail", "action": "ssl-login-fail", "user": "admin", "remip": "41.204.78.46",
    "reason": "sslvpn_login_permission_denied",
}


def build_context(database_session_factory, fake_claude, settings=None):
    return AnswerGenerationContext(
        writer_session_factory=database_session_factory,
        reader_session_factory=database_session_factory,
        claude_client=fake_claude,
        tables=build_investigation_tables(None),
        settings=settings or AiAssistantSettings(ai_readonly_views_schema=""),
    )


def ask_and_claim(database_session, question="Combien d'échecs VPN ?", conversation_id=None):
    created = service.ask_question(
        database_session,
        AiQuestionCreate(identifiant_utilisateur=TEST_USER_IDENTIFIER, question=question, conversation_id=conversation_id),
    )
    claimed = repository.claim_oldest_waiting_answer(database_session, datetime.now(UTC))
    database_session.commit()
    assert claimed.id == created.reponse_message_id
    return created


def reload_message(database_session, message_id) -> AiMessage:
    database_session.expire_all()
    return database_session.get(AiMessage, message_id)


def test_answer_with_search_is_streamed_recorded_and_citations_checked(database_session, database_session_factory):
    log_id = store_fortigate_log(database_session, "0001", VPN_FAILURE_FIELDS)
    invented_log_id = "00000000-0000-4000-8000-000000000000"
    created = ask_and_claim(database_session)
    fake_claude = FakeClaudeStreamingClient(
        [
            ScriptedClaudeTurn(text="Je cherche. ", tool_calls=[("rechercher_logs", {"adresse_ip": "41.204.78.46"})]),
            ScriptedClaudeTurn(text=f"Un échec VPN pour admin [log:{log_id}] et un autre [log:{invented_log_id}]."),
        ]
    )

    generate_answer(created.reponse_message_id, build_context(database_session_factory, fake_claude))

    answer = reload_message(database_session, created.reponse_message_id)
    assert answer.statut == AiMessageStatus.DONE.value
    assert str(log_id) in answer.contenu
    assert answer.references_verifiees == [str(log_id)]
    assert answer.references_inconnues == [invented_log_id]
    assert answer.jetons_entree == 200 and answer.jetons_sortie == 40
    # Historique rejouable : tour avec recherche, résultats, tour final.
    assert [api_message["role"] for api_message in answer.contenu_api] == ["assistant", "user", "assistant"]
    tool_result = answer.contenu_api[1]["content"][0]
    assert tool_result["type"] == "tool_result" and "donnees_non_fiables" in tool_result["content"]
    assert "41.204.78.46" in tool_result["content"]
    # Audit de la recherche et fragments diffusés (annonce de recherche comprise).
    tool_calls = database_session.query(AiToolCall).filter_by(message_id=answer.id).all()
    assert [(tool_call.nom_outil, tool_call.nombre_resultats) for tool_call in tool_calls] == [("rechercher_logs", 1)]
    fragments = repository.list_fragments_after(database_session, answer.id, 0, 100)
    assert any(fragment.type == "recherche" and "41.204.78.46" in fragment.contenu for fragment in fragments)
    assert "".join(fragment.contenu for fragment in fragments if fragment.type == "texte").startswith("Je cherche.")
    # Le dernier tour autorisé interdit les outils ; les premiers non.
    assert fake_claude.received_requests[0].is_tool_use_forbidden is False


def test_follow_up_question_replays_previous_exchange_exactly(database_session, database_session_factory):
    created = ask_and_claim(database_session)
    first_claude = FakeClaudeStreamingClient([ScriptedClaudeTurn(text="Aucun échec.")])
    generate_answer(created.reponse_message_id, build_context(database_session_factory, first_claude))
    first_request_question = first_claude.received_requests[0].messages[0]

    follow_up = ask_and_claim(database_session, "Et hier ?", created.conversation_id)
    second_claude = FakeClaudeStreamingClient([ScriptedClaudeTurn(text="Rien hier non plus.")])
    generate_answer(follow_up.reponse_message_id, build_context(database_session_factory, second_claude))

    sent_messages = second_claude.received_requests[0].messages
    assert sent_messages[0] == first_request_question
    assert sent_messages[1] == {"role": "assistant", "content": [{"type": "text", "text": "Aucun échec."}]}
    assert sent_messages[2]["role"] == "user" and "Et hier ?" in sent_messages[2]["content"]


def test_invalid_tool_parameters_are_sent_back_to_claude_as_error(database_session, database_session_factory):
    created = ask_and_claim(database_session)
    fake_claude = FakeClaudeStreamingClient(
        [
            ScriptedClaudeTurn(tool_calls=[("rechercher_logs", {"limite": 5000, "commande": "DROP TABLE logs"})]),
            ScriptedClaudeTurn(text="Je reformule."),
        ]
    )

    generate_answer(created.reponse_message_id, build_context(database_session_factory, fake_claude))

    tool_result = fake_claude.received_requests[1].messages[-1]["content"][0]
    assert tool_result["is_error"] is True and "Paramètres invalides" in tool_result["content"]
    assert reload_message(database_session, created.reponse_message_id).statut == AiMessageStatus.DONE.value


def test_search_rounds_are_capped_and_last_round_forbids_tools(database_session, database_session_factory):
    created = ask_and_claim(database_session)
    endless_searches = [ScriptedClaudeTurn(tool_calls=[("resumer_base", {})]) for _ in range(2)]
    fake_claude = FakeClaudeStreamingClient([*endless_searches, ScriptedClaudeTurn(text="Synthèse.")])
    settings = AiAssistantSettings(ai_readonly_views_schema="", ai_assistant_maximum_search_rounds=3)

    generate_answer(created.reponse_message_id, build_context(database_session_factory, fake_claude, settings))

    assert [request.is_tool_use_forbidden for request in fake_claude.received_requests] == [False, False, True]
    assert reload_message(database_session, created.reponse_message_id).contenu == "Synthèse."


def test_refusal_and_service_error_mark_answer_as_failed(database_session, database_session_factory):
    created = ask_and_claim(database_session)
    refusing_claude = FakeClaudeStreamingClient([ScriptedClaudeTurn(text="", stop_reason="refusal")])
    generate_answer(created.reponse_message_id, build_context(database_session_factory, refusing_claude))
    refused = reload_message(database_session, created.reponse_message_id)
    assert refused.statut == AiMessageStatus.FAILED.value and "décliné" in refused.message_erreur

    follow_up = ask_and_claim(database_session, "Autre question", created.conversation_id)
    unavailable_claude = FakeClaudeStreamingClient(
        [ScriptedClaudeTurn(error=ClaudeServiceUnavailableError("Service Claude surchargé."))]
    )
    generate_answer(follow_up.reponse_message_id, build_context(database_session_factory, unavailable_claude))
    failed = reload_message(database_session, follow_up.reponse_message_id)
    assert failed.statut == AiMessageStatus.FAILED.value and failed.message_erreur == "Service Claude surchargé."
    # La paire en échec n'est pas rejouée : seule la nouvelle question part.
    assert len(unavailable_claude.received_requests[0].messages) == 1


def test_worker_without_api_key_fails_waiting_answers_with_clear_message(database_session, database_session_factory):
    created = service.ask_question(
        database_session, AiQuestionCreate(identifiant_utilisateur=TEST_USER_IDENTIFIER, question="Bonjour")
    )
    worker = AssistantWorker(
        AiAssistantSettings(ai_readonly_views_schema=""), database_session_factory, database_session_factory, None
    )

    worker.run_one_iteration()

    answer = reload_message(database_session, created.reponse_message_id)
    assert answer.statut == AiMessageStatus.FAILED.value
    assert answer.message_erreur == MISSING_API_KEY_ERROR_MESSAGE
    state = repository.find_service_state(database_session)
    assert state is not None and state.cle_api_configuree is False


def test_worker_generates_answer_and_recovers_interrupted_ones(database_session, database_session_factory):
    interrupted = ask_and_claim(database_session)
    worker = AssistantWorker(
        AiAssistantSettings(ai_readonly_views_schema=""),
        database_session_factory,
        database_session_factory,
        FakeClaudeStreamingClient([ScriptedClaudeTurn(text="Réponse du worker.")]),
    )
    assert worker.recover_answers_interrupted_by_previous_run() == 1
    assert reload_message(database_session, interrupted.reponse_message_id).statut == AiMessageStatus.FAILED.value

    created = ask_and_claim(database_session, "Nouvelle question", interrupted.conversation_id)
    # Remise en attente : c'est le worker qui doit la prendre.
    waiting = reload_message(database_session, created.reponse_message_id)
    waiting.statut = AiMessageStatus.WAITING.value
    database_session.commit()
    assert worker.run_one_iteration() == 1
    worker.wait_for_running_answers(timeout_seconds=10)

    answer = reload_message(database_session, created.reponse_message_id)
    assert answer.statut == AiMessageStatus.DONE.value and answer.contenu == "Réponse du worker."
    assert answer.fin_traitement is not None
    assert answer.debut_traitement is not None
    assert repository.find_service_state(database_session).cle_api_configuree is True
    assert datetime.now(UTC) - answer.fin_traitement.replace(tzinfo=UTC) < timedelta(minutes=1)
