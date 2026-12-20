"""Rédaction d'une réponse par Claude : boucle « Claude écrit ou demande une recherche → on exécute → on renvoie ».

Exécuté par le worker, une réponse à la fois par thread. Pendant la rédaction :
- le texte de Claude est écrit dans `ia_fragments_message` par paquets (toutes les FRAGMENT_FLUSH_INTERVAL_SECONDS
  ou FRAGMENT_FLUSH_MAXIMUM_CHARACTERS) : l'interface les relit et les affiche au fil de l'eau ;
- chaque recherche est annoncée (fragment « recherche »), exécutée avec le rôle en lecture seule, puis tracée
  dans `ia_appels_outils` (audit) ;
- à la fin, les identifiants de logs cités ([log:…]) sont comparés à ceux réellement lus : les autres sont signalés.

Historique : l'API Claude est sans mémoire ; chaque question renvoie toute la conversation. Les échanges de chaque
réponse (`contenu_api`) sont rejoués EXACTEMENT tels que reçus (blocs de réflexion compris) : l'API refuse un
historique modifié. La question est reconstruite à l'identique depuis son texte et sa date d'envoi.
"""

import logging
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from backend.features.ai_assistant import repository
from backend.features.ai_assistant.ai_assistant_settings import AiAssistantSettings
from backend.features.ai_assistant.assistant_system_prompt import ASSISTANT_SYSTEM_PROMPT, build_question_with_context
from backend.features.ai_assistant.investigation_query_repository import (
    InvestigationTables,
    start_read_only_transaction,
)
from backend.features.ai_assistant.investigation_tools import (
    ToolExecutionResult,
    build_tool_definitions_for_claude,
    describe_tool_call_for_analyst,
    execute_investigation_tool,
)
from backend.features.ai_assistant.models import (
    AiMessage,
    AiMessageFragmentType,
    AiMessageRole,
    AiMessageStatus,
    AiToolCall,
)
from backend.integrations.anthropic_claude.claude_streaming_client import (
    ClaudeServiceUnavailableError,
    ClaudeStreamingClient,
    ClaudeToolInputUnreadableError,
    ClaudeTurnRequest,
)

logger = logging.getLogger(__name__)

FRAGMENT_FLUSH_INTERVAL_SECONDS = 0.25
FRAGMENT_FLUSH_MAXIMUM_CHARACTERS = 400
MAXIMUM_UNREADABLE_TOOL_INPUT_RETRIES = 2
CITED_LOG_IDENTIFIER_REGEX = re.compile(r"\[log:([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\]")


@dataclass
class AnswerGenerationContext:
    writer_session_factory: sessionmaker[Session]
    reader_session_factory: sessionmaker[Session]
    claude_client: ClaudeStreamingClient
    tables: InvestigationTables
    settings: AiAssistantSettings
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))


class AnswerFragmentWriter:
    """Accumule le texte reçu et l'écrit par paquets ; écrit aussitôt les annonces de recherche."""

    def __init__(self, writer_session_factory: sessionmaker[Session], message_id: UUID) -> None:
        self._writer_session_factory = writer_session_factory
        self._message_id = message_id
        self._pending_text: list[str] = []
        self._pending_length = 0
        self._last_flush_at = time.monotonic()
        self._lock = threading.Lock()
        self.full_text_parts: list[str] = []

    def add_text(self, text: str) -> None:
        if not text:
            return
        with self._lock:
            self.full_text_parts.append(text)
            self._pending_text.append(text)
            self._pending_length += len(text)
            is_flush_due = (
                self._pending_length >= FRAGMENT_FLUSH_MAXIMUM_CHARACTERS
                or time.monotonic() - self._last_flush_at >= FRAGMENT_FLUSH_INTERVAL_SECONDS
            )
        if is_flush_due:
            self.flush_text()

    def flush_text(self) -> None:
        with self._lock:
            if not self._pending_text:
                return
            text = "".join(self._pending_text)
            self._pending_text.clear()
            self._pending_length = 0
            self._last_flush_at = time.monotonic()
        self._write(AiMessageFragmentType.TEXT, text)

    def add_event(self, fragment_type: AiMessageFragmentType, content: str) -> None:
        self.flush_text()
        self._write(fragment_type, content)

    def _write(self, fragment_type: AiMessageFragmentType, content: str) -> None:
        with self._writer_session_factory() as writer_session:
            repository.add_fragment(writer_session, self._message_id, fragment_type.value, content)
            writer_session.commit()


@dataclass
class _AnswerUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    model: str | None = None


def generate_answer(answer_message_id: UUID, context: AnswerGenerationContext) -> None:
    """Rédige la réponse `answer_message_id` (déjà passée « en cours » par le worker). Ne lève jamais : un échec est
    enregistré sur le message (statut « erreur » et message lisible) pour que l'analyste le voie."""
    fragment_writer = AnswerFragmentWriter(context.writer_session_factory, answer_message_id)
    usage = _AnswerUsage()
    exchanged_api_messages: list[dict[str, Any]] = []
    returned_log_ids: set[str] = set()
    try:
        api_messages = _build_api_history(context.writer_session_factory, answer_message_id)
        final_note = _run_tool_loop(
            context, answer_message_id, api_messages, exchanged_api_messages, fragment_writer, usage, returned_log_ids
        )
        fragment_writer.flush_text()
        full_text = "".join(fragment_writer.full_text_parts).strip()
        if final_note:
            fragment_writer.add_event(AiMessageFragmentType.TEXT, f"\n\n_{final_note}_")
            full_text = f"{full_text}\n\n_{final_note}_".strip()
        _finish_answer(context, answer_message_id, full_text, exchanged_api_messages, usage, returned_log_ids)
    except _AnswerRefusedError as refusal:
        _fail_answer(context, answer_message_id, fragment_writer, usage, str(refusal))
    except ClaudeServiceUnavailableError as unavailable_error:
        _fail_answer(context, answer_message_id, fragment_writer, usage, str(unavailable_error))
    except Exception:
        logger.exception("Échec inattendu pendant la rédaction de la réponse %s", answer_message_id)
        _fail_answer(
            context, answer_message_id, fragment_writer, usage,
            "Erreur interne du service IA pendant la rédaction (détail dans les journaux du conteneur ia_worker).",
        )


class _AnswerRefusedError(Exception):
    """Claude (et son modèle de secours) a décliné la demande."""


def _run_tool_loop(
    context: AnswerGenerationContext,
    answer_message_id: UUID,
    api_messages: list[dict[str, Any]],
    exchanged_api_messages: list[dict[str, Any]],
    fragment_writer: AnswerFragmentWriter,
    usage: _AnswerUsage,
    returned_log_ids: set[str],
) -> str | None:
    """Fait tourner les allers-retours avec Claude ; retourne une note à ajouter à la réponse (ou None)."""
    tool_definitions = build_tool_definitions_for_claude()
    maximum_rounds = max(context.settings.ai_assistant_maximum_search_rounds, 1)
    unreadable_input_retries = 0
    round_number = 0
    while round_number < maximum_rounds:
        is_last_round = round_number == maximum_rounds - 1
        request = ClaudeTurnRequest(
            model=context.settings.ai_assistant_model,
            system_prompt=ASSISTANT_SYSTEM_PROMPT,
            messages=api_messages,
            tools=tool_definitions,
            maximum_output_tokens=context.settings.ai_assistant_maximum_output_tokens,
            effort=context.settings.ai_assistant_effort,
            is_tool_use_forbidden=is_last_round,
        )
        try:
            turn_result = context.claude_client.stream_turn(request, fragment_writer.add_text)
        except ClaudeToolInputUnreadableError:
            unreadable_input_retries += 1
            if unreadable_input_retries > MAXIMUM_UNREADABLE_TOOL_INPUT_RETRIES:
                raise ClaudeServiceUnavailableError(
                    "Claude a envoyé plusieurs fois des paramètres de recherche illisibles. Reformulez la question."
                ) from None
            fragment_writer.add_event(AiMessageFragmentType.PROGRESS, "Nouvelle tentative de recherche…")
            continue
        unreadable_input_retries = 0
        round_number += 1
        usage.input_tokens += turn_result.input_tokens
        usage.output_tokens += turn_result.output_tokens
        usage.model = turn_result.model or usage.model

        assistant_turn = {"role": "assistant", "content": turn_result.content_blocks}
        api_messages.append(assistant_turn)
        exchanged_api_messages.append(assistant_turn)

        if turn_result.stop_reason == "refusal":
            explanation = turn_result.refusal_explanation or "aucune explication fournie"
            raise _AnswerRefusedError(f"Claude a décliné cette demande ({explanation}). Reformulez la question.")
        if turn_result.stop_reason == "max_tokens":
            if turn_result.tool_uses:
                raise ClaudeServiceUnavailableError(
                    "Réponse interrompue : limite de longueur atteinte pendant une recherche "
                    "(augmenter AI_ASSISTANT_MAXIMUM_OUTPUT_TOKENS)."
                )
            return "Réponse tronquée : limite de longueur atteinte (AI_ASSISTANT_MAXIMUM_OUTPUT_TOKENS)."
        if not turn_result.tool_uses or turn_result.stop_reason != "tool_use":
            return None

        tool_result_blocks = []
        for tool_use in turn_result.tool_uses:
            fragment_writer.add_event(
                AiMessageFragmentType.SEARCH, describe_tool_call_for_analyst(tool_use.tool_name, tool_use.tool_input)
            )
            tool_result_blocks.append(
                _execute_and_record_tool_call(context, answer_message_id, tool_use, returned_log_ids)
            )
        tool_results_turn = {"role": "user", "content": tool_result_blocks}
        api_messages.append(tool_results_turn)
        exchanged_api_messages.append(tool_results_turn)
        fragment_writer.add_event(AiMessageFragmentType.PROGRESS, "Analyse des résultats…")
    return "Nombre maximal de recherches atteint pour cette réponse (AI_ASSISTANT_MAXIMUM_SEARCH_ROUNDS)."


def _execute_and_record_tool_call(
    context: AnswerGenerationContext, answer_message_id: UUID, tool_use, returned_log_ids: set[str]
) -> dict[str, Any]:
    with context.reader_session_factory() as reader_session:
        try:
            start_read_only_transaction(reader_session)
            result = execute_investigation_tool(reader_session, context.tables, tool_use.tool_name, tool_use.tool_input)
        except Exception as database_error:
            # Délai dépassé (statement_timeout), droits refusés... : Claude est prévenu et peut reformuler.
            logger.warning("Recherche %s refusée par la base : %s", tool_use.tool_name, database_error)
            result = ToolExecutionResult(
                content_for_claude='{"erreur": "La base a refusé ou interrompu cette recherche (trop longue ?). '
                'Essaie des filtres plus précis ou compter_logs."}',
                is_error=True,
                error_message=f"Erreur base de données : {type(database_error).__name__}",
            )
        finally:
            reader_session.rollback()
    returned_log_ids.update(result.returned_log_ids)
    with context.writer_session_factory() as writer_session:
        repository.add_tool_call(
            writer_session,
            AiToolCall(
                message_id=answer_message_id,
                nom_outil=tool_use.tool_name[:64] or "inconnu",
                libelle=(result.readable_label or describe_tool_call_for_analyst(tool_use.tool_name, tool_use.tool_input))[:255],
                arguments=tool_use.tool_input if isinstance(tool_use.tool_input, dict) else None,
                nombre_resultats=result.result_count,
                identifiants_logs=result.returned_log_ids,
                duree_millisecondes=result.duration_milliseconds,
                message_erreur=result.error_message,
            ),
        )
        writer_session.commit()
    tool_result_block: dict[str, Any] = {
        "type": "tool_result",
        "tool_use_id": tool_use.tool_use_id,
        "content": result.content_for_claude,
    }
    if result.is_error:
        tool_result_block["is_error"] = True
    return tool_result_block


def _build_api_history(writer_session_factory: sessionmaker[Session], answer_message_id: UUID) -> list[dict[str, Any]]:
    """Conversation à envoyer : questions et échanges des réponses abouties, puis la nouvelle question."""
    with writer_session_factory() as writer_session:
        answer_message = repository.find_message(writer_session, answer_message_id)
        previous_messages = repository.list_previous_messages(
            writer_session, answer_message.conversation_id, answer_message.numero_ordre
        )
    api_messages: list[dict[str, Any]] = []
    for position, message in enumerate(previous_messages):
        if message.role != AiMessageRole.ANALYST.value:
            continue
        is_current_question = position == len(previous_messages) - 1
        following_answer = previous_messages[position + 1] if not is_current_question else None
        if not is_current_question and not _is_replayable_answer(following_answer):
            # Réponse en erreur : la question et son échec sont laissés de côté (l'historique reste cohérent).
            continue
        api_messages.append(
            {"role": "user", "content": build_question_with_context(message.contenu, _as_utc(message.created_at))}
        )
        if following_answer is not None:
            api_messages.extend(following_answer.contenu_api)
    if not api_messages or api_messages[-1]["role"] != "user":
        raise ValueError("La réponse à rédiger ne suit pas une question de l'analyste.")
    return api_messages


def _is_replayable_answer(message: AiMessage | None) -> bool:
    return (
        message is not None
        and message.role == AiMessageRole.ASSISTANT.value
        and message.statut == AiMessageStatus.DONE.value
        and bool(message.contenu_api)
    )


def _finish_answer(
    context: AnswerGenerationContext,
    answer_message_id: UUID,
    full_text: str,
    exchanged_api_messages: list[dict[str, Any]],
    usage: _AnswerUsage,
    returned_log_ids: set[str],
) -> None:
    cited_log_ids = list(dict.fromkeys(match.lower() for match in CITED_LOG_IDENTIFIER_REGEX.findall(full_text)))
    returned_log_ids_lower = {log_id.lower() for log_id in returned_log_ids}
    with context.writer_session_factory() as writer_session:
        message = repository.find_message(writer_session, answer_message_id)
        message.statut = AiMessageStatus.DONE.value
        message.contenu = full_text or "(Réponse vide.)"
        message.contenu_api = exchanged_api_messages
        message.modele = usage.model or context.settings.ai_assistant_model
        message.jetons_entree = usage.input_tokens
        message.jetons_sortie = usage.output_tokens
        message.references_verifiees = [log_id for log_id in cited_log_ids if log_id in returned_log_ids_lower]
        message.references_inconnues = [log_id for log_id in cited_log_ids if log_id not in returned_log_ids_lower]
        message.fin_traitement = context.clock()
        writer_session.commit()


def _fail_answer(
    context: AnswerGenerationContext,
    answer_message_id: UUID,
    fragment_writer: AnswerFragmentWriter,
    usage: _AnswerUsage,
    error_message: str,
) -> None:
    try:
        fragment_writer.flush_text()
    except Exception:
        logger.exception("Impossible d'écrire les derniers fragments de la réponse %s", answer_message_id)
    with context.writer_session_factory() as writer_session:
        message = repository.find_message(writer_session, answer_message_id)
        message.statut = AiMessageStatus.FAILED.value
        message.contenu = "".join(fragment_writer.full_text_parts).strip()
        message.message_erreur = error_message
        message.modele = usage.model or context.settings.ai_assistant_model
        message.jetons_entree = usage.input_tokens
        message.jetons_sortie = usage.output_tokens
        message.fin_traitement = context.clock()
        writer_session.commit()


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
