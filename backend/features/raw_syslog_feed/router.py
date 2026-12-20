"""Route HTTP du flux des logs bruts. Aucune logique métier ici : tout passe par `service.py`."""

from typing import Annotated

from fastapi import APIRouter, Query

from backend.core.settings import get_application_settings
from backend.features.raw_syslog_feed import service
from backend.features.raw_syslog_feed.schemas import (
    RawSyslogFeedFilters,
    RawSyslogFeedRead,
    RawSyslogFeedStatisticsRead,
)

raw_syslog_feed_router = APIRouter(prefix="/logs-bruts", tags=["logs bruts"])


@raw_syslog_feed_router.get("", response_model=RawSyslogFeedRead)
def read_raw_syslog_feed(filters: Annotated[RawSyslogFeedFilters, Query()]) -> RawSyslogFeedRead:
    """Derniers messages syslog reçus, tels quels (avant le filtre de sévérité), plus récents d'abord, avec le bilan
    par niveau. Interroger ensuite avec `apres=<dernier_numero>` pour ne recevoir que les nouveaux."""
    return service.read_raw_syslog_feed(get_application_settings(), filters)


@raw_syslog_feed_router.get("/statistiques", response_model=RawSyslogFeedStatisticsRead)
def read_raw_syslog_statistics() -> RawSyslogFeedStatisticsRead:
    """Compteurs de réception depuis le démarrage de l'écoute (par niveau), sans aucun message.

    Ces compteurs vivent dans la mémoire du processus backend qui écoute le syslog : l'interface, dans son propre
    conteneur, doit les demander ici (ses propres compteurs resteraient à zéro)."""
    return service.read_raw_syslog_statistics(get_application_settings())
