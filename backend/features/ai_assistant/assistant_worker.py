"""Worker de l'assistant IA (conteneur `ia_worker`) : prend les réponses en attente dans la base et les fait rédiger.

Lancement : `python -m backend.features.ai_assistant.assistant_worker` (docker-compose.yml, service ia_worker).

Isolement (voir docs/technical/ai_assistant.md) : ce processus tourne dans un conteneur séparé, sans port ouvert,
système de fichiers en lecture seule, aucun privilège Linux. Il n'a que deux connexions à la base :
- `AI_WRITER_DATABASE_URL` (rôle soc_ia_redacteur) : lire/écrire les seules tables ia_* ;
- `AI_READER_DATABASE_URL` (rôle soc_ia_lecteur) : lire les vues du schéma ia_lecture, pour les recherches de Claude.
Il ne reçoit jamais le compte propriétaire de la base (DATABASE_URL).

Réveil : le worker écoute le signal PostgreSQL `ia_nouvelle_question` (LISTEN, déclencheur de la migration 0006) et
lance une session Claude Code dès qu'une question arrive. Une relecture de la file toutes les
QUEUE_FALLBACK_POLL_INTERVAL_SECONDS sert de secours (signal perdu, réponse terminée qui libère une place).
Plusieurs réponses peuvent être rédigées en même temps (AI_ASSISTANT_CONCURRENT_ANSWERS threads) ; la base sert de
file d'attente (SELECT ... FOR UPDATE SKIP LOCKED).

Moteur : Claude Code, connecté avec l'abonnement Claude (CLAUDE_CODE_OAUTH_TOKEN). Aucune clé API.
"""

import contextlib
import logging
import signal
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from backend.features.ai_assistant import claude_connection_repository, repository
from backend.features.ai_assistant.ai_assistant_settings import AiAssistantSettings, get_ai_assistant_settings
from backend.features.ai_assistant.answer_generation import AnswerGenerationContext, generate_answer
from backend.features.ai_assistant.claude_connection_request_processing import process_connection_request
from backend.features.ai_assistant.investigation_query_repository import build_investigation_tables
from backend.features.ai_assistant.models import AiMessageStatus
from backend.features.ai_assistant.database_signals import (
    CONNECTION_REQUEST_SIGNAL_CHANNEL,
    QUESTION_SIGNAL_CHANNEL,
    PostgresqlSignalListener,
    build_postgresql_connection_string,
)
from backend.integrations.claude_code.claude_code_session_client import (
    ClaudeAgentSdkAnswerClient,
    ClaudeCodeAnswerClient,
    FixedClaudeCodeToken,
)
from backend.integrations.claude_code.development_token_file_source import DevelopmentTokenFileSource

logger = logging.getLogger("ia_worker")

QUEUE_FALLBACK_POLL_INTERVAL_SECONDS = 2.0
HEARTBEAT_INTERVAL_SECONDS = 5.0
SHUTDOWN_GRACE_PERIOD_SECONDS = 30.0
# Copie du jeton demandée à la main : plus patiente que la copie automatique, car le script Windows peut devoir relancer
# Claude Code pour renouveler la session.
MANUAL_TOKEN_SYNCHRONIZATION_WAIT_SECONDS = 45.0
INTERRUPTED_CONNECTION_REQUEST_MESSAGE = "Demande interrompue : le service de l'assistant IA a redémarré. Recommencez."
HEARTBEAT_FILE_PATH = Path("/tmp/ia_worker_heartbeat")
# Montré à l'utilisateur : langage simple. La consigne technique (« claude setup-token », CLAUDE_CODE_OAUTH_TOKEN dans
# le .env, relance d'ia_worker) est écrite au démarrage dans les journaux du worker et dans docs/technical.
MISSING_CLAUDE_CODE_TOKEN_ERROR_MESSAGE = "L'assistant IA n'est pas encore configuré. Prévenez un administrateur."


class AssistantWorker:
    """Boucle du worker, découpée en itérations pour être testable sans thread ni réseau."""

    def __init__(
        self,
        settings: AiAssistantSettings,
        writer_session_factory: sessionmaker[Session],
        reader_session_factory: sessionmaker[Session],
        claude_client: ClaudeCodeAnswerClient | None,
        question_signal_listener: PostgresqlSignalListener | None = None,
        token_synchronization_source: DevelopmentTokenFileSource | None = None,
    ) -> None:
        self._settings = settings
        self._writer_session_factory = writer_session_factory
        self._claude_client = claude_client
        self._question_signal_listener = question_signal_listener
        self._token_synchronization_source = token_synchronization_source
        self._answer_context = (
            AnswerGenerationContext(
                writer_session_factory=writer_session_factory,
                reader_session_factory=reader_session_factory,
                claude_client=claude_client,
                tables=build_investigation_tables(settings.readonly_views_schema_or_none),
                settings=settings,
            )
            if claude_client is not None
            else None
        )
        self._executor = ThreadPoolExecutor(
            max_workers=max(settings.ai_assistant_concurrent_answers, 1), thread_name_prefix="reponse_ia"
        )
        self._running_answers: set[Future] = set()
        # Fil séparé : une copie du jeton peut attendre 45 s, sans retarder les réponses aux analystes.
        self._connection_request_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="demande_connexion")
        self._running_connection_request: Future | None = None
        self._last_heartbeat_at = 0.0
        self.stop_requested = threading.Event()

    def recover_answers_interrupted_by_previous_run(self) -> int:
        """Au démarrage : toute réponse « en cours » appartenait au processus précédent, arrêté pendant la rédaction."""
        now = datetime.now(UTC)
        with self._writer_session_factory() as writer_session:
            failed_count = repository.fail_answers_left_in_progress(writer_session, now + timedelta(seconds=1), now)
            claude_connection_repository.fail_unfinished_connection_requests(
                writer_session, now + timedelta(seconds=1), now, INTERRUPTED_CONNECTION_REQUEST_MESSAGE
            )
            writer_session.commit()
        if failed_count:
            logger.warning("%s réponse(s) interrompue(s) par l'arrêt précédent marquée(s) en erreur.", failed_count)
        return failed_count

    def run_one_iteration(self) -> int:
        """Signe de vie si besoin, puis lance autant de réponses en attente que de places libres. Retourne le nombre lancé."""
        self._send_heartbeat_if_due()
        self._start_waiting_connection_request()
        self._running_answers = {future for future in self._running_answers if not future.done()}
        started_count = 0
        while len(self._running_answers) < max(self._settings.ai_assistant_concurrent_answers, 1):
            with self._writer_session_factory() as writer_session:
                answer_message = repository.claim_oldest_waiting_answer(writer_session, datetime.now(UTC))
                if answer_message is None:
                    writer_session.commit()
                    break
                if self._answer_context is None:
                    answer_message.statut = AiMessageStatus.FAILED.value
                    answer_message.message_erreur = MISSING_CLAUDE_CODE_TOKEN_ERROR_MESSAGE
                    logger.warning(
                        "Question refusée : Claude Code n'est pas connecté. Lancer « claude setup-token », mettre le "
                        "jeton dans CLAUDE_CODE_OAUTH_TOKEN (.env), puis relancer ia_worker."
                    )
                    answer_message.fin_traitement = datetime.now(UTC)
                    writer_session.commit()
                    continue
                answer_message_id = answer_message.id
                writer_session.commit()
            logger.info("Rédaction de la réponse %s", answer_message_id)
            self._running_answers.add(self._executor.submit(generate_answer, answer_message_id, self._answer_context))
            started_count += 1
        return started_count

    def _start_waiting_connection_request(self) -> None:
        """Lance la demande d'un administrateur (test, copie du jeton), une seule à la fois."""
        if self._running_connection_request is not None and not self._running_connection_request.done():
            return
        with self._writer_session_factory() as writer_session:
            connection_request = claude_connection_repository.claim_oldest_waiting_connection_request(
                writer_session, datetime.now(UTC)
            )
            request_id = connection_request.id if connection_request is not None else None
            writer_session.commit()
        if request_id is not None:
            self._running_connection_request = self._connection_request_executor.submit(
                process_connection_request,
                request_id,
                self._writer_session_factory,
                self._claude_client,
                self._token_synchronization_source,
                self._settings,
            )

    def wait_for_running_answers(self, timeout_seconds: float) -> None:
        deadline = time.monotonic() + timeout_seconds
        for future in list(self._running_answers):
            remaining_seconds = deadline - time.monotonic()
            if remaining_seconds <= 0:
                break
            try:
                future.result(timeout=remaining_seconds)
            except Exception:
                logger.exception("Une réponse s'est terminée par une erreur pendant l'arrêt du worker.")
        self._executor.shutdown(wait=False, cancel_futures=True)
        self._connection_request_executor.shutdown(wait=False, cancel_futures=True)

    def run_forever(self) -> None:
        # Base pas encore prête ou comptes IA sans mot de passe : on réessaie au lieu de quitter (le conteneur reste
        # « en bonne santé » d'après son fichier de signe de vie seulement quand la base répond).
        while not self.stop_requested.is_set():
            try:
                self.recover_answers_interrupted_by_previous_run()
                break
            except Exception as database_error:
                logger.error(
                    "Base inaccessible pour le worker IA (%s). Vérifier AI_DATABASE_READER_PASSWORD et "
                    "AI_DATABASE_WRITER_PASSWORD dans le .env, puis relancer le backend. Nouvel essai dans 15 s.",
                    type(database_error).__name__,
                )
                self.stop_requested.wait(15)
        logger.info(
            "Worker IA prêt : Claude Code (modèle %s), %s réponse(s) en parallèle, jeton d'abonnement %s, signaux %s.",
            self._settings.ai_assistant_model,
            self._settings.ai_assistant_concurrent_answers,
            "présent" if self._claude_client is not None else "ABSENT",
            "PostgreSQL" if self._question_signal_listener is not None else "indisponibles (relecture périodique)",
        )
        while not self.stop_requested.is_set():
            try:
                self.run_one_iteration()
            except Exception:
                # Base momentanément indisponible, par exemple : on réessaie au tour suivant.
                logger.exception("Tour du worker IA en échec ; nouvel essai dans quelques secondes.")
                self.stop_requested.wait(HEARTBEAT_INTERVAL_SECONDS)
            self.wait_for_question_signal(QUEUE_FALLBACK_POLL_INTERVAL_SECONDS)
        if self._question_signal_listener is not None:
            self._question_signal_listener.close()
        logger.info("Arrêt demandé : fin des réponses en cours (%s s au plus).", SHUTDOWN_GRACE_PERIOD_SECONDS)
        self.wait_for_running_answers(SHUTDOWN_GRACE_PERIOD_SECONDS)

    def wait_for_question_signal(self, timeout_seconds: float) -> None:
        """Attend le signal « nouvelle question » (ou la fin du délai de secours, ou l'arrêt)."""
        if self._question_signal_listener is None:
            self.stop_requested.wait(timeout_seconds)
            return
        received_signals = self._question_signal_listener.wait_for_signals(timeout_seconds)
        if received_signals:
            logger.info("Signal reçu : %s nouvelle(s) demande(s) à traiter.", len(received_signals))

    def _send_heartbeat_if_due(self) -> None:
        if time.monotonic() - self._last_heartbeat_at < HEARTBEAT_INTERVAL_SECONDS:
            return
        with self._writer_session_factory() as writer_session:
            repository.save_service_state(
                writer_session,
                datetime.now(UTC),
                self._claude_client is not None,
                self._settings.ai_assistant_model,
                can_synchronize_token=self._token_synchronization_source is not None,
                token_expiration=(
                    self._token_synchronization_source.read_expiration() if self._token_synchronization_source else None
                ),
            )
            writer_session.commit()
        self._last_heartbeat_at = time.monotonic()
        # Fichier lu par le healthcheck Docker (le worker n'a pas de port HTTP à interroger).
        with contextlib.suppress(OSError):
            HEARTBEAT_FILE_PATH.touch()


def create_assistant_worker_from_settings(settings: AiAssistantSettings) -> AssistantWorker:
    """Construit le worker réel : deux moteurs de base (rédacteur, lecteur), l'écoute des signaux et Claude Code."""
    if not settings.ai_writer_database_url or not settings.ai_reader_database_url:
        raise SystemExit(
            "AI_WRITER_DATABASE_URL et AI_READER_DATABASE_URL sont obligatoires (voir docker-compose.yml, service ia_worker)."
        )
    pool_size = max(settings.ai_assistant_concurrent_answers, 1) + 2
    writer_engine = create_engine(settings.ai_writer_database_url, pool_pre_ping=True, pool_size=pool_size)
    reader_engine = create_engine(settings.ai_reader_database_url, pool_pre_ping=True, pool_size=pool_size)
    claude_client = create_claude_client_from_settings(settings)
    signal_connection_string = build_postgresql_connection_string(settings.ai_writer_database_url)
    return AssistantWorker(
        settings,
        sessionmaker(bind=writer_engine, expire_on_commit=False),
        sessionmaker(bind=reader_engine, expire_on_commit=False),
        claude_client,
        PostgresqlSignalListener(signal_connection_string, (QUESTION_SIGNAL_CHANNEL, CONNECTION_REQUEST_SIGNAL_CHANNEL))
        if signal_connection_string
        else None,
        create_token_synchronization_source(settings),
    )


def create_token_synchronization_source(settings: AiAssistantSettings) -> DevelopmentTokenFileSource | None:
    """Source à recopier à la demande, ou None avec un jeton fixe (production)."""
    if not settings.uses_development_token_sync:
        return None
    return DevelopmentTokenFileSource(
        Path(settings.claude_code_dev_token_sync_directory.strip()),
        refresh_wait_seconds=MANUAL_TOKEN_SYNCHRONIZATION_WAIT_SECONDS,
    )


def create_claude_client_from_settings(settings: AiAssistantSettings) -> ClaudeAgentSdkAnswerClient | None:
    """Client Claude Code, ou None si aucun jeton n'est configuré (les questions sont alors refusées avec un message).

    Développement (amovible) : si CLAUDE_CODE_DEV_TOKEN_SYNC_DIRECTORY est réglé, le jeton est relu avant chaque réponse
    dans le dossier partagé avec le script Windows, qui le recopie à chaque expiration (dev_tools/claude_token_sync).
    """
    if settings.uses_development_token_sync:
        sync_directory = Path(settings.claude_code_dev_token_sync_directory.strip())
        logger.info("Jeton Claude Code : synchronisé depuis le poste de développement (%s).", sync_directory)
        return ClaudeAgentSdkAnswerClient(DevelopmentTokenFileSource(sync_directory))
    if settings.has_claude_code_oauth_token:
        return ClaudeAgentSdkAnswerClient(FixedClaudeCodeToken(settings.claude_code_oauth_token.get_secret_value().strip()))
    return None


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s : %(message)s")
    # Jamais de jeton ni de contenu de log dans les journaux : bibliothèques tierces au niveau WARNING.
    logging.getLogger("claude_agent_sdk").setLevel(logging.WARNING)
    logging.getLogger("mcp").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    worker = create_assistant_worker_from_settings(get_ai_assistant_settings())

    def request_stop(_signal_number, _frame) -> None:
        worker.stop_requested.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    worker.run_forever()


if __name__ == "__main__":
    main()
