"""Service de l'assistant IA : dépôt des questions, garde-fous de coût, cloisonnement entre navigateurs, suivi."""

from datetime import UTC, datetime, timedelta

import pytest

from backend.core.domain_errors import BusinessRuleViolationError, ResourceConflictError, ResourceNotFoundError
from backend.features.ai_assistant import repository, service
from backend.features.ai_assistant.ai_assistant_settings import AiAssistantSettings
from backend.features.ai_assistant.models import AiMessage, AiMessageStatus
from backend.features.ai_assistant.schemas import AiQuestionCreate
from tests.features.ai_assistant.ai_assistant_test_helpers import OTHER_USER_IDENTIFIER, TEST_USER_IDENTIFIER

NOW = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)


def ask(database_session, question="Combien d'échecs VPN ?", conversation_id=None, user=TEST_USER_IDENTIFIER, settings=None, now=NOW):
    return service.ask_question(
        database_session,
        AiQuestionCreate(identifiant_utilisateur=user, question=question, conversation_id=conversation_id),
        settings=settings,
        now=now,
    )


def finish_answer(database_session, answer_message_id, tokens=0, now=NOW):
    answer = database_session.get(AiMessage, answer_message_id)
    answer.statut = AiMessageStatus.DONE.value
    answer.contenu = "Réponse."
    answer.jetons_entree = tokens
    answer.fin_traitement = now
    database_session.commit()


def test_ask_question_creates_conversation_with_question_and_waiting_answer(database_session):
    created = ask(database_session)

    conversation = service.read_conversation(database_session, created.conversation_id, TEST_USER_IDENTIFIER)
    assert conversation.titre == "Combien d'échecs VPN ?"
    assert [(message.role, message.statut) for message in conversation.messages] == [
        ("analyste", "termine"),
        ("assistant", "en_attente"),
    ]


def test_second_question_is_refused_while_answer_is_pending(database_session):
    created = ask(database_session)

    with pytest.raises(ResourceConflictError):
        ask(database_session, "Et hier ?", created.conversation_id)


def test_follow_up_question_continues_the_same_conversation(database_session):
    created = ask(database_session)
    finish_answer(database_session, created.reponse_message_id)

    follow_up = ask(database_session, "Et hier ?", created.conversation_id)

    conversation = service.read_conversation(database_session, created.conversation_id, TEST_USER_IDENTIFIER)
    assert follow_up.conversation_id == created.conversation_id
    assert [message.numero_ordre for message in conversation.messages] == [1, 2, 3, 4]


def test_conversation_of_another_browser_is_invisible(database_session):
    created = ask(database_session)

    with pytest.raises(ResourceNotFoundError):
        service.read_conversation(database_session, created.conversation_id, OTHER_USER_IDENTIFIER)
    with pytest.raises(ResourceNotFoundError):
        ask(database_session, "Intrusion", created.conversation_id, user=OTHER_USER_IDENTIFIER)
    with pytest.raises(ResourceNotFoundError):
        service.read_answer_progress(database_session, created.reponse_message_id, OTHER_USER_IDENTIFIER, 0)
    assert service.list_conversations(database_session, OTHER_USER_IDENTIFIER) == []


def test_hourly_question_quota_per_browser(database_session):
    settings = AiAssistantSettings(ai_assistant_questions_per_hour_per_user=2, ai_readonly_views_schema="")
    for question_index in range(2):
        created = ask(database_session, f"Question {question_index}", settings=settings)
        finish_answer(database_session, created.reponse_message_id)

    with pytest.raises(BusinessRuleViolationError, match="questions"):
        ask(database_session, "Une de trop", settings=settings)
    # Un autre navigateur a son propre quota ; une heure plus tard, le quota est rendu.
    ask(database_session, "Autre poste", user=OTHER_USER_IDENTIFIER, settings=settings)
    ask(database_session, "Plus tard", settings=settings, now=NOW + timedelta(hours=1, minutes=1))


def test_daily_token_budget_is_shared_by_the_team(database_session):
    settings = AiAssistantSettings(ai_assistant_daily_token_budget=1000, ai_readonly_views_schema="")
    created = ask(database_session, settings=settings)
    finish_answer(database_session, created.reponse_message_id, tokens=1000)

    with pytest.raises(BusinessRuleViolationError, match="pour l'équipe"):
        ask(database_session, "Encore", user=OTHER_USER_IDENTIFIER, settings=settings)
    ask(database_session, "Demain", settings=settings, now=NOW + timedelta(days=1))


def test_question_too_long_and_conversation_too_long_are_refused(database_session):
    settings = AiAssistantSettings(
        ai_assistant_maximum_question_length=10, ai_assistant_maximum_questions_per_conversation=1, ai_readonly_views_schema=""
    )
    with pytest.raises(BusinessRuleViolationError, match="trop longue"):
        ask(database_session, "x" * 11, settings=settings)

    created = ask(database_session, "Court", settings=settings)
    finish_answer(database_session, created.reponse_message_id)
    with pytest.raises(BusinessRuleViolationError, match="nouvelle conversation"):
        ask(database_session, "Suite", created.conversation_id, settings=settings)


def test_answer_progress_returns_fragments_then_final_message(database_session):
    created = ask(database_session)
    repository.add_fragment(database_session, created.reponse_message_id, "recherche", "Recherche de logs")
    repository.add_fragment(database_session, created.reponse_message_id, "texte", "Bonjour")
    database_session.commit()

    progress = service.read_answer_progress(database_session, created.reponse_message_id, TEST_USER_IDENTIFIER, 0)
    assert [fragment.contenu for fragment in progress.fragments] == ["Recherche de logs", "Bonjour"]
    assert progress.message_final is None

    finish_answer(database_session, created.reponse_message_id)
    last_fragment_id = progress.fragments[-1].id
    progress = service.read_answer_progress(database_session, created.reponse_message_id, TEST_USER_IDENTIFIER, last_fragment_id)
    assert progress.fragments == []
    assert progress.message_final.statut == "termine"


def test_assistant_state_reports_missing_worker_then_ready(database_session):
    state = service.read_assistant_state(database_session, TEST_USER_IDENTIFIER, now=NOW)
    assert not state.est_disponible and not state.est_worker_actif
    assert "indisponible" in state.message and "ia_worker" not in state.message

    repository.save_service_state(database_session, NOW, True, "claude-opus-5-5")
    database_session.commit()
    state = service.read_assistant_state(database_session, TEST_USER_IDENTIFIER, now=NOW + timedelta(seconds=10))
    assert state.est_disponible
    assert state.questions_restantes_cette_heure == 30

    state = service.read_assistant_state(database_session, TEST_USER_IDENTIFIER, now=NOW + timedelta(minutes=5))
    assert not state.est_worker_actif
