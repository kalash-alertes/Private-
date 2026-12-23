"""Accès aux tables de l'assistant IA (conversations, messages, fragments, recherches, état du worker).

Deux appelants, deux comptes PostgreSQL :
- l'interface (service.py) : compte de l'application, comme le reste du site ;
- le worker (answer_generation.py, assistant_worker.py) : rôle `soc_ia_redacteur`, qui n'a de droits QUE sur ces
  tables. Les fonctions qu'il utilise sont regroupées en bas du fichier ; elles ne touchent aucune autre table.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from backend.features.ai_assistant.models import (
    AiAssistantServiceState,
    AiConversation,
    AiMessage,
    AiMessageFragment,
    AiMessageRole,
    AiMessageStatus,
    AiToolCall,
)

SERVICE_STATE_ROW_ID = 1


# --- Interface (compte de l'application) ---------------------------------------------------------------------------


def add_conversation(database_session: Session, conversation: AiConversation) -> AiConversation:
    database_session.add(conversation)
    database_session.flush()
    return conversation


def find_conversation(database_session: Session, conversation_id: UUID) -> AiConversation | None:
    return database_session.get(AiConversation, conversation_id)


def list_conversations_of_user(database_session: Session, user_identifier: str, row_limit: int) -> list[AiConversation]:
    statement = (
        select(AiConversation)
        .where(AiConversation.identifiant_utilisateur == user_identifier)
        .order_by(AiConversation.updated_at.desc(), AiConversation.created_at.desc())
        .limit(row_limit)
    )
    return list(database_session.scalars(statement))


def list_messages_of_conversation(database_session: Session, conversation_id: UUID) -> list[AiMessage]:
    statement = select(AiMessage).where(AiMessage.conversation_id == conversation_id).order_by(AiMessage.numero_ordre)
    return list(database_session.scalars(statement))


def find_message(database_session: Session, message_id: UUID) -> AiMessage | None:
    return database_session.get(AiMessage, message_id)


def find_next_message_order_number(database_session: Session, conversation_id: UUID) -> int:
    highest_order_number = database_session.scalar(
        select(func.max(AiMessage.numero_ordre)).where(AiMessage.conversation_id == conversation_id)
    )
    return (highest_order_number or 0) + 1


def add_message(database_session: Session, message: AiMessage) -> AiMessage:
    database_session.add(message)
    database_session.flush()
    return message


def count_analyst_questions(database_session: Session, conversation_id: UUID) -> int:
    return database_session.scalar(
        select(func.count())
        .select_from(AiMessage)
        .where(AiMessage.conversation_id == conversation_id, AiMessage.role == AiMessageRole.ANALYST.value)
    ) or 0


def has_unfinished_answer(database_session: Session, conversation_id: UUID) -> bool:
    return (
        database_session.scalar(
            select(func.count())
            .select_from(AiMessage)
            .where(
                AiMessage.conversation_id == conversation_id,
                AiMessage.statut.in_([AiMessageStatus.WAITING.value, AiMessageStatus.IN_PROGRESS.value]),
            )
        )
        or 0
    ) > 0


def count_questions_of_user_since(database_session: Session, user_identifier: str, since: datetime) -> int:
    return database_session.scalar(
        select(func.count())
        .select_from(AiMessage)
        .join(AiConversation, AiConversation.id == AiMessage.conversation_id)
        .where(
            AiConversation.identifiant_utilisateur == user_identifier,
            AiMessage.role == AiMessageRole.ANALYST.value,
            AiMessage.created_at >= since,
        )
    ) or 0


def sum_tokens_used_since(database_session: Session, since: datetime) -> int:
    return database_session.scalar(
        select(func.coalesce(func.sum(AiMessage.jetons_entree + AiMessage.jetons_sortie), 0)).where(
            AiMessage.created_at >= since
        )
    ) or 0


def list_fragments_after(
    database_session: Session, message_id: UUID, after_fragment_id: int, row_limit: int
) -> list[AiMessageFragment]:
    statement = (
        select(AiMessageFragment)
        .where(AiMessageFragment.message_id == message_id, AiMessageFragment.id > after_fragment_id)
        .order_by(AiMessageFragment.id)
        .limit(row_limit)
    )
    return list(database_session.scalars(statement))


def list_tool_calls_of_messages(database_session: Session, message_ids: list[UUID]) -> list[AiToolCall]:
    if not message_ids:
        return []
    statement = (
        select(AiToolCall).where(AiToolCall.message_id.in_(message_ids)).order_by(AiToolCall.created_at, AiToolCall.id)
    )
    return list(database_session.scalars(statement))


def find_service_state(database_session: Session) -> AiAssistantServiceState | None:
    return database_session.get(AiAssistantServiceState, SERVICE_STATE_ROW_ID)


def touch_conversation(database_session: Session, conversation: AiConversation, now: datetime) -> None:
    conversation.updated_at = now
    database_session.flush()


# --- Worker (rôle soc_ia_redacteur : droits limités aux tables ia_*) -------------------------------------------------


def claim_oldest_waiting_answer(database_session: Session, now: datetime) -> AiMessage | None:
    """Passe la plus ancienne réponse en attente à « en cours » et la retourne (None si la file est vide).

    FOR UPDATE SKIP LOCKED : deux workers ne prennent jamais la même réponse (sans effet sur SQLite, tests).
    """
    statement = (
        select(AiMessage)
        .where(AiMessage.statut == AiMessageStatus.WAITING.value, AiMessage.role == AiMessageRole.ASSISTANT.value)
        .order_by(AiMessage.created_at, AiMessage.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    message = database_session.scalars(statement).first()
    if message is None:
        return None
    message.statut = AiMessageStatus.IN_PROGRESS.value
    message.debut_traitement = now
    database_session.flush()
    return message


def list_previous_messages(database_session: Session, conversation_id: UUID, before_order_number: int) -> list[AiMessage]:
    statement = (
        select(AiMessage)
        .where(AiMessage.conversation_id == conversation_id, AiMessage.numero_ordre < before_order_number)
        .order_by(AiMessage.numero_ordre)
    )
    return list(database_session.scalars(statement))


def add_fragment(database_session: Session, message_id: UUID, fragment_type: str, content: str) -> None:
    database_session.add(AiMessageFragment(message_id=message_id, type=fragment_type, contenu=content))
    database_session.flush()


def add_tool_call(database_session: Session, tool_call: AiToolCall) -> None:
    database_session.add(tool_call)
    database_session.flush()


def fail_answers_left_in_progress(database_session: Session, started_before: datetime, now: datetime) -> int:
    """Réponses restées « en cours » (worker arrêté pendant la rédaction) : marquées en erreur, l'analyste peut reposer."""
    result = database_session.execute(
        update(AiMessage)
        .where(AiMessage.statut == AiMessageStatus.IN_PROGRESS.value, AiMessage.debut_traitement < started_before)
        .values(
            statut=AiMessageStatus.FAILED.value,
            message_erreur="Réponse interrompue (le service IA a redémarré). Reposez la question.",
            fin_traitement=now,
        )
    )
    return result.rowcount or 0


def save_service_state(
    database_session: Session,
    now: datetime,
    has_api_key: bool,
    model: str,
    can_synchronize_token: bool = False,
    token_expiration: datetime | None = None,
) -> None:
    state = database_session.get(AiAssistantServiceState, SERVICE_STATE_ROW_ID)
    if state is None:
        database_session.add(
            AiAssistantServiceState(
                id=SERVICE_STATE_ROW_ID,
                derniere_activite=now,
                claude_code_configure=has_api_key,
                modele=model,
                cle_synchronisable=can_synchronize_token,
                expiration_cle=token_expiration,
            )
        )
    else:
        state.derniere_activite = now
        state.claude_code_configure = has_api_key
        state.modele = model
        state.cle_synchronisable = can_synchronize_token
        state.expiration_cle = token_expiration
    database_session.flush()


def save_token_expiration(database_session: Session, token_expiration: datetime | None) -> None:
    """Met à jour la date d'expiration sans attendre le prochain signe de vie (après une copie du jeton)."""
    state = database_session.get(AiAssistantServiceState, SERVICE_STATE_ROW_ID)
    if state is not None:
        state.expiration_cle = token_expiration
        database_session.flush()
