"""Routes HTTP JSON de l'assistant IA (sous /api/ia). Aucune logique métier ici : tout passe par `service.py`.

L'onglet IA de l'interface n'utilise pas ces routes (il appelle le service directement, comme les autres pages) ;
elles servent à un client externe ou à un futur frontend séparé. Même règle d'accès que le reste de l'API : aucune
authentification pour l'instant, API liée à 127.0.0.1 uniquement.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from backend.core.database import get_database_session
from backend.features.ai_assistant import service
from backend.features.ai_assistant.schemas import (
    AiAnswerProgressRead,
    AiAssistantStateRead,
    AiConversationRead,
    AiConversationSummaryRead,
    AiQuestionCreate,
    AiQuestionCreated,
    UserIdentifier,
)

ai_assistant_router = APIRouter(prefix="/ia", tags=["assistant_ia"])

DatabaseSession = Annotated[Session, Depends(get_database_session)]
UserIdentifierQuery = Annotated[UserIdentifier, Query(description="Identifiant du navigateur (cookie de l'onglet IA)")]


@ai_assistant_router.post("/questions", response_model=AiQuestionCreated, status_code=status.HTTP_201_CREATED)
def ask_question(database_session: DatabaseSession, question_to_create: AiQuestionCreate) -> AiQuestionCreated:
    """Dépose une question ; la réponse est rédigée par le worker et se suit avec /ia/reponses/{id}/progression."""
    return service.ask_question(database_session, question_to_create)


@ai_assistant_router.get("/conversations", response_model=list[AiConversationSummaryRead])
def list_conversations(
    database_session: DatabaseSession, identifiant_utilisateur: UserIdentifierQuery
) -> list[AiConversationSummaryRead]:
    return service.list_conversations(database_session, identifiant_utilisateur)


@ai_assistant_router.get("/conversations/{conversation_id}", response_model=AiConversationRead)
def read_conversation(
    database_session: DatabaseSession, conversation_id: UUID, identifiant_utilisateur: UserIdentifierQuery
) -> AiConversationRead:
    return service.read_conversation(database_session, conversation_id, identifiant_utilisateur)


@ai_assistant_router.get("/reponses/{message_id}/progression", response_model=AiAnswerProgressRead)
def read_answer_progress(
    database_session: DatabaseSession,
    message_id: UUID,
    identifiant_utilisateur: UserIdentifierQuery,
    apres: Annotated[int, Query(ge=0, description="Dernier fragment déjà reçu")] = 0,
) -> AiAnswerProgressRead:
    return service.read_answer_progress(database_session, message_id, identifiant_utilisateur, apres)


@ai_assistant_router.get("/etat", response_model=AiAssistantStateRead)
def read_assistant_state(
    database_session: DatabaseSession,
    identifiant_utilisateur: Annotated[UserIdentifier | None, Query()] = None,
) -> AiAssistantStateRead:
    return service.read_assistant_state(database_session, identifiant_utilisateur)
