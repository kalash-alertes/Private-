"""Worker de l'assistant IA (conteneur `ia_worker`) : prend les réponses en attente dans la base et les fait rédiger.

Lancement : `python -m backend.features.ai_assistant.assistant_worker` (docker-compose.yml, service ia_worker).

Isolement (voir docs/technical/ai_assistant.md) : ce processus tourne dans un conteneur séparé, sans port ouvert,
système de fichiers en lecture seule, aucun privilège Linux. Il n'a que deux connexions à la base :
- `AI_WRITER_DATABASE_URL` (rôle soc_ia_redacteur) : lire/écrire les seules tables ia_* ;
- `AI_READER_DATABASE_URL` (rôle soc_ia_lecteur) : lire les vues du schéma ia_lecture, pour les recherches de Claude.
Il ne reçoit jamais le compte propriétaire de la base (DATABASE_URL).

Plusieurs réponses peuvent être rédigées en même temps (AI_ASSISTANT_CONCURRENT_ANSWERS threads) ; la base sert de
file d'attente (SELECT ... FOR UPDATE SKIP LOCKED).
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

from backend.features.ai_assistant import repository
from backend.features.ai_assistant.ai_assistant_settings import AiAssistantSettings, get_ai_assistant_settings
from backend.features.ai_assistant.answer_generation import AnswerGenerationContext, generate_answer
from backend.features.ai_assistant.investigation_query_repository import build_investigation_tables
from backend.features.ai_assistant.models import AiMessageStatus
from backend.integrations.anthropic_claude.claude_streaming_client import (
    AnthropicClaudeStreamingClient,
    ClaudeStreamingClient,
)

logger = logging.getLogger("ia_worker")

QUEUE_POLL_INTERVAL_SECONDS = 0.5
HEARTBEAT_INTERVAL_SECONDS = 5.0
SHUTDOWN_GRACE_PERIOD_SECONDS = 30.0
HEARTBEAT_FILE_PATH = Path("/tmp/ia_worker_heartbeat")
MISSING_API_KEY_ERROR_MESSAGE = (
    "Aucune clé API Anthropic n'est configurée : l'administrateur doit renseigner ANTHROPIC_API_KEY dans le .env, "
    "puis relancer le service (docker compose up -d ia_worker)."
)


class AssistantWorker:
    """Boucle du worker, découpée en itérations pour être testable sans thread ni réseau."""

    def __init__(
        self,
        settings: AiAssistantSettings,
        writer_session_factory: sessionmaker[Session],
        reader_session_factory: sessionmaker[Session],
        claude_client: ClaudeStreamingClient | None,
    ) -> None:
        self._settings = settings
        self._writer_session_factory = writer_session_factory
        self._claude_client = claude_client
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
        self._last_heartbeat_at = 0.0
        self.stop_requested = threading.Event()

    def recover_answers_interrupted_by_previous_run(self) -> int:
        """Au démarrage : toute réponse « en cours » appartenait au processus précédent, arrêté pendant la rédaction."""
        now = datetime.now(UTC)
        with self._writer_session_factory() as writer_session:
            failed_count = repository.fail_answers_left_in_progress(writer_session, now + timedelta(seconds=1), now)
            writer_session.commit()
        if failed_count:
            logger.warning("%s réponse(s) interrompue(s) par l'arrêt précédent marquée(s) en erreur.", failed_count)
        return failed_count

    def run_one_iteration(self) -> int:
        """Signe de vie si besoin, puis lance autant de réponses en attente que de places libres. Retourne le nombre lancé."""
        self._send_heartbeat_if_due()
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
                    answer_message.message_erreur = MISSING_API_KEY_ERROR_MESSAGE
                    answer_message.fin_traitement = datetime.now(UTC)
                    writer_session.commit()
                    continue
                answer_message_id = answer_message.id
                writer_session.commit()
            logger.info("Rédaction de la réponse %s", answer_message_id)
            self._running_answers.add(self._executor.submit(generate_answer, answer_message_id, self._answer_context))
            started_count += 1
        return started_count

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
            "Worker IA prêt (modèle %s, %s réponse(s) en parallèle, clé API %s).",
            self._settings.ai_assistant_model,
            self._settings.ai_assistant_concurrent_answers,
            "présente" if self._claude_client is not None else "ABSENTE",
        )
        while not self.stop_requested.is_set():
            try:
                self.run_one_iteration()
            except Exception:
                # Base momentanément indisponible, par exemple : on réessaie au tour suivant.
                logger.exception("Tour du worker IA en échec ; nouvel essai dans quelques secondes.")
                self.stop_requested.wait(HEARTBEAT_INTERVAL_SECONDS)
            self.stop_requested.wait(QUEUE_POLL_INTERVAL_SECONDS)
        logger.info("Arrêt demandé : fin des réponses en cours (%s s au plus).", SHUTDOWN_GRACE_PERIOD_SECONDS)
        self.wait_for_running_answers(SHUTDOWN_GRACE_PERIOD_SECONDS)

    def _send_heartbeat_if_due(self) -> None:
        if time.monotonic() - self._last_heartbeat_at < HEARTBEAT_INTERVAL_SECONDS:
            return
        with self._writer_session_factory() as writer_session:
            repository.save_service_state(
                writer_session, datetime.now(UTC), self._claude_client is not None, self._settings.ai_assistant_model
            )
            writer_session.commit()
        self._last_heartbeat_at = time.monotonic()
        # Fichier lu par le healthcheck Docker (le worker n'a pas de port HTTP à interroger).
        with contextlib.suppress(OSError):
            HEARTBEAT_FILE_PATH.touch()


def create_assistant_worker_from_settings(settings: AiAssistantSettings) -> AssistantWorker:
    """Construit le worker réel : deux moteurs de base (rédacteur, lecteur) et le client Claude si une clé existe."""
    if not settings.ai_writer_database_url or not settings.ai_reader_database_url:
        raise SystemExit(
            "AI_WRITER_DATABASE_URL et AI_READER_DATABASE_URL sont obligatoires (voir docker-compose.yml, service ia_worker)."
        )
    pool_size = max(settings.ai_assistant_concurrent_answers, 1) + 2
    writer_engine = create_engine(settings.ai_writer_database_url, pool_pre_ping=True, pool_size=pool_size)
    reader_engine = create_engine(settings.ai_reader_database_url, pool_pre_ping=True, pool_size=pool_size)
    claude_client = (
        AnthropicClaudeStreamingClient(settings.anthropic_api_key.get_secret_value().strip())
        if settings.has_anthropic_api_key
        else None
    )
    return AssistantWorker(
        settings,
        sessionmaker(bind=writer_engine, expire_on_commit=False),
        sessionmaker(bind=reader_engine, expire_on_commit=False),
        claude_client,
    )


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s : %(message)s")
    # Le SDK journalise les en-têtes en mode debug : on le garde au niveau WARNING (jamais de clé dans les journaux).
    logging.getLogger("anthropic").setLevel(logging.WARNING)
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    worker = create_assistant_worker_from_settings(get_ai_assistant_settings())

    def request_stop(_signal_number, _frame) -> None:
        worker.stop_requested.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    worker.run_forever()


if __name__ == "__main__":
    main()
