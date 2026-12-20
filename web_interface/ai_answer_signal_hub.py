"""Relais des signaux de l'assistant IA vers les flux SSE ouverts par les navigateurs (onglet Assistant IA).

Un thread unique par processus frontend écoute les canaux PostgreSQL `ia_fragment` et `ia_reponse_terminee`
(LISTEN). À chaque signal, il réveille les flux qui suivent la réponse concernée : ils relisent aussitôt la base et
poussent le nouveau morceau, ou la réponse complète quand Claude a fini.
Sans PostgreSQL (tests SQLite) ou si l'écoute tombe, les flux se réveillent d'eux-mêmes après un court délai de secours.
"""

import asyncio
import logging
import threading
from collections import defaultdict

from backend.core.settings import get_application_settings
from backend.features.ai_assistant.database_signals import (
    ANSWER_FINISHED_SIGNAL_CHANNEL,
    FRAGMENT_SIGNAL_CHANNEL,
    PostgresqlSignalListener,
    build_postgresql_connection_string,
)

logger = logging.getLogger(__name__)

LISTENER_WAIT_TIMEOUT_SECONDS = 1.0


class AiAnswerSignalHub:
    """Associe chaque réponse suivie aux flux qui l'attendent ; thread-safe."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._waiters_by_message_id: dict[str, set[tuple[asyncio.AbstractEventLoop, asyncio.Event]]] = defaultdict(set)
        self._listener_thread: threading.Thread | None = None
        self.is_listening = False

    def start_if_possible(self) -> None:
        """Démarre l'écoute au premier flux ouvert (une seule fois), si la base est PostgreSQL."""
        with self._lock:
            if self._listener_thread is not None:
                return
            connection_string = build_postgresql_connection_string(get_application_settings().database_url)
            if connection_string is None:
                self._listener_thread = threading.Thread()  # marqueur : rien à écouter (SQLite)
                return
            self._listener_thread = threading.Thread(
                target=self._listen_forever, args=(connection_string,), name="ia_signaux", daemon=True
            )
            self._listener_thread.start()
            self.is_listening = True

    async def wait_for_answer_signal(self, message_id: str, timeout_seconds: float) -> bool:
        """Attend un signal pour cette réponse ; True si reçu, False après `timeout_seconds` (relecture de secours)."""
        loop = asyncio.get_running_loop()
        signal_event = asyncio.Event()
        waiter = (loop, signal_event)
        with self._lock:
            self._waiters_by_message_id[message_id].add(waiter)
        try:
            await asyncio.wait_for(signal_event.wait(), timeout_seconds)
            return True
        except TimeoutError:
            return False
        finally:
            with self._lock:
                waiters = self._waiters_by_message_id.get(message_id)
                if waiters is not None:
                    waiters.discard(waiter)
                    if not waiters:
                        del self._waiters_by_message_id[message_id]

    def notify_answer_signal(self, message_id: str) -> None:
        """Réveille les flux qui suivent `message_id` (appelé depuis le thread d'écoute)."""
        with self._lock:
            waiters = list(self._waiters_by_message_id.get(message_id, ()))
        for loop, signal_event in waiters:
            loop.call_soon_threadsafe(signal_event.set)

    def _listen_forever(self, connection_string: str) -> None:
        listener = PostgresqlSignalListener(connection_string, (FRAGMENT_SIGNAL_CHANNEL, ANSWER_FINISHED_SIGNAL_CHANNEL))
        while True:
            try:
                for _channel, message_id in listener.wait_for_signals(LISTENER_WAIT_TIMEOUT_SECONDS):
                    self.notify_answer_signal(message_id)
            except Exception:
                logger.exception("Relais des signaux de l'assistant IA en échec ; reprise.")


ai_answer_signal_hub = AiAnswerSignalHub()
