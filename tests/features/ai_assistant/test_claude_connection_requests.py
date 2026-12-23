"""Demandes de la page Accès à Claude : test et copie du jeton, déposés par l'interface et traités par le worker."""

import threading
import time
from datetime import UTC, datetime, timedelta

import pytest

from backend.core.domain_errors import BusinessRuleViolationError, ResourceConflictError
from backend.features.ai_assistant import claude_connection_service, repository
from backend.features.ai_assistant.ai_assistant_settings import AiAssistantSettings
from backend.features.ai_assistant.assistant_worker import AssistantWorker
from backend.features.ai_assistant.claude_connection_request_processing import (
    MAXIMUM_STORED_ANSWER_LENGTH,
    MISSING_TOKEN_MESSAGE,
)
from backend.features.ai_assistant.models import AiConnectionRequest, AiMessageStatus
from backend.features.ai_assistant.schemas import ConnectionTestCreate
from backend.integrations.claude_code.development_token_file_source import (
    REFRESH_REQUEST_FILE_NAME,
    TOKEN_FILE_NAME,
    DevelopmentTokenFileSource,
)
from tests.features.ai_assistant.ai_assistant_test_helpers import (
    FakeClaudeCodeClient,
    ScriptedClaudeTurn,
    make_unavailable_claude_code,
)


def build_worker(session_factory, claude_client, token_source=None) -> AssistantWorker:
    settings = AiAssistantSettings(_env_file=None, ai_readonly_views_schema="")
    return AssistantWorker(settings, session_factory, session_factory, claude_client, None, token_source)


def run_worker_until_request_is_finished(worker: AssistantWorker) -> None:
    worker.run_one_iteration()
    worker._running_connection_request.result(timeout=5)


def request_test(database_session, message=None):
    return claude_connection_service.request_connection_test(database_session, ConnectionTestCreate(message=message), "chef")


@pytest.mark.parametrize(
    ("message", "expected_prompt"),
    [(None, claude_connection_service.DEFAULT_CONNECTION_TEST_MESSAGE), ("  Quelle heure est-il ?  ", "Quelle heure est-il ?")],
)
def test_worker_sends_the_message_without_any_tool(database_session, database_session_factory, message, expected_prompt):
    claude_client = FakeClaudeCodeClient([ScriptedClaudeTurn(text="OK")])
    worker = build_worker(database_session_factory, claude_client)
    worker._send_heartbeat_if_due()
    created = request_test(database_session, message)

    run_worker_until_request_is_finished(worker)

    database_session.expire_all()
    result = claude_connection_service.read_connection_request(database_session, created.id)
    assert (result.statut, result.reponse, result.message_erreur) == ("termine", "OK", None)
    assert result.duree_millisecondes is not None
    assert claude_client.received_requests[0].prompt == expected_prompt
    assert tuple(claude_client.received_requests[0].tools) == ()


@pytest.mark.parametrize(
    ("claude_client", "expected_cause"),
    [(None, MISSING_TOKEN_MESSAGE), (make_unavailable_claude_code("Limite atteinte."), "Limite atteinte.")],
)
def test_failed_test_gives_its_cause(database_session, database_session_factory, claude_client, expected_cause):
    worker = build_worker(database_session_factory, claude_client)
    worker._send_heartbeat_if_due()
    created = request_test(database_session)

    run_worker_until_request_is_finished(worker)

    database_session.expire_all()
    result = claude_connection_service.read_connection_request(database_session, created.id)
    assert (result.statut, result.message_erreur) == ("erreur", expected_cause)


def test_long_answer_is_shortened(database_session, database_session_factory):
    worker = build_worker(database_session_factory, FakeClaudeCodeClient([ScriptedClaudeTurn(text="a" * 5000)]))
    worker._send_heartbeat_if_due()
    created = request_test(database_session)
    run_worker_until_request_is_finished(worker)
    database_session.expire_all()
    answer = claude_connection_service.read_connection_request(database_session, created.id).reponse
    assert len(answer) == MAXIMUM_STORED_ANSWER_LENGTH and answer.endswith("…")


def test_request_is_refused_when_worker_is_stopped_or_busy(database_session):
    with pytest.raises(BusinessRuleViolationError):
        request_test(database_session)
    repository.save_service_state(database_session, datetime.now(UTC), True, "modele-test")
    request_test(database_session)
    with pytest.raises(ResourceConflictError):
        request_test(database_session)


def test_abandoned_request_does_not_block_the_next_one(database_session):
    now = datetime.now(UTC)
    repository.save_service_state(database_session, now, True, "modele-test")
    abandoned = claude_connection_service.request_connection_test(
        database_session, ConnectionTestCreate(), "chef", now - timedelta(minutes=4)
    )
    request_test(database_session)
    database_session.expire_all()
    assert database_session.get(AiConnectionRequest, abandoned.id).statut == AiMessageStatus.FAILED.value


def test_synchronization_is_refused_with_a_fixed_token(database_session):
    repository.save_service_state(database_session, datetime.now(UTC), True, "modele-test")
    with pytest.raises(BusinessRuleViolationError, match="clé fixe"):
        claude_connection_service.request_token_synchronization(database_session, "chef")


def test_synchronization_copies_the_token_and_updates_its_expiration(database_session, database_session_factory, tmp_path):
    token_source = DevelopmentTokenFileSource(tmp_path, refresh_wait_seconds=5, poll_interval_seconds=0.01)
    worker = build_worker(database_session_factory, None, token_source)
    worker._send_heartbeat_if_due()
    created = claude_connection_service.request_token_synchronization(database_session, "chef")
    new_expiration = int((time.time() + 3600) * 1000)

    def windows_script_answers_the_signal() -> None:
        deadline = time.monotonic() + 5
        while not (tmp_path / REFRESH_REQUEST_FILE_NAME).exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        (tmp_path / "expires_at").write_text(str(new_expiration))
        (tmp_path / TOKEN_FILE_NAME).write_text("jeton-synthetique-neuf")
        (tmp_path / REFRESH_REQUEST_FILE_NAME).unlink()

    fake_windows_script = threading.Thread(target=windows_script_answers_the_signal)
    fake_windows_script.start()
    run_worker_until_request_is_finished(worker)
    fake_windows_script.join()

    database_session.expire_all()
    assert claude_connection_service.read_connection_request(database_session, created.id).statut == "termine"
    state = claude_connection_service.read_claude_access_state(database_session)
    assert state.cle_synchronisable and state.expiration_cle is not None


def test_interrupted_request_is_failed_at_worker_start(database_session, database_session_factory):
    repository.save_service_state(database_session, datetime.now(UTC), True, "modele-test")
    created = request_test(database_session)
    build_worker(database_session_factory, None).recover_answers_interrupted_by_previous_run()
    database_session.expire_all()
    assert claude_connection_service.read_connection_request(database_session, created.id).statut == "erreur"
