"""Rédaction d'une réponse par Claude Code : une session par question, avec nos seuls outils de recherche.

Exécuté par le worker, une réponse par thread. Déroulement :
1. la conversation (questions et réponses précédentes, en texte) et la nouvelle question forment la consigne ;
2. une session Claude Code est lancée (`backend/integrations/claude_code`) ; elle choisit ses recherches ;
3. chaque recherche demandée est annoncée (fragment « recherche »), exécutée avec le rôle PostgreSQL en lecture
   seule, tracée dans `ia_appels_outils`, et son résultat est rendu à Claude ;
4. le texte de Claude est écrit dans `ia_fragments_message` par paquets (FRAGMENT_FLUSH_INTERVAL_SECONDS /
   FRAGMENT_FLUSH_MAXIMUM_CHARACTERS) : chaque insertion déclenche un signal PostgreSQL (NOTIFY ia_fragment) que
   l'interface relaie au navigateur ;
5. fin de session = Claude a fini : la réponse passe « termine » (ou « erreur »), ce qui déclenche le signal
   NOTIFY ia_reponse_terminee ; l'interface récupère alors la réponse complète et l'envoie.
Les identifiants de logs cités ([log:…]) sont comparés à ceux réellement renvoyés par les recherches.
"""

import json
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
from backend.integrations.claude_code.claude_code_session_client import (
    ClaudeCodeAnswerClient,
    ClaudeCodeAnswerRequest,
    ClaudeCodeToolDefinition,
    ClaudeCodeToolOutcome,
    ClaudeCodeUnavailableError,
)

logger = logging.getLogger(__name__)

FRAGMENT_FLUSH_INTERVAL_SECONDS = 0.25
FRAGMENT_FLUSH_MAXIMUM_CHARACTERS = 400
# Taille maximale de l'historique rejoué (texte des échanges précédents), pour borner la consommation du quota.
CONVERSATION_HISTORY_MAXIMUM_CHARACTERS = 40_000
CITED_LOG_IDENTIFIER_REGEX = re.compile(r"\[log:([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\]")
TURN_LIMIT_NOTE = "Nombre maximal de recherches atteint pour cette réponse (AI_ASSISTANT_MAXIMUM_SEARCH_ROUNDS)."


@dataclass
class AnswerGenerationContext:
    writer_session_factory: sessionmaker[Session]
    reader_session_factory: sessionmaker[Session]
    claude_client: ClaudeCodeAnswerClient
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


def generate_answer(answer_message_id: UUID, context: AnswerGenerationContext) -> None:
    """Rédige la réponse `answer_message_id` (déjà passée « en cours » par le worker). Ne lève jamais : un échec est
    enregistré sur le message (statut « erreur » et message lisible) pour que l'analyste le voie."""
    fragment_writer = AnswerFragmentWriter(context.writer_session_factory, answer_message_id)
    returned_log_ids: set[str] = set()
    try:
        prompt = _build_prompt_with_history(context.writer_session_factory, answer_message_id)
        fragment_writer.add_event(AiMessageFragmentType.PROGRESS, "Claude Code analyse la question…")

        def run_tool(tool_name: str, tool_input: dict[str, Any]) -> ClaudeCodeToolOutcome:
            # Le texte déjà reçu est écrit avant l'annonce : l'ordre affiché suit l'ordre réel.
            fragment_writer.add_event(AiMessageFragmentType.SEARCH, describe_tool_call_for_analyst(tool_name, tool_input))
            outcome = _execute_and_record_tool_call(context, answer_message_id, tool_name, tool_input, returned_log_ids)
            fragment_writer.add_event(AiMessageFragmentType.PROGRESS, "Analyse des résultats…")
            return outcome

        session_result = context.claude_client.generate_answer(
            ClaudeCodeAnswerRequest(
                model=context.settings.ai_assistant_model,
                effort=context.settings.ai_assistant_effort,
                system_prompt=ASSISTANT_SYSTEM_PROMPT,
                prompt=prompt,
                tools=[
                    ClaudeCodeToolDefinition(definition["name"], definition["description"], definition["input_schema"])
                    for definition in build_tool_definitions_for_claude()
                ],
                # Un tour par recherche, plus le tour de rédaction finale.
                maximum_turns=max(context.settings.ai_assistant_maximum_search_rounds, 1) + 1,
            ),
            fragment_writer.add_text,
            run_tool,
        )
        fragment_writer.flush_text()
        full_text = "".join(fragment_writer.full_text_parts).strip()
        if session_result.is_turn_limit_reached:
            fragment_writer.add_event(AiMessageFragmentType.TEXT, f"\n\n_{TURN_LIMIT_NOTE}_")
            full_text = f"{full_text}\n\n_{TURN_LIMIT_NOTE}_".strip()
        _finish_answer(context, answer_message_id, full_text, session_result, returned_log_ids)
    except ClaudeCodeUnavailableError as unavailable_error:
        _fail_answer(context, answer_message_id, fragment_writer, str(unavailable_error))
    except Exception:
        logger.exception("Échec inattendu pendant la rédaction de la réponse %s", answer_message_id)
        _fail_answer(
            context, answer_message_id, fragment_writer,
            "Erreur interne de l'assistant IA pendant la rédaction. Réessayez ; si le problème persiste, prévenez un administrateur.",
        )


def _execute_and_record_tool_call(
    context: AnswerGenerationContext,
    answer_message_id: UUID,
    tool_name: str,
    tool_input: dict[str, Any],
    returned_log_ids: set[str],
) -> ClaudeCodeToolOutcome:
    with context.reader_session_factory() as reader_session:
        try:
            start_read_only_transaction(reader_session)
            result = execute_investigation_tool(reader_session, context.tables, tool_name, tool_input)
        except Exception as database_error:
            # Délai dépassé (statement_timeout), droits refusés... : Claude est prévenu et peut reformuler.
            logger.warning("Recherche %s refusée par la base : %s", tool_name, type(database_error).__name__)
            result = ToolExecutionResult(
                content_for_claude=json.dumps(
                    {"erreur": "La base a refusé ou interrompu cette recherche (trop longue ?). "
                     "Essaie des filtres plus précis ou compter_logs."},
                    ensure_ascii=False,
                ),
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
                nom_outil=tool_name[:64] or "inconnu",
                libelle=(result.readable_label or describe_tool_call_for_analyst(tool_name, tool_input))[:255],
                arguments=tool_input if isinstance(tool_input, dict) else None,
                nombre_resultats=result.result_count,
                identifiants_logs=result.returned_log_ids,
                duree_millisecondes=result.duration_milliseconds,
                message_erreur=result.error_message,
            ),
        )
        writer_session.commit()
    return ClaudeCodeToolOutcome(content_for_claude=result.content_for_claude, is_error=result.is_error)


def _build_prompt_with_history(writer_session_factory: sessionmaker[Session], answer_message_id: UUID) -> str:
    """Consigne envoyée à Claude Code : échanges précédents réussis (texte), puis la nouvelle question datée.

    Chaque session Claude Code est neuve (rien n'est gardé sur le disque du conteneur) : l'historique est rejoué en
    texte. Les paires question / réponse en erreur sont omises ; l'historique le plus ancien est coupé au besoin.
    """
    with writer_session_factory() as writer_session:
        answer_message = repository.find_message(writer_session, answer_message_id)
        previous_messages = repository.list_previous_messages(
            writer_session, answer_message.conversation_id, answer_message.numero_ordre
        )
    if not previous_messages or previous_messages[-1].role != AiMessageRole.ANALYST.value:
        raise ValueError("La réponse à rédiger ne suit pas une question de l'analyste.")
    current_question = previous_messages[-1]
    earlier_messages = previous_messages[:-1]
    exchanges: list[str] = []
    for position, message in enumerate(earlier_messages):
        if message.role != AiMessageRole.ANALYST.value:
            continue
        following_answer = earlier_messages[position + 1] if position + 1 < len(earlier_messages) else None
        if not _is_replayable_answer(following_answer):
            continue
        exchanges.append(f"Question de l'analyste :\n{message.contenu}\n\nTa réponse :\n{following_answer.contenu}")
    history_text = "\n\n---\n\n".join(exchanges)
    if len(history_text) > CONVERSATION_HISTORY_MAXIMUM_CHARACTERS:
        history_text = "[…début de la conversation coupé…]\n" + history_text[-CONVERSATION_HISTORY_MAXIMUM_CHARACTERS:]
    question_text = build_question_with_context(current_question.contenu, _as_utc(current_question.created_at))
    if not history_text:
        return question_text
    return (
        "<conversation_precedente>\n" + history_text + "\n</conversation_precedente>\n\n"
        "Nouvelle question de l'analyste (réponds à celle-ci) :\n" + question_text
    )


def _is_replayable_answer(message: AiMessage | None) -> bool:
    return (
        message is not None
        and message.role == AiMessageRole.ASSISTANT.value
        and message.statut == AiMessageStatus.DONE.value
        and bool(message.contenu)
    )


def _finish_answer(context, answer_message_id: UUID, full_text: str, session_result, returned_log_ids: set[str]) -> None:
    cited_log_ids = list(dict.fromkeys(match.lower() for match in CITED_LOG_IDENTIFIER_REGEX.findall(full_text)))
    returned_log_ids_lower = {log_id.lower() for log_id in returned_log_ids}
    with context.writer_session_factory() as writer_session:
        message = repository.find_message(writer_session, answer_message_id)
        message.statut = AiMessageStatus.DONE.value
        message.contenu = full_text or "(Réponse vide.)"
        # Trace de la session (diagnostic). Rien n'est rejoué tel quel : l'historique est reconstruit en texte.
        message.contenu_api = {
            "moteur": "claude_code",
            "session": session_result.session_id,
            "tours": session_result.turn_count,
            "recherches": session_result.tool_names_used,
        }
        message.modele = session_result.model or context.settings.ai_assistant_model
        message.jetons_entree = session_result.input_tokens
        message.jetons_sortie = session_result.output_tokens
        message.references_verifiees = [log_id for log_id in cited_log_ids if log_id in returned_log_ids_lower]
        message.references_inconnues = [log_id for log_id in cited_log_ids if log_id not in returned_log_ids_lower]
        message.fin_traitement = context.clock()
        writer_session.commit()


def _fail_answer(context, answer_message_id: UUID, fragment_writer: AnswerFragmentWriter, error_message: str) -> None:
    try:
        fragment_writer.flush_text()
    except Exception:
        logger.exception("Impossible d'écrire les derniers fragments de la réponse %s", answer_message_id)
    with context.writer_session_factory() as writer_session:
        message = repository.find_message(writer_session, answer_message_id)
        message.statut = AiMessageStatus.FAILED.value
        message.contenu = "".join(fragment_writer.full_text_parts).strip()
        message.message_erreur = error_message
        message.modele = context.settings.ai_assistant_model
        message.fin_traitement = context.clock()
        writer_session.commit()


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
