"""Requêtes de lecture lancées pour Claude : logs, incidents, playbooks. AUCUNE requête d'écriture ici.

Sécurité (défense en profondeur, voir docs/technical/ai_assistant.md) :
1. Claude n'écrit jamais de SQL : il choisit un outil et des filtres validés par Pydantic ; ce module construit des
   requêtes paramétrées (aucune concaténation de texte venu de Claude).
2. En production, la session vient du rôle PostgreSQL `soc_ia_lecteur` : il ne peut lire que les vues du schéma
   `ia_lecture` et n'a aucun droit d'écriture. C'est la barrière qui tient même si les deux autres cèdent.
3. Chaque requête s'exécute dans une transaction en lecture seule, avec un délai maximal (rôle : statement_timeout).

Les vues de `ia_lecture` ont les mêmes noms et colonnes que les tables de base : les tests SQLite (sans schéma ni
rôles) interrogent directement les tables, avec exactement les mêmes requêtes.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    ColumnElement,
    DateTime,
    Integer,
    Select,
    String,
    Text,
    TableClause,
    Uuid,
    cast,
    column,
    func,
    or_,
    select,
    table,
)
from sqlalchemy.orm import Session

from backend.core.criticality import CRITICALITY_RANK, CriticalityLevel
from backend.core.database import JsonDocumentColumnType

# Champs FortiGate qui contiennent une adresse source / destination (les logs VPN utilisent remip / locip).
SOURCE_ADDRESS_FIELDS = ("srcip", "remip")
DESTINATION_ADDRESS_FIELDS = ("dstip", "locip")
ALL_ADDRESS_FIELDS = SOURCE_ADDRESS_FIELDS + DESTINATION_ADDRESS_FIELDS


@dataclass(frozen=True)
class InvestigationTables:
    logs: TableClause
    incidents: TableClause
    playbooks: TableClause
    playbook_steps: TableClause


def build_investigation_tables(readonly_views_schema: str | None) -> InvestigationTables:
    """Décrit les vues lisibles par Claude (ou, sans schéma, les tables de base pour les tests)."""
    timestamp = DateTime(timezone=True)
    return InvestigationTables(
        logs=table(
            "logs",
            column("id", Uuid()),
            column("identifiant_source", String()),
            column("date_evenement", timestamp),
            column("type", String()),
            column("criticite_source", String()),
            column("donnees_brutes", JsonDocumentColumnType),
            schema=readonly_views_schema,
        ),
        incidents=table(
            "incidents",
            column("id", Uuid()),
            column("numero_reference", Integer()),
            column("log_id", Uuid()),
            column("titre", String()),
            column("categorie", String()),
            column("statut", String()),
            column("criticite_actuelle", String()),
            column("faux_positif", Boolean()),
            column("justification", Text()),
            column("assigne_a", String()),
            column("playbook_id", Uuid()),
            column("created_at", timestamp),
            column("closed_at", timestamp),
            column("traite_le", timestamp),
            column("escalade_le", timestamp),
            schema=readonly_views_schema,
        ),
        playbooks=table(
            "playbooks",
            column("id", Uuid()),
            column("nom", String()),
            column("description", Text()),
            column("categorie", String()),
            column("source", Text()),
            schema=readonly_views_schema,
        ),
        playbook_steps=table(
            "etapes_playbook",
            column("id", Uuid()),
            column("playbook_id", Uuid()),
            column("ordre", Integer()),
            column("titre", String()),
            column("description", Text()),
            schema=readonly_views_schema,
        ),
    )


@dataclass(frozen=True)
class LogSearchFilters:
    text_contained: str | None = None
    minimum_criticality: CriticalityLevel | None = None
    log_type: str | None = None
    ip_address: str | None = None
    user_name: str | None = None
    occurred_after: datetime | None = None
    occurred_before: datetime | None = None


def start_read_only_transaction(database_session: Session) -> None:
    """Ouvre la transaction en lecture seule (PostgreSQL). Sur SQLite (tests), rien à faire."""
    if database_session.get_bind().dialect.name == "postgresql":
        # connection() ouvre la transaction ; SET TRANSACTION doit en être la première instruction.
        database_session.connection().exec_driver_sql("SET TRANSACTION READ ONLY")


def search_logs(
    database_session: Session, tables: InvestigationTables, filters: LogSearchFilters, row_limit: int, newest_first: bool
) -> list[dict[str, Any]]:
    """Logs correspondant aux filtres, au plus `row_limit`."""
    logs = tables.logs
    statement = select(
        logs.c.id,
        logs.c.identifiant_source,
        logs.c.date_evenement,
        logs.c.type,
        logs.c.criticite_source,
        logs.c.donnees_brutes,
    )
    statement = _apply_log_filters(statement, logs, filters)
    order = logs.c.date_evenement.desc() if newest_first else logs.c.date_evenement.asc()
    rows = database_session.execute(statement.order_by(order, logs.c.id).limit(row_limit)).mappings().all()
    return [dict(row) for row in rows]


def count_logs(database_session: Session, tables: InvestigationTables, filters: LogSearchFilters) -> dict[str, Any]:
    """Nombre total de logs correspondant aux filtres, avec la date du premier et du dernier."""
    logs = tables.logs
    statement = select(
        func.count().label("nombre"),
        func.min(logs.c.date_evenement).label("premier"),
        func.max(logs.c.date_evenement).label("dernier"),
    ).select_from(logs)
    statement = _apply_log_filters(statement, logs, filters)
    return dict(database_session.execute(statement).mappings().one())


def count_logs_by_group(
    database_session: Session,
    tables: InvestigationTables,
    filters: LogSearchFilters,
    grouping: str,
    group_limit: int,
) -> list[dict[str, Any]]:
    """Répartition des logs filtrés selon `grouping` (voir GROUPING_NAMES), les groupes les plus nombreux d'abord."""
    logs = tables.logs
    group_value = _build_group_value_expression(database_session, logs, grouping).label("valeur")
    statement = (
        select(
            group_value,
            func.count().label("nombre"),
            func.min(logs.c.date_evenement).label("premier"),
            func.max(logs.c.date_evenement).label("dernier"),
        )
        .select_from(logs)
        .group_by(group_value)
    )
    statement = _apply_log_filters(statement, logs, filters)
    statement = statement.order_by(func.count().desc(), group_value).limit(group_limit)
    return [dict(row) for row in database_session.execute(statement).mappings().all()]


def find_log_by_id(
    database_session: Session, tables: InvestigationTables, log_identifier: UUID | str
) -> dict[str, Any] | None:
    """Un log complet, avec la référence de l'incident ouvert à partir de lui (s'il y en a un).

    `log_identifier` : identifiant du log (UUID, le seul affiché dans l'application). Par tolérance, l'empreinte de
    déduplication `identifiant_source` (`faz-…`, jamais affichée) est aussi acceptée.
    """
    logs, incidents = tables.logs, tables.incidents
    statement = (
        select(
            logs.c.id,
            logs.c.identifiant_source,
            logs.c.date_evenement,
            logs.c.type,
            logs.c.criticite_source,
            logs.c.donnees_brutes,
            incidents.c.numero_reference,
            incidents.c.statut.label("statut_incident"),
        )
        .select_from(logs.outerjoin(incidents, incidents.c.log_id == logs.c.id))
        .where(
            logs.c.id == log_identifier
            if isinstance(log_identifier, UUID)
            else logs.c.identifiant_source == log_identifier.strip()
        )
    )
    row = database_session.execute(statement).mappings().first()
    return dict(row) if row else None


def search_incidents(
    database_session: Session,
    tables: InvestigationTables,
    statuses: list[str] | None,
    minimum_criticality: CriticalityLevel | None,
    text_contained: str | None,
    row_limit: int,
) -> list[dict[str, Any]]:
    """Incidents filtrés, les plus récents d'abord."""
    incidents = tables.incidents
    statement = select(
        incidents.c.id,
        incidents.c.numero_reference,
        incidents.c.log_id,
        incidents.c.titre,
        incidents.c.categorie,
        incidents.c.statut,
        incidents.c.criticite_actuelle,
        incidents.c.faux_positif,
        incidents.c.assigne_a,
        incidents.c.created_at,
        incidents.c.traite_le,
        incidents.c.escalade_le,
    )
    if statuses:
        statement = statement.where(incidents.c.statut.in_(statuses))
    if minimum_criticality is not None:
        statement = statement.where(incidents.c.criticite_actuelle.in_(_levels_at_least(minimum_criticality)))
    if text_contained:
        pattern = _build_contains_pattern(text_contained)
        statement = statement.where(
            or_(incidents.c.titre.ilike(pattern, escape="\\"), incidents.c.categorie.ilike(pattern, escape="\\"))
        )
    statement = statement.order_by(incidents.c.created_at.desc(), incidents.c.numero_reference.desc()).limit(row_limit)
    return [dict(row) for row in database_session.execute(statement).mappings().all()]


def find_incident_by_reference_number(
    database_session: Session, tables: InvestigationTables, reference_number: int
) -> dict[str, Any] | None:
    incidents = tables.incidents
    statement = select(incidents).where(incidents.c.numero_reference == reference_number)
    row = database_session.execute(statement).mappings().first()
    return dict(row) if row else None


def list_playbooks(database_session: Session, tables: InvestigationTables) -> list[dict[str, Any]]:
    playbooks = tables.playbooks
    statement = select(playbooks.c.nom, playbooks.c.categorie, playbooks.c.description).order_by(playbooks.c.nom)
    return [dict(row) for row in database_session.execute(statement).mappings().all()]


def find_playbook_with_steps(
    database_session: Session, tables: InvestigationTables, name_or_category: str
) -> dict[str, Any] | None:
    """Le playbook dont le nom ou la catégorie correspond (égalité d'abord, puis « contient »), avec ses étapes."""
    playbooks, steps = tables.playbooks, tables.playbook_steps
    searched_value = name_or_category.strip()
    exact_match = or_(
        func.lower(playbooks.c.nom) == searched_value.lower(),
        func.lower(playbooks.c.categorie) == searched_value.lower(),
    )
    playbook = database_session.execute(select(playbooks).where(exact_match).limit(1)).mappings().first()
    if playbook is None:
        pattern = _build_contains_pattern(searched_value)
        contains_match = or_(playbooks.c.nom.ilike(pattern, escape="\\"), playbooks.c.categorie.ilike(pattern, escape="\\"))
        playbook = (
            database_session.execute(select(playbooks).where(contains_match).order_by(playbooks.c.nom).limit(1))
            .mappings()
            .first()
        )
    if playbook is None:
        return None
    step_rows = database_session.execute(
        select(steps.c.ordre, steps.c.titre, steps.c.description)
        .where(steps.c.playbook_id == playbook["id"])
        .order_by(steps.c.ordre)
    ).mappings().all()
    return {**dict(playbook), "etapes": [dict(step_row) for step_row in step_rows]}


def summarize_database(database_session: Session, tables: InvestigationTables) -> dict[str, Any]:
    """Vue d'ensemble : volume de logs, période couverte, répartition par criticité, incidents par statut."""
    logs, incidents = tables.logs, tables.incidents
    log_totals = database_session.execute(
        select(
            func.count().label("nombre"),
            func.min(logs.c.date_evenement).label("premier"),
            func.max(logs.c.date_evenement).label("dernier"),
        ).select_from(logs)
    ).mappings().one()
    by_criticality = database_session.execute(
        select(logs.c.criticite_source, func.count()).group_by(logs.c.criticite_source)
    ).all()
    by_incident_status = database_session.execute(
        select(incidents.c.statut, func.count()).group_by(incidents.c.statut)
    ).all()
    return {
        "logs": dict(log_totals),
        "logs_par_criticite": {criticality: count for criticality, count in by_criticality},
        "incidents_par_statut": {status: count for status, count in by_incident_status},
    }


GROUPING_NAMES = (
    "type",
    "criticite",
    "ip_source",
    "ip_destination",
    "utilisateur",
    "action",
    "statut",
    "description",
    "jour",
    "heure",
)


def _build_group_value_expression(database_session: Session, logs: TableClause, grouping: str) -> ColumnElement:
    raw_fields = logs.c.donnees_brutes
    if grouping == "type":
        return logs.c.type
    if grouping == "criticite":
        return logs.c.criticite_source
    if grouping == "ip_source":
        return func.coalesce(*(raw_fields[name].as_string() for name in SOURCE_ADDRESS_FIELDS))
    if grouping == "ip_destination":
        return func.coalesce(*(raw_fields[name].as_string() for name in DESTINATION_ADDRESS_FIELDS))
    if grouping == "utilisateur":
        return raw_fields["user"].as_string()
    if grouping == "action":
        return raw_fields["action"].as_string()
    if grouping == "statut":
        return raw_fields["status"].as_string()
    if grouping == "description":
        return func.coalesce(raw_fields["logdesc"].as_string(), raw_fields["attack"].as_string())
    if grouping in ("jour", "heure"):
        is_postgresql = database_session.get_bind().dialect.name == "postgresql"
        if is_postgresql:
            postgresql_format = "YYYY-MM-DD" if grouping == "jour" else "YYYY-MM-DD HH24:00"
            return func.to_char(func.timezone("UTC", logs.c.date_evenement), postgresql_format)
        sqlite_format = "%Y-%m-%d" if grouping == "jour" else "%Y-%m-%d %H:00"
        return func.strftime(sqlite_format, logs.c.date_evenement)
    raise ValueError(f"Regroupement inconnu : {grouping}")


def _apply_log_filters(statement: Select, logs: TableClause, filters: LogSearchFilters) -> Select:
    raw_fields = logs.c.donnees_brutes
    if filters.minimum_criticality is not None:
        statement = statement.where(logs.c.criticite_source.in_(_levels_at_least(filters.minimum_criticality)))
    if filters.log_type:
        statement = statement.where(func.lower(logs.c.type) == filters.log_type.strip().lower())
    if filters.ip_address:
        statement = statement.where(
            or_(*(raw_fields[name].as_string() == filters.ip_address.strip() for name in ALL_ADDRESS_FIELDS))
        )
    if filters.user_name:
        statement = statement.where(func.lower(raw_fields["user"].as_string()) == filters.user_name.strip().lower())
    if filters.occurred_after is not None:
        statement = statement.where(logs.c.date_evenement >= filters.occurred_after)
    if filters.occurred_before is not None:
        statement = statement.where(logs.c.date_evenement <= filters.occurred_before)
    if filters.text_contained:
        pattern = _build_contains_pattern(filters.text_contained)
        statement = statement.where(
            or_(
                cast(raw_fields, Text).ilike(pattern, escape="\\"),
                logs.c.type.ilike(pattern, escape="\\"),
                # Empreinte de déduplication (faz-…) : n'est plus affichée, gardée ici par tolérance.
                logs.c.identifiant_source.ilike(pattern, escape="\\"),
            )
        )
    return statement


def _levels_at_least(minimum_criticality: CriticalityLevel) -> list[str]:
    return [
        level.value
        for level, rank in CRITICALITY_RANK.items()
        if rank >= CRITICALITY_RANK[minimum_criticality]
    ]


def _build_contains_pattern(searched_text: str) -> str:
    """Motif ILIKE « contient », où %, _ et \\ saisis sont pris littéralement."""
    escaped_text = searched_text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped_text}%"
