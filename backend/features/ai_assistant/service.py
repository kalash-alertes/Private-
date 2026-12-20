"""Règles métier de l'assistant IA côté interface : poser une question, lire une conversation, suivre une réponse.

Le service n'appelle jamais Claude : il dépose la question et une réponse « en attente » dans la base, que le worker
(`assistant_worker.py`, conteneur `ia_worker`) traite. Il vérifie avant cela les garde-fous de coût :
une seule réponse en cours par conversation, un nombre de questions par heure et par utilisateur, un budget de jetons
par jour pour toute l'équipe (toutes les questions consomment le quota d'un seul abonnement Claude).
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy.orm import Session

from backend.core.domain_errors import BusinessRuleViolationError, ResourceConflictError, ResourceNotFoundError
from backend.features.ai_assistant import repository
from backend.features.ai_assistant.ai_assistant_settings import AiAssistantSettings, get_ai_assistant_settings
from backend.features.ai_assistant.models import (
    FINISHED_AI_MESSAGE_STATUSES,
    AiConversation,
    AiMessage,
    AiMessageRole,
    AiMessageStatus,
)
from backend.features.ai_assistant.schemas import (
    AiAnswerProgressRead,
    AiAssistantStateRead,
    AiConversationRead,
    AiConversationSummaryRead,
    AiMessageFragmentRead,
    AiMessageRead,
    AiQuestionCreate,
    AiQuestionCreated,
    AiToolCallRead,
)

CONVERSATION_TITLE_MAXIMUM_LENGTH = 80
CONVERSATIONS_LISTED_MAXIMUM = 50
FRAGMENTS_READ_PER_CALL_MAXIMUM = 500
# Au-delà de ce délai sans signe de vie, le worker est considéré arrêté (il en donne un toutes les 5 s environ).
WORKER_HEARTBEAT_MAXIMUM_AGE = timedelta(seconds=30)


def ask_question(
    database_session: Session,
    question_to_create: AiQuestionCreate,
    settings: AiAssistantSettings | None = None,
    now: datetime | None = None,
) -> AiQuestionCreated:
    """Enregistre la question et une réponse en attente (nouvelle conversation si `conversation_id` est absent).

    Lève BusinessRuleViolationError (question trop longue, quota ou budget atteint, conversation trop longue),
    ResourceNotFoundError (conversation inconnue ou d'un autre utilisateur), ResourceConflictError (une réponse est
    déjà en cours dans cette conversation).
    """
    settings = settings or get_ai_assistant_settings()
    now = now or datetime.now(UTC)
    question_text = question_to_create.question
    if len(question_text) > settings.ai_assistant_maximum_question_length:
        raise BusinessRuleViolationError(
            f"Question trop longue ({len(question_text)} caractères, maximum "
            f"{settings.ai_assistant_maximum_question_length})."
        )
    _check_usage_limits(database_session, question_to_create.identifiant_utilisateur, settings, now)

    if question_to_create.conversation_id is None:
        conversation = repository.add_conversation(
            database_session,
            AiConversation(
                identifiant_utilisateur=question_to_create.identifiant_utilisateur,
                nom_affiche=question_to_create.nom_affiche or None,
                titre=_build_conversation_title(question_text),
                created_at=now,
                updated_at=now,
            ),
        )
    else:
        conversation = _find_conversation_of_user(
            database_session, question_to_create.conversation_id, question_to_create.identifiant_utilisateur
        )
        if repository.has_unfinished_answer(database_session, conversation.id):
            raise ResourceConflictError("Une réponse est déjà en cours de rédaction dans cette conversation.")
        if (
            settings.ai_assistant_maximum_questions_per_conversation
            and repository.count_analyst_questions(database_session, conversation.id)
            >= settings.ai_assistant_maximum_questions_per_conversation
        ):
            raise BusinessRuleViolationError(
                "Cette conversation a atteint sa longueur maximale : ouvrez une nouvelle conversation "
                "(tout l'historique est renvoyé à Claude à chaque question, ce qui coûte de plus en plus cher)."
            )
        repository.touch_conversation(database_session, conversation, now)

    order_number = repository.find_next_message_order_number(database_session, conversation.id)
    question_message = repository.add_message(
        database_session,
        AiMessage(
            conversation_id=conversation.id,
            numero_ordre=order_number,
            role=AiMessageRole.ANALYST.value,
            statut=AiMessageStatus.DONE.value,
            contenu=question_text,
            created_at=now,
            fin_traitement=now,
        ),
    )
    answer_message = repository.add_message(
        database_session,
        AiMessage(
            conversation_id=conversation.id,
            numero_ordre=order_number + 1,
            role=AiMessageRole.ASSISTANT.value,
            statut=AiMessageStatus.WAITING.value,
            contenu="",
            created_at=now,
        ),
    )
    database_session.commit()
    return AiQuestionCreated(
        conversation_id=conversation.id, question_message_id=question_message.id, reponse_message_id=answer_message.id
    )


def list_conversations(database_session: Session, user_identifier: str) -> list[AiConversationSummaryRead]:
    """Conversations de cet utilisateur (navigateur), les plus récemment utilisées d'abord."""
    conversations = repository.list_conversations_of_user(database_session, user_identifier, CONVERSATIONS_LISTED_MAXIMUM)
    return [AiConversationSummaryRead.model_validate(conversation) for conversation in conversations]


def read_conversation(database_session: Session, conversation_id: UUID, user_identifier: str) -> AiConversationRead:
    """Une conversation avec tous ses messages et les recherches faites pour chaque réponse."""
    conversation = _find_conversation_of_user(database_session, conversation_id, user_identifier)
    messages = repository.list_messages_of_conversation(database_session, conversation.id)
    tool_calls = repository.list_tool_calls_of_messages(database_session, [message.id for message in messages])
    tool_calls_by_message_id: dict[UUID, list[AiToolCallRead]] = {}
    for tool_call in tool_calls:
        tool_calls_by_message_id.setdefault(tool_call.message_id, []).append(_build_tool_call_read(tool_call))
    return AiConversationRead(
        id=conversation.id,
        titre=conversation.titre,
        created_at=conversation.created_at,
        updated_at=conversation.updated_at,
        messages=[_build_message_read(message, tool_calls_by_message_id.get(message.id, [])) for message in messages],
    )


def read_answer_progress(
    database_session: Session, message_id: UUID, user_identifier: str, after_fragment_id: int
) -> AiAnswerProgressRead:
    """Fragments écrits depuis `after_fragment_id` ; la réponse complète quand elle est finie."""
    message = repository.find_message(database_session, message_id)
    if message is None or message.role != AiMessageRole.ASSISTANT.value:
        raise ResourceNotFoundError("Réponse introuvable.")
    _find_conversation_of_user(database_session, message.conversation_id, user_identifier)
    fragments = repository.list_fragments_after(
        database_session, message.id, after_fragment_id, FRAGMENTS_READ_PER_CALL_MAXIMUM
    )
    final_message = None
    # La réponse finale n'est envoyée qu'une fois tous les fragments lus : rien ne se perd à l'affichage.
    if message.statut in FINISHED_AI_MESSAGE_STATUSES and len(fragments) < FRAGMENTS_READ_PER_CALL_MAXIMUM:
        tool_calls = repository.list_tool_calls_of_messages(database_session, [message.id])
        final_message = _build_message_read(message, [_build_tool_call_read(tool_call) for tool_call in tool_calls])
    return AiAnswerProgressRead(
        message_id=message.id,
        statut=message.statut,
        fragments=[AiMessageFragmentRead.model_validate(fragment) for fragment in fragments],
        message_final=final_message,
    )


def read_assistant_state(
    database_session: Session,
    user_identifier: str | None,
    settings: AiAssistantSettings | None = None,
    now: datetime | None = None,
) -> AiAssistantStateRead:
    """Le worker tourne-t-il, a-t-il une clé, que reste-t-il comme quota ? Pour le bandeau de l'onglet IA."""
    settings = settings or get_ai_assistant_settings()
    now = now or datetime.now(UTC)
    service_state = repository.find_service_state(database_session)
    is_worker_active = service_state is not None and now - _as_utc(service_state.derniere_activite) <= WORKER_HEARTBEAT_MAXIMUM_AGE
    is_claude_code_configured = bool(service_state and service_state.claude_code_configure)

    remaining_questions = None
    if user_identifier and settings.ai_assistant_questions_per_hour_per_user:
        asked_last_hour = repository.count_questions_of_user_since(database_session, user_identifier, now - timedelta(hours=1))
        remaining_questions = max(settings.ai_assistant_questions_per_hour_per_user - asked_last_hour, 0)
    remaining_tokens = None
    if settings.ai_assistant_daily_token_budget:
        used_tokens = repository.sum_tokens_used_since(database_session, _start_of_utc_day(now))
        remaining_tokens = max(settings.ai_assistant_daily_token_budget - used_tokens, 0)

    if not is_worker_active:
        message = (
            "Le service IA (conteneur ia_worker) ne répond pas : les questions attendront son redémarrage. "
            "Commande : docker compose up -d ia_worker"
        )
    elif not is_claude_code_configured:
        message = (
            "Claude Code n'est pas encore connecté à l'abonnement Claude (aucune clé API n'est utilisée). "
            "L'administrateur lance « claude setup-token » dans son terminal, colle le jeton d'abonnement obtenu dans "
            "CLAUDE_CODE_OAUTH_TOKEN (.env), puis relance ia_worker."
        )
    elif remaining_tokens == 0:
        message = "Budget de jetons du jour épuisé (AI_ASSISTANT_DAILY_TOKEN_BUDGET) : réessayer demain."
    else:
        message = f"Assistant prêt (Claude Code, {service_state.modele})."
    return AiAssistantStateRead(
        est_disponible=is_worker_active and is_claude_code_configured and remaining_tokens != 0,
        est_worker_actif=is_worker_active,
        est_claude_code_configure=is_claude_code_configured,
        modele=service_state.modele if service_state else None,
        message=message,
        questions_restantes_cette_heure=remaining_questions,
        budget_jetons_restant_aujourd_hui=remaining_tokens,
    )


def _check_usage_limits(database_session: Session, user_identifier: str, settings: AiAssistantSettings, now: datetime) -> None:
    if settings.ai_assistant_questions_per_hour_per_user:
        asked_last_hour = repository.count_questions_of_user_since(database_session, user_identifier, now - timedelta(hours=1))
        if asked_last_hour >= settings.ai_assistant_questions_per_hour_per_user:
            raise BusinessRuleViolationError(
                f"Limite de {settings.ai_assistant_questions_per_hour_per_user} questions par heure atteinte : "
                "réessayer un peu plus tard."
            )
    if settings.ai_assistant_daily_token_budget:
        used_tokens = repository.sum_tokens_used_since(database_session, _start_of_utc_day(now))
        if used_tokens >= settings.ai_assistant_daily_token_budget:
            raise BusinessRuleViolationError(
                "Budget de jetons du jour épuisé pour l'équipe (AI_ASSISTANT_DAILY_TOKEN_BUDGET) : réessayer demain."
            )


def _find_conversation_of_user(database_session: Session, conversation_id: UUID, user_identifier: str) -> AiConversation:
    """Une conversation d'un autre navigateur est traitée comme inexistante (on ne révèle pas qu'elle existe)."""
    conversation = repository.find_conversation(database_session, conversation_id)
    if conversation is None or conversation.identifiant_utilisateur != user_identifier:
        raise ResourceNotFoundError("Conversation introuvable.")
    return conversation


def _build_conversation_title(question_text: str) -> str:
    single_line_question = " ".join(question_text.split())
    if len(single_line_question) <= CONVERSATION_TITLE_MAXIMUM_LENGTH:
        return single_line_question
    return single_line_question[: CONVERSATION_TITLE_MAXIMUM_LENGTH - 1].rstrip() + "…"


def _build_message_read(message: AiMessage, tool_calls: list[AiToolCallRead]) -> AiMessageRead:
    return AiMessageRead(
        id=message.id,
        numero_ordre=message.numero_ordre,
        role=message.role,
        statut=message.statut,
        contenu=message.contenu,
        message_erreur=message.message_erreur,
        modele=message.modele,
        jetons_entree=message.jetons_entree,
        jetons_sortie=message.jetons_sortie,
        references_verifiees=list(message.references_verifiees or []),
        references_inconnues=list(message.references_inconnues or []),
        recherches=tool_calls,
        created_at=message.created_at,
        fin_traitement=message.fin_traitement,
    )


def _build_tool_call_read(tool_call) -> AiToolCallRead:
    return AiToolCallRead(
        nom_outil=tool_call.nom_outil,
        libelle=tool_call.libelle or tool_call.nom_outil,
        arguments=tool_call.arguments,
        nombre_resultats=tool_call.nombre_resultats,
        duree_millisecondes=tool_call.duree_millisecondes,
        message_erreur=tool_call.message_erreur,
    )


def _start_of_utc_day(now: datetime) -> datetime:
    return _as_utc(now).replace(hour=0, minute=0, second=0, microsecond=0)


def _as_utc(value: datetime) -> datetime:
    """SQLite (tests) relit parfois les dates sans fuseau : elles sont en UTC par convention du projet."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
