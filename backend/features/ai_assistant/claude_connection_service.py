"""Règles de la page Paramètres > Accès à Claude, côté interface : demander un test ou une copie du jeton.

L'interface n'a ni le jeton ni accès à Claude (isolement du worker) : elle dépose une demande, que
`claude_connection_request_processing.py` traite dans le conteneur `ia_worker`, puis relit le résultat.
Une seule demande à la fois pour toute l'équipe : chaque test consomme le quota de l'abonnement.
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy.orm import Session

from backend.core.domain_errors import BusinessRuleViolationError, ResourceConflictError, ResourceNotFoundError
from backend.features.ai_assistant import claude_connection_repository, repository
from backend.features.ai_assistant.models import AiConnectionRequest, AiConnectionRequestType, AiMessageStatus
from backend.features.ai_assistant.schemas import AiConnectionRequestRead, ClaudeAccessStateRead, ConnectionTestCreate
from backend.features.ai_assistant.service import is_worker_heartbeat_recent

DEFAULT_CONNECTION_TEST_MESSAGE = "Réponds seulement par le mot : OK"
# Au-delà, la demande est considérée abandonnée. Plus long qu'un test ou qu'une copie du jeton (45 s) normaux.
ABANDONED_REQUEST_AGE = timedelta(minutes=3)
ABANDONED_REQUEST_MESSAGE = "Demande abandonnée : le service de l'assistant IA n'a pas répondu à temps."


def read_claude_access_state(database_session: Session, now: datetime | None = None) -> ClaudeAccessStateRead:
    """Ce qu'affiche la page : service en marche, jeton présent, copie possible, date d'expiration du jeton."""
    service_state = repository.find_service_state(database_session)
    if service_state is None:
        return ClaudeAccessStateRead(
            est_worker_actif=False, est_claude_code_configure=False, modele=None, cle_synchronisable=False, expiration_cle=None
        )
    return ClaudeAccessStateRead(
        est_worker_actif=is_worker_heartbeat_recent(service_state, now or datetime.now(UTC)),
        est_claude_code_configure=service_state.claude_code_configure,
        modele=service_state.modele,
        cle_synchronisable=service_state.cle_synchronisable,
        expiration_cle=service_state.expiration_cle,
    )


def request_connection_test(
    database_session: Session, test_to_create: ConnectionTestCreate, requested_by: str, now: datetime | None = None
) -> AiConnectionRequestRead:
    """Demande au worker d'envoyer un message à Claude (question par défaut si `message` est absent).

    Lève BusinessRuleViolationError (service arrêté), ResourceConflictError (une demande est déjà en cours).
    """
    return _create_connection_request(
        database_session,
        AiConnectionRequestType.CONNECTION_TEST,
        test_to_create.message or DEFAULT_CONNECTION_TEST_MESSAGE,
        requested_by,
        now or datetime.now(UTC),
    )


def request_token_synchronization(
    database_session: Session, requested_by: str, now: datetime | None = None
) -> AiConnectionRequestRead:
    """Demande au worker de faire recopier le jeton tout de suite. Lève aussi BusinessRuleViolationError si le jeton est fixe."""
    now = now or datetime.now(UTC)
    access_state = read_claude_access_state(database_session, now)
    if access_state.est_worker_actif and not access_state.cle_synchronisable:
        raise BusinessRuleViolationError("Ce serveur utilise une clé fixe : il n'y a rien à synchroniser.")
    return _create_connection_request(
        database_session, AiConnectionRequestType.TOKEN_SYNCHRONIZATION, None, requested_by, now
    )


def read_connection_request(database_session: Session, request_id: UUID) -> AiConnectionRequestRead:
    """État et résultat d'une demande. Lève ResourceNotFoundError si elle n'existe pas."""
    connection_request = claude_connection_repository.find_connection_request(database_session, request_id)
    if connection_request is None:
        raise ResourceNotFoundError("Demande introuvable.")
    return AiConnectionRequestRead.model_validate(connection_request)


def _create_connection_request(
    database_session: Session,
    request_type: AiConnectionRequestType,
    message: str | None,
    requested_by: str,
    now: datetime,
) -> AiConnectionRequestRead:
    if not read_claude_access_state(database_session, now).est_worker_actif:
        raise BusinessRuleViolationError("Le service de l'assistant IA est arrêté : relancez-le, puis recommencez.")
    claude_connection_repository.fail_unfinished_connection_requests(
        database_session, now - ABANDONED_REQUEST_AGE, now, ABANDONED_REQUEST_MESSAGE
    )
    if claude_connection_repository.has_unfinished_connection_request(database_session):
        raise ResourceConflictError("Une demande est déjà en cours : attendez son résultat.")
    connection_request = claude_connection_repository.add_connection_request(
        database_session,
        AiConnectionRequest(
            type=request_type.value,
            statut=AiMessageStatus.WAITING.value,
            message=message,
            demande_par=requested_by,
            created_at=now,
        ),
    )
    database_session.commit()
    return AiConnectionRequestRead.model_validate(connection_request)
