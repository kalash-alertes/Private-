"""Traitement, dans le worker, des demandes de la page Paramètres > Accès à Claude (test, copie du jeton).

Le test est une vraie session Claude Code, sans aucun outil : Claude ne peut rien chercher dans la base. La copie du
jeton n'existe qu'en développement (`DevelopmentTokenFileSource`). Ni le jeton ni le message ne vont dans les journaux.
"""

import logging
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from backend.features.ai_assistant import claude_connection_repository, repository
from backend.features.ai_assistant.ai_assistant_settings import AiAssistantSettings
from backend.features.ai_assistant.models import AiConnectionRequest, AiConnectionRequestType, AiMessageStatus
from backend.integrations.claude_code.claude_code_session_client import (
    ClaudeCodeAnswerClient,
    ClaudeCodeAnswerRequest,
    ClaudeCodeToolOutcome,
    ClaudeCodeUnavailableError,
)
from backend.integrations.claude_code.development_token_file_source import DevelopmentTokenFileSource

logger = logging.getLogger("ia_worker")

CONNECTION_TEST_SYSTEM_PROMPT = (
    "Un administrateur vérifie que tu réponds. Réponds en français, brièvement, au message reçu. "
    "Tu n'as accès à aucune donnée de l'application pendant ce test."
)
# La réponse doit rester lisible dans la page.
MAXIMUM_STORED_ANSWER_LENGTH = 2_000
MISSING_TOKEN_MESSAGE = "Aucune clé Claude Code n'est configurée sur le serveur."
FIXED_TOKEN_MESSAGE = "Ce serveur utilise une clé fixe : il n'y a rien à synchroniser."
UNEXPECTED_ERROR_MESSAGE = "Erreur inattendue du service de l'assistant IA."


def process_connection_request(
    request_id: UUID,
    writer_session_factory: sessionmaker[Session],
    claude_client: ClaudeCodeAnswerClient | None,
    token_synchronization_source: DevelopmentTokenFileSource | None,
    settings: AiAssistantSettings,
) -> None:
    """Exécute une demande déjà passée à « en cours » et enregistre son résultat. Ne lève pas si Claude échoue."""
    with writer_session_factory() as writer_session:
        connection_request = claude_connection_repository.find_connection_request(writer_session, request_id)
        if connection_request is None:
            return
        request_type, message = connection_request.type, connection_request.message or ""
    # Aucune transaction ouverte pendant l'attente (jusqu'à une minute) : la base coupe les sessions inactives.
    answer, model, error_message = None, None, None
    try:
        if request_type == AiConnectionRequestType.CONNECTION_TEST.value:
            answer, model, error_message = _run_connection_test(message, claude_client, settings)
        else:
            error_message = _synchronize_token(token_synchronization_source)
    except Exception:
        logger.exception("Demande de connexion %s en échec.", request_id)
        error_message = UNEXPECTED_ERROR_MESSAGE
    with writer_session_factory() as writer_session:
        connection_request = claude_connection_repository.find_connection_request(writer_session, request_id)
        if connection_request is None:
            return
        _store_result(connection_request, answer, model, error_message)
        if token_synchronization_source is not None:
            repository.save_token_expiration(writer_session, token_synchronization_source.read_expiration())
        writer_session.commit()
    logger.info("Demande de connexion (%s) terminée : %s.", request_type, "échec" if error_message else "réussie")


def _run_connection_test(
    message: str, claude_client: ClaudeCodeAnswerClient | None, settings: AiAssistantSettings
) -> tuple[str | None, str | None, str | None]:
    """Retourne (réponse, modèle, cause d'échec)."""
    if claude_client is None:
        return None, None, MISSING_TOKEN_MESSAGE
    try:
        result = claude_client.generate_answer(
            ClaudeCodeAnswerRequest(
                model=settings.ai_assistant_model,
                effort="low",
                system_prompt=CONNECTION_TEST_SYSTEM_PROMPT,
                prompt=message,
                tools=(),
                maximum_turns=1,
            ),
            lambda _text: None,
            _refuse_tool,
        )
    except ClaudeCodeUnavailableError as unavailable_error:
        return None, None, str(unavailable_error)
    answer = result.text.strip()
    if not answer:
        return None, result.model, "Claude a répondu un texte vide."
    if len(answer) > MAXIMUM_STORED_ANSWER_LENGTH:
        answer = answer[: MAXIMUM_STORED_ANSWER_LENGTH - 1].rstrip() + "…"
    return answer, result.model, None


def _synchronize_token(token_synchronization_source: DevelopmentTokenFileSource | None) -> str | None:
    """Retourne la cause d'échec, ou None si le jeton a été recopié."""
    if token_synchronization_source is None:
        return FIXED_TOKEN_MESSAGE
    return token_synchronization_source.synchronize_now()


def _refuse_tool(_tool_name: str, _tool_input: dict) -> ClaudeCodeToolOutcome:
    return ClaudeCodeToolOutcome("Aucun outil pendant un test de connexion.", is_error=True)


def _store_result(
    connection_request: AiConnectionRequest, answer: str | None, model: str | None, error_message: str | None
) -> None:
    connection_request.statut = (AiMessageStatus.FAILED if error_message else AiMessageStatus.DONE).value
    connection_request.reponse = answer
    connection_request.modele = model
    connection_request.message_erreur = error_message
    connection_request.fin_traitement = datetime.now(UTC)
