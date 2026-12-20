"""Aides des tests de l'assistant IA : faux client Claude (aucun appel réseau) et logs FortiGate synthétiques."""

import copy
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from backend.core.criticality import CriticalityLevel
from backend.features.import_runs import service as import_runs_service
from backend.features.source_logs import service as source_logs_service
from backend.features.source_logs.schemas import NewSourceLogData
from backend.integrations.claude_code.claude_code_session_client import (
    ClaudeCodeAnswerRequest,
    ClaudeCodeAnswerResult,
    ClaudeCodeToolOutcome,
    ClaudeCodeUnavailableError,
)

TEST_USER_IDENTIFIER = "navigateur-test-0001"
OTHER_USER_IDENTIFIER = "navigateur-test-0002"


@dataclass
class ScriptedClaudeTurn:
    """Un tour simulé de la session Claude Code : texte diffusé, puis recherches demandées."""

    text: str = ""
    tool_calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)


class FakeClaudeCodeClient:
    """Rejoue une session Claude Code scriptée (aucun processus, aucun réseau) et garde ce qu'elle a reçu."""

    def __init__(self, scripted_turns: list[ScriptedClaudeTurn], error: Exception | None = None) -> None:
        self._scripted_turns = list(scripted_turns)
        self._error = error
        self.received_requests: list[ClaudeCodeAnswerRequest] = []
        self.tool_outcomes: list[ClaudeCodeToolOutcome] = []

    def generate_answer(
        self,
        request: ClaudeCodeAnswerRequest,
        on_text_received: Callable[[str], None],
        run_tool: Callable[[str, dict[str, Any]], ClaudeCodeToolOutcome],
    ) -> ClaudeCodeAnswerResult:
        self.received_requests.append(copy.deepcopy(request))
        if self._error is not None:
            raise self._error
        result = ClaudeCodeAnswerResult(text="", model="claude-opus-5-5", session_id="session-test")
        for turn_number, turn in enumerate(self._scripted_turns, start=1):
            if turn_number > request.maximum_turns:
                result.is_turn_limit_reached = True
                break
            # Texte diffusé en deux morceaux, comme le ferait le flux réel.
            middle = len(turn.text) // 2
            for text_piece in (turn.text[:middle], turn.text[middle:]):
                if text_piece:
                    on_text_received(text_piece)
            for tool_name, tool_input in turn.tool_calls:
                result.tool_names_used.append(tool_name)
                self.tool_outcomes.append(run_tool(tool_name, tool_input))
            result.turn_count = turn_number
            result.input_tokens += 100
            result.output_tokens += 20
        result.text = "".join(turn.text for turn in self._scripted_turns)
        return result


def make_unavailable_claude_code(message: str) -> FakeClaudeCodeClient:
    return FakeClaudeCodeClient([], error=ClaudeCodeUnavailableError(message))


def store_fortigate_log(
    database_session: Session,
    identifier_suffix: str,
    raw_fields: dict[str, Any],
    criticality: CriticalityLevel = CriticalityLevel.HIGH,
    event_type: str = "event",
    occurred_at: datetime = datetime(2026, 12, 1, 9, 0, tzinfo=UTC),
) -> UUID:
    """Enregistre un log synthétique au format FortiGate (champs `donnees_brutes`) et retourne son identifiant."""
    import_run = import_runs_service.start_import_run(database_session)
    storage_result = source_logs_service.store_source_log_if_new(
        database_session,
        NewSourceLogData(
            identifiant_source=f"SYNTHETIQUE-IA-{identifier_suffix}",
            date_evenement=occurred_at,
            type=event_type,
            criticite_source=criticality,
            donnees_brutes=raw_fields,
            execution_import_id=import_run.id,
        ),
    )
    database_session.commit()
    return storage_result.source_log_id
