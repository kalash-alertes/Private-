"""Réception des signaux PostgreSQL de l'assistant IA (LISTEN / NOTIFY), envoyés par les déclencheurs de la migration 0006.

Canaux (charge utile : identifiant du message de réponse) :
- QUESTION_SIGNAL_CHANNEL : nouvelle question à traiter (écouté par le worker, qui lance Claude Code) ;
- CONNECTION_REQUEST_SIGNAL_CHANNEL : test de Claude ou copie du jeton demandé par un administrateur (migration 0009,
  écouté par le worker) ;
- FRAGMENT_SIGNAL_CHANNEL : nouveau morceau de réponse (écouté par l'interface) ;
- ANSWER_FINISHED_SIGNAL_CHANNEL : Claude a fini, réponse complète disponible (écouté par l'interface).

Un écouteur garde UNE connexion dédiée, en autocommit (obligatoire pour LISTEN). Si la connexion tombe, il se
reconnecte à l'appel suivant ; en attendant, les appelants retombent sur leur relecture périodique de secours.
Sur SQLite (tests), aucun signal n'existe : `build_postgresql_connection_string` renvoie None.
"""

import logging
import time

from sqlalchemy import make_url

logger = logging.getLogger(__name__)

QUESTION_SIGNAL_CHANNEL = "ia_nouvelle_question"
CONNECTION_REQUEST_SIGNAL_CHANNEL = "ia_demande_connexion"
FRAGMENT_SIGNAL_CHANNEL = "ia_fragment"
ANSWER_FINISHED_SIGNAL_CHANNEL = "ia_reponse_terminee"
RECONNECTION_DELAY_SECONDS = 5.0


def build_postgresql_connection_string(database_url: str) -> str | None:
    """URL SQLAlchemy (postgresql+psycopg://...) -> URL psycopg ; None si la base n'est pas PostgreSQL."""
    if not database_url:
        return None
    parsed_url = make_url(database_url)
    if not parsed_url.drivername.startswith("postgresql"):
        return None
    return parsed_url.set(drivername="postgresql").render_as_string(hide_password=False)


class PostgresqlSignalListener:
    """Attend des signaux NOTIFY sur des canaux donnés. Utilisé depuis un seul thread à la fois."""

    def __init__(self, connection_string: str, channels: tuple[str, ...]) -> None:
        self._connection_string = connection_string
        self._channels = channels
        self._connection = None
        self._next_connection_attempt_at = 0.0

    def wait_for_signals(self, timeout_seconds: float) -> list[tuple[str, str]]:
        """Attend au plus `timeout_seconds` ; retourne les signaux reçus [(canal, identifiant)], vide sinon.

        Ne lève pas : une base injoignable est journalisée, l'attente se fait alors sans signal.
        """
        connection = self._connect_if_needed()
        if connection is None:
            time.sleep(timeout_seconds)
            return []
        received_signals: list[tuple[str, str]] = []
        try:
            # stop_after=1 : rend la main dès le premier signal ; les suivants déjà arrivés sont lus juste après.
            for notification in connection.notifies(timeout=timeout_seconds, stop_after=1):
                received_signals.append((notification.channel, notification.payload))
            for notification in connection.notifies(timeout=0):
                received_signals.append((notification.channel, notification.payload))
        except Exception as connection_error:
            logger.warning("Écoute des signaux PostgreSQL interrompue (%s) : reconnexion.", type(connection_error).__name__)
            self.close()
        return received_signals

    def close(self) -> None:
        if self._connection is not None:
            try:
                self._connection.close()
            except Exception:
                pass
        self._connection = None

    def _connect_if_needed(self):
        if self._connection is not None and not self._connection.closed:
            return self._connection
        if time.monotonic() < self._next_connection_attempt_at:
            return None
        import psycopg  # import local : inutile sur SQLite

        try:
            connection = psycopg.connect(self._connection_string, autocommit=True)
            for channel in self._channels:
                connection.execute(f"LISTEN {channel}")
        except Exception as connection_error:
            logger.warning("Signaux PostgreSQL indisponibles (%s) : relecture périodique en attendant.", type(connection_error).__name__)
            self._next_connection_attempt_at = time.monotonic() + RECONNECTION_DELAY_SECONDS
            return None
        self._connection = connection
        return connection
