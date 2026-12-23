"""Accès à la table `ia_demandes_connexion` (test de Claude et copie du jeton demandés par un administrateur).

L'interface crée et relit les demandes (compte de l'application) ; le worker les prend et les termine (rôle
`soc_ia_redacteur` : SELECT et UPDATE seulement).
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.features.ai_assistant.models import AiConnectionRequest, AiMessageStatus

UNFINISHED_STATUSES = (AiMessageStatus.WAITING.value, AiMessageStatus.IN_PROGRESS.value)


def add_connection_request(database_session: Session, connection_request: AiConnectionRequest) -> AiConnectionRequest:
    database_session.add(connection_request)
    database_session.flush()
    return connection_request


def find_connection_request(database_session: Session, request_id: UUID) -> AiConnectionRequest | None:
    return database_session.get(AiConnectionRequest, request_id)


def has_unfinished_connection_request(database_session: Session) -> bool:
    statement = select(AiConnectionRequest.id).where(AiConnectionRequest.statut.in_(UNFINISHED_STATUSES)).limit(1)
    return database_session.scalar(statement) is not None


def fail_unfinished_connection_requests(
    database_session: Session, created_before: datetime, now: datetime, error_message: str
) -> int:
    """Termine en erreur les demandes abandonnées (worker arrêté) : elles bloqueraient sinon les suivantes."""
    result = database_session.execute(
        update(AiConnectionRequest)
        .where(AiConnectionRequest.statut.in_(UNFINISHED_STATUSES), AiConnectionRequest.created_at < created_before)
        .values(statut=AiMessageStatus.FAILED.value, message_erreur=error_message, fin_traitement=now)
    )
    return result.rowcount or 0


def claim_oldest_waiting_connection_request(database_session: Session, now: datetime) -> AiConnectionRequest | None:
    """Passe la plus ancienne demande en attente à « en cours » et la retourne (None s'il n'y en a pas)."""
    statement = (
        select(AiConnectionRequest)
        .where(AiConnectionRequest.statut == AiMessageStatus.WAITING.value)
        .order_by(AiConnectionRequest.created_at, AiConnectionRequest.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    connection_request = database_session.scalars(statement).first()
    if connection_request is None:
        return None
    connection_request.statut = AiMessageStatus.IN_PROGRESS.value
    connection_request.debut_traitement = now
    database_session.flush()
    return connection_request
