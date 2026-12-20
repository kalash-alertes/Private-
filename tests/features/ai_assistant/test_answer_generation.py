"""Rédaction d'une réponse par Claude Code et worker, avec une fausse session Claude Code (ni processus, ni réseau)."""

import json
from datetime import UTC, datetime, timedelta

from backend.features.ai_assistant import repository, service
from backend.features.ai_assistant.ai_assistant_settings import AiAssistantSettings
from backend.features.ai_assistant.answer_generation import TURN_LIMIT_NOTE, AnswerGenerationContext, generate_answer
from backend.features.ai_assistant.assistant_worker import MISSING_CLAUDE_CODE_TOKEN_ERROR_MESSAGE, AssistantWorker
from backend.features.ai_assistant.assistant_system_prompt import ASSISTANT_SYSTEM_PROMPT
from backend.features.ai_assistant.investigation_query_repository import build_investigation_tables
from backend.features.ai_assistant.models import AiMessage, AiMessageStatus, AiToolCall
from backend.features.ai_assistant.schemas import AiQuestionCreate
from tests.features.ai_assistant.ai_assistant_test_helpers import (
    TEST_USER_IDENTIFIER,
    FakeClaudeCodeClient,
    ScriptedClaudeTurn,
    make_unavailable_claude_code,
    store_fortigate_log,
)

VPN_FAILURE_FIELDS = {
    "logdesc": "SSL VPN login fail", "action": "ssl-login-fail", "user": "admin", "remip": "41.204.78.46",
    "reason": "sslvpn_login_permission_denied",
}


def build_context(database_session_factory, fake_claude_code, settings=None):
    return AnswerGenerationContext(
        writer_session_factory=database_session_factory,
        reader_session_factory=database_session_factory,
        claude_client=fake_claude_code,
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


def test_claude_code_session_gets_only_our_tools_and_the_dated_question(database_session, database_session_factory):
    created = ask_and_claim(database_session)
    fake_claude_code = FakeClaudeCodeClient([ScriptedClaudeTurn(text="Aucun échec.")])

    generate_answer(created.reponse_message_id, build_context(database_session_factory, fake_claude_code))

    request = fake_claude_code.received_requests[0]
    assert request.system_prompt == ASSISTANT_SYSTEM_PROMPT
    assert request.prompt.startswith("[Date et heure de la question") and "Combien d'échecs VPN ?" in request.prompt
    assert [tool.name for tool in request.tools] == [
        "resumer_base", "rechercher_logs", "compter_logs", "lire_log", "rechercher_incidents", "lister_playbooks",
        "lire_playbook",
    ]
    assert request.maximum_turns == 9 and request.effort == "medium"


def test_answer_with_search_is_streamed_recorded_and_citations_checked(database_session, database_session_factory):
    log_id = store_fortigate_log(database_session, "0001", VPN_FAILURE_FIELDS)
    invented_log_id = "00000000-0000-4000-8000-000000000000"
    created = ask_and_claim(database_session)
    fake_claude_code = FakeClaudeCodeClient(
        [
            ScriptedClaudeTurn(text="Je cherche. ", tool_calls=[("rechercher_logs", {"adresse_ip": "41.204.78.46"})]),
            ScriptedClaudeTurn(text=f"Un échec VPN pour admin [log:{log_id}] et un autre [log:{invented_log_id}]."),
        ]
    )

    generate_answer(created.reponse_message_id, build_context(database_session_factory, fake_claude_code))

    answer = reload_message(database_session, created.reponse_message_id)
    assert answer.statut == AiMessageStatus.DONE.value
    assert answer.references_verifiees == [str(log_id)]
    assert answer.references_inconnues == [invented_log_id]
    assert answer.jetons_entree == 200 and answer.jetons_sortie == 40
    assert answer.contenu_api["moteur"] == "claude_code" and answer.contenu_api["recherches"] == ["rechercher_logs"]
    # Ce que Claude Code a reçu : données encadrées comme non fiables.
    tool_outcome = fake_claude_code.tool_outcomes[0]
    assert not tool_outcome.is_error and "donnees_non_fiables" in tool_outcome.content_for_claude
    assert "41.204.78.46" in tool_outcome.content_for_claude
    # Audit et morceaux diffusés, dans l'ordre réel : texte, annonce de recherche, texte final.
    tool_calls = database_session.query(AiToolCall).filter_by(message_id=answer.id).all()
    assert [(tool_call.nom_outil, tool_call.nombre_resultats) for tool_call in tool_calls] == [("rechercher_logs", 1)]
    fragments = repository.list_fragments_after(database_session, answer.id, 0, 100)
    search_position = next(index for index, fragment in enumerate(fragments) if fragment.type == "recherche")
    assert "41.204.78.46" in fragments[search_position].contenu
    assert "".join(fragment.contenu for fragment in fragments[:search_position] if fragment.type == "texte") == "Je cherche. "


def test_follow_up_question_replays_previous_exchange_as_text(database_session, database_session_factory):
    created = ask_and_claim(database_session)
    generate_answer(
        created.reponse_message_id,
        build_context(database_session_factory, FakeClaudeCodeClient([ScriptedClaudeTurn(text="Aucun échec.")])),
    )

    follow_up = ask_and_claim(database_session, "Et hier ?", created.conversation_id)
    second_claude_code = FakeClaudeCodeClient([ScriptedClaudeTurn(text="Rien hier non plus.")])
    generate_answer(follow_up.reponse_message_id, build_context(database_session_factory, second_claude_code))

    prompt = second_claude_code.received_requests[0].prompt
    assert prompt.startswith("<conversation_precedente>")
    assert "Combien d'échecs VPN ?" in prompt and "Aucun échec." in prompt
    assert prompt.rstrip().endswith("Et hier ?")


def test_invalid_tool_parameters_are_sent_back_to_claude_code_as_error(database_session, database_session_factory):
    created = ask_and_claim(database_session)
    fake_claude_code = FakeClaudeCodeClient(
        [
            ScriptedClaudeTurn(tool_calls=[("rechercher_logs", {"limite": 5000, "commande": "DROP TABLE logs"})]),
            ScriptedClaudeTurn(text="Je reformule."),
        ]
    )

    generate_answer(created.reponse_message_id, build_context(database_session_factory, fake_claude_code))

    tool_outcome = fake_claude_code.tool_outcomes[0]
    assert tool_outcome.is_error and json.loads(tool_outcome.content_for_claude)["erreur"] == "Paramètres invalides"
    assert reload_message(database_session, created.reponse_message_id).statut == AiMessageStatus.DONE.value


def test_turn_limit_adds_a_note_to_the_answer(database_session, database_session_factory):
    created = ask_and_claim(database_session)
    endless_searches = [ScriptedClaudeTurn(text="Recherche. ", tool_calls=[("resumer_base", {})]) for _ in range(5)]
    settings = AiAssistantSettings(ai_readonly_views_schema="", ai_assistant_maximum_search_rounds=2)

    generate_answer(created.reponse_message_id, build_context(database_session_factory, FakeClaudeCodeClient(endless_searches), settings))

    answer = reload_message(database_session, created.reponse_message_id)
    assert answer.statut == AiMessageStatus.DONE.value and answer.contenu.endswith(f"_{TURN_LIMIT_NOTE}_")


def test_claude_code_failure_marks_answer_as_failed_and_is_not_replayed(database_session, database_session_factory):
    created = ask_and_claim(database_session)
    generate_answer(
        created.reponse_message_id,
        build_context(database_session_factory, make_unavailable_claude_code("Limite d'utilisation de l'abonnement atteinte.")),
    )
    failed = reload_message(database_session, created.reponse_message_id)
    assert failed.statut == AiMessageStatus.FAILED.value
    assert failed.message_erreur == "Limite d'utilisation de l'abonnement atteinte."

    follow_up = ask_and_claim(database_session, "Autre question", created.conversation_id)
    next_claude_code = FakeClaudeCodeClient([ScriptedClaudeTurn(text="Réponse.")])
    generate_answer(follow_up.reponse_message_id, build_context(database_session_factory, next_claude_code))
    assert "conversation_precedente" not in next_claude_code.received_requests[0].prompt


def test_worker_without_claude_code_token_fails_waiting_answers_with_clear_message(database_session, database_session_factory):
    created = service.ask_question(
        database_session, AiQuestionCreate(identifiant_utilisateur=TEST_USER_IDENTIFIER, question="Bonjour")
    )
    worker = AssistantWorker(
        AiAssistantSettings(ai_readonly_views_schema=""), database_session_factory, database_session_factory, None
    )

    worker.run_one_iteration()

    answer = reload_message(database_session, created.reponse_message_id)
    assert answer.statut == AiMessageStatus.FAILED.value
    assert answer.message_erreur == MISSING_CLAUDE_CODE_TOKEN_ERROR_MESSAGE
    state = repository.find_service_state(database_session)
    assert state is not None and state.claude_code_configure is False


def test_worker_generates_answer_and_recovers_interrupted_ones(database_session, database_session_factory):
    interrupted = ask_and_claim(database_session)
    worker = AssistantWorker(
        AiAssistantSettings(ai_readonly_views_schema=""),
        database_session_factory,
        database_session_factory,
        FakeClaudeCodeClient([ScriptedClaudeTurn(text="Réponse du worker.")]),
    )
    assert worker.recover_answers_interrupted_by_previous_run() == 1
    assert reload_message(database_session, interrupted.reponse_message_id).statut == AiMessageStatus.FAILED.value

    created = service.ask_question(
        database_session,
        AiQuestionCreate(
            identifiant_utilisateur=TEST_USER_IDENTIFIER, question="Nouvelle question", conversation_id=interrupted.conversation_id
        ),
    )
    assert worker.run_one_iteration() == 1
    worker.wait_for_running_answers(timeout_seconds=10)

    answer = reload_message(database_session, created.reponse_message_id)
    assert answer.statut == AiMessageStatus.DONE.value and answer.contenu == "Réponse du worker."
    assert answer.debut_traitement is not None
    assert repository.find_service_state(database_session).claude_code_configure is True
    assert datetime.now(UTC) - answer.fin_traitement.replace(tzinfo=UTC) < timedelta(minutes=1)
