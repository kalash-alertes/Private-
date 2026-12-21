"""Résumé des alertes par niveau (cartes + graphiques) affiché dans la rubrique « Alertes et logs » du tableau de bord.

Il était auparavant en tête de la page Alertes ; l'équipe a demandé que la page Alertes ne garde que la liste et que
toute synthèse soit regroupée dans le tableau de bord.

Les cinq niveaux source sont rangés dans trois cases (ALERT_SEVERITY_GROUP_LEVELS) : Critique = critique + haute,
Moyenne = moyenne, Faible = faible + information. Hors démonstration, les compteurs sont ceux des logs REÇUS depuis le
démarrage de l'écoute (tous niveaux, avant le filtre d'enregistrement) ; en démonstration, ceux des alertes en base.
"""

from dataclasses import dataclass

from markupsafe import Markup
from sqlalchemy.orm import Session

from backend.core.criticality import CriticalityLevel
from backend.core.pagination import PaginationParameters
from backend.core.settings import get_application_settings
from backend.features.source_logs import service as source_logs_service
from backend.features.source_logs.schemas import SourceLogListFilters
from web_interface import backend_gateway
from web_interface.alert_charts_svg import AlertSeverityCounts, build_alert_chart_svgs

ALERT_SEVERITY_GROUP_LEVELS = {
    "critique": (CriticalityLevel.CRITICAL, CriticalityLevel.HIGH),
    "moyenne": (CriticalityLevel.MEDIUM,),
    "faible": (CriticalityLevel.LOW, CriticalityLevel.INFORMATION),
}


@dataclass(frozen=True)
class AlertSeverityOverview:
    severity_counts: AlertSeverityCounts
    counts_are_received_logs: bool
    donut_chart_svg: Markup


def _group_counts_by_case(counts_by_level: dict[CriticalityLevel, int]) -> AlertSeverityCounts:
    return AlertSeverityCounts(
        critical=sum(counts_by_level[level] for level in ALERT_SEVERITY_GROUP_LEVELS["critique"]),
        medium=sum(counts_by_level[level] for level in ALERT_SEVERITY_GROUP_LEVELS["moyenne"]),
        low=sum(counts_by_level[level] for level in ALERT_SEVERITY_GROUP_LEVELS["faible"]),
    )


def build_alert_severity_overview(database_session: Session) -> AlertSeverityOverview:
    """Compteurs Critique / Moyenne / Faible et graphique circulaire correspondant."""
    counts_are_received_logs = not get_application_settings().app_is_in_demo
    if counts_are_received_logs:
        # Les compteurs de réception vivent dans le processus backend (qui écoute le syslog), pas dans ce conteneur.
        received_counts = {level: 0 for level in CriticalityLevel}
        for distribution in backend_gateway.read_raw_syslog_statistics().repartition_par_niveau:
            if distribution.criticite_source is not None:
                received_counts[distribution.criticite_source] += distribution.nombre
        severity_counts = _group_counts_by_case(received_counts)
    else:
        stored_counts = {
            criticality: source_logs_service.list_source_logs(
                database_session, SourceLogListFilters(criticite_source=criticality), PaginationParameters(limit=1)
            ).total
            for criticality in CriticalityLevel
        }
        severity_counts = _group_counts_by_case(stored_counts)
    charts = build_alert_chart_svgs(severity_counts, "logs reçus" if counts_are_received_logs else "alertes")
    return AlertSeverityOverview(severity_counts, counts_are_received_logs, charts.donut)
