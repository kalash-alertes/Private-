"""Aides des tests de l'assistant IA : faux client Claude (aucun appel réseau) et logs FortiGate synthétiques."""

import copy
import dataclasses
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
from backend.integrations.anthropic_claude.claude_streaming_client import (
    ClaudeServiceUnavailableError,
    ClaudeToolUse,
    ClaudeTurnRequest,
    ClaudeTurnResult,
)

TEST_USER_IDENTIFIER = "navigateur-test-0001"
OTHER_USER_IDENTIFIER = "navigateur-test-0002"


@dataclass
class ScriptedClaudeTurn:
    """Un tour de Claude simulé : texte diffusé, puis demandes de recherche éventuelles."""

    text: str = ""
    tool_calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    stop_reason: str | None = None
    error: Exception | None = None


class FakeClaudeStreamingClient:
    """Rejoue des tours scriptés et garde chaque requête reçue (pour vérifier l'historique envoyé)."""

    def __init__(self, scripted_turns: list[ScriptedClaudeTurn]) -> None:
        self._scripted_turns = list(scripted_turns)
        self.received_requests: list[ClaudeTurnRequest] = []

    def stream_turn(self, request: ClaudeTurnRequest, on_text_received: Callable[[str], None]) -> ClaudeTurnResult:
        # Copie : la boucle de rédaction continue de compléter la même liste de messages après l'appel.
        self.received_requests.append(dataclasses.replace(request, messages=copy.deepcopy(list(request.messages))))
        if not self._scripted_turns:
            raise ClaudeServiceUnavailableError("Plus aucun tour scripté.")
        turn = self._scripted_turns.pop(0)
        if turn.error is not None:
            raise turn.error
        # Texte diffusé en deux morceaux, comme le ferait le flux réel.
        middle = len(turn.text) // 2
        for text_piece in (turn.text[:middle], turn.text[middle:]):
            if text_piece:
                on_text_received(text_piece)
        content_blocks: list[dict[str, Any]] = []
        if turn.text:
            content_blocks.append({"type": "text", "text": turn.text})
        tool_uses = []
        for index, (tool_name, tool_input) in enumerate(turn.tool_calls):
            tool_use_id = f"toolu_test_{len(self.received_requests)}_{index}"
            content_blocks.append({"type": "tool_use", "id": tool_use_id, "name": tool_name, "input": tool_input})
            tool_uses.append(ClaudeToolUse(tool_use_id, tool_name, tool_input))
        return ClaudeTurnResult(
            content_blocks=content_blocks,
            stop_reason=turn.stop_reason or ("tool_use" if tool_uses else "end_turn"),
            tool_uses=tool_uses,
            model=request.model,
            input_tokens=100,
            output_tokens=20,
            refusal_explanation="Demande refusée par sécurité." if turn.stop_reason == "refusal" else None,
        )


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
