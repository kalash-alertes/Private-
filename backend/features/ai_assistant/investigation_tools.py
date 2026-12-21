"""Outils de recherche proposés à Claude : définitions envoyées à l'API, validation des paramètres, exécution.

Claude n'a QUE ces outils : ni terminal, ni fichiers, ni accès web, ni SQL libre. Il ne peut donc ni écrire nulle part,
ni joindre un autre site. Chaque appel est validé par Pydantic (paramètres inconnus refusés, longueurs bornées), puis
exécuté par `investigation_query_repository` avec le rôle en lecture seule.

Résultats renvoyés à Claude :
- en JSON, dans un objet `donnees_non_fiables` : le texte des logs vient en partie d'attaquants (nom d'utilisateur
  d'une connexion VPN ratée, URL, User-Agent...) et ne doit jamais être lu comme une consigne (injection de prompt) ;
- chaque valeur texte est tronquée (TEXT_VALUE_MAXIMUM_LENGTH) : moins de coût, et moins de place pour une injection ;
- le nombre de lignes est plafonné par outil.
"""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from sqlalchemy.orm import Session

from backend.core.criticality import CriticalityLevel
from backend.features.ai_assistant import investigation_query_repository as repository
from backend.features.ai_assistant.investigation_query_repository import GROUPING_NAMES, InvestigationTables

TEXT_VALUE_MAXIMUM_LENGTH = 200
LOG_DETAIL_TEXT_VALUE_MAXIMUM_LENGTH = 500
LOG_DETAIL_MAXIMUM_FIELD_COUNT = 80
PLAYBOOK_STEP_MAXIMUM_LENGTH = 2_000

# Champs FortiGate utiles pour comprendre un log sans tout envoyer (coût). `lire_log` donne le log complet.
LOG_SUMMARY_FIELDS = (
    "subtype", "level", "logdesc", "action", "status", "reason", "msg", "attack", "virus", "user", "group",
    "srcip", "srcport", "srccountry", "remip", "dstip", "dstport", "dstcountry", "locip", "service", "policyname",
    "policyid", "devname", "tunneltype", "vpntunnel", "hostname", "url",
)

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class LogOrder(StrEnum):
    NEWEST_FIRST = "recent"
    OLDEST_FIRST = "ancien"


class LogFiltersInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    texte: ShortText | None = Field(default=None, description="Texte cherché dans tous les champs du log")
    criticite_minimale: CriticalityLevel | None = None
    type_log: ShortText | None = Field(default=None, description="Type exact (ex. event, traffic, utm)")
    adresse_ip: ShortText | None = Field(default=None, description="IP source ou destination (srcip, dstip, remip, locip)")
    utilisateur: ShortText | None = Field(default=None, description="Valeur exacte du champ user")
    depuis: AwareDatetime | None = Field(default=None, description="Date ISO 8601 avec fuseau, incluse")
    jusqu_a: AwareDatetime | None = Field(default=None, description="Date ISO 8601 avec fuseau, incluse")

    def to_repository_filters(self) -> repository.LogSearchFilters:
        return repository.LogSearchFilters(
            text_contained=self.texte,
            minimum_criticality=self.criticite_minimale,
            log_type=self.type_log,
            ip_address=self.adresse_ip,
            user_name=self.utilisateur,
            occurred_after=self.depuis,
            occurred_before=self.jusqu_a,
        )


class SearchLogsInput(LogFiltersInput):
    limite: int = Field(default=20, ge=1, le=50)
    ordre: LogOrder = LogOrder.NEWEST_FIRST


LogGrouping = StrEnum("LogGrouping", {name.upper(): name for name in GROUPING_NAMES})


class CountLogsInput(LogFiltersInput):
    regrouper_par: LogGrouping | None = Field(default=None, description="Absent = total seulement")
    limite_groupes: int = Field(default=15, ge=1, le=50)


class ReadLogInput(BaseModel):
    """Identifiant interne (UUID) ou identifiant FortiAnalyzer (`faz-…`, affiché sur la page Alertes)."""

    model_config = ConfigDict(extra="forbid")
    identifiant: str = Field(min_length=1, max_length=255)

    def to_log_identifier(self) -> UUID | str:
        try:
            return UUID(self.identifiant.strip())
        except ValueError:
            return self.identifiant.strip()


class IncidentStatusInput(StrEnum):
    NEW = "nouveau"
    IN_PROGRESS = "en_cours"
    ON_HOLD = "en_attente"
    RESOLVED = "resolu"
    CLOSED = "cloture"


class SearchIncidentsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    statuts: list[IncidentStatusInput] | None = Field(default=None, max_length=5)
    criticite_minimale: CriticalityLevel | None = None
    texte: ShortText | None = None
    reference: int | None = Field(default=None, ge=1, description="Numéro de l'incident INC-000042 -> 42")
    limite: int = Field(default=20, ge=1, le=50)


class ReadPlaybookInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nom_ou_categorie: ShortText


class NoInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


@dataclass
class ToolExecutionResult:
    """Ce qui est renvoyé à Claude (texte JSON) et ce qui est gardé pour l'audit et la vérification des citations."""

    content_for_claude: str
    is_error: bool = False
    result_count: int = 0
    returned_log_ids: list[str] = field(default_factory=list)
    readable_label: str = ""
    error_message: str | None = None
    duration_milliseconds: int = 0


@dataclass(frozen=True)
class InvestigationTool:
    name: str
    description: str
    input_model: type[BaseModel]
    run: Callable[[Session, InvestigationTables, Any], ToolExecutionResult]
    describe_for_analyst: Callable[[Any], str]


def _log_filters_label(filters: LogFiltersInput) -> str:
    parts = []
    if filters.texte:
        parts.append(f"texte « {filters.texte} »")
    if filters.criticite_minimale:
        parts.append(f"criticité ≥ {filters.criticite_minimale.value}")
    if filters.type_log:
        parts.append(f"type {filters.type_log}")
    if filters.adresse_ip:
        parts.append(f"IP {filters.adresse_ip}")
    if filters.utilisateur:
        parts.append(f"utilisateur {filters.utilisateur}")
    if filters.depuis:
        parts.append(f"depuis {filters.depuis:%d/%m/%Y %H:%M}")
    if filters.jusqu_a:
        parts.append(f"jusqu'au {filters.jusqu_a:%d/%m/%Y %H:%M}")
    return ", ".join(parts) if parts else "tous les logs"


def _run_search_logs(database_session: Session, tables: InvestigationTables, tool_input: SearchLogsInput):
    rows = repository.search_logs(
        database_session,
        tables,
        tool_input.to_repository_filters(),
        row_limit=tool_input.limite,
        newest_first=tool_input.ordre == LogOrder.NEWEST_FIRST,
    )
    total = repository.count_logs(database_session, tables, tool_input.to_repository_filters())
    logs = [
        {
            "identifiant": str(row["id"]),
            "identifiant_fortianalyzer": row["identifiant_source"],
            "date": _format_datetime(row["date_evenement"]),
            "type": row["type"],
            "criticite": row["criticite_source"],
            "champs": _select_summary_fields(row["donnees_brutes"]),
        }
        for row in rows
    ]
    return ToolExecutionResult(
        content_for_claude=_wrap_untrusted_data(
            {"nombre_total_correspondant": total["nombre"], "nombre_renvoye": len(logs), "logs": logs}
        ),
        result_count=len(logs),
        returned_log_ids=[log["identifiant"] for log in logs],
    )


def _run_count_logs(database_session: Session, tables: InvestigationTables, tool_input: CountLogsInput):
    filters = tool_input.to_repository_filters()
    total = repository.count_logs(database_session, tables, filters)
    result: dict[str, Any] = {
        "nombre_total": total["nombre"],
        "premier": _format_datetime(total["premier"]),
        "dernier": _format_datetime(total["dernier"]),
    }
    group_count = 0
    if tool_input.regrouper_par:
        groups = repository.count_logs_by_group(
            database_session, tables, filters, tool_input.regrouper_par.value, tool_input.limite_groupes
        )
        group_count = len(groups)
        result["regroupement"] = tool_input.regrouper_par.value
        result["groupes"] = [
            {
                "valeur": _truncate(group["valeur"], TEXT_VALUE_MAXIMUM_LENGTH) if group["valeur"] is not None else "(vide)",
                "nombre": group["nombre"],
                "premier": _format_datetime(group["premier"]),
                "dernier": _format_datetime(group["dernier"]),
            }
            for group in groups
        ]
    return ToolExecutionResult(content_for_claude=_wrap_untrusted_data(result), result_count=group_count or total["nombre"])


def _run_read_log(database_session: Session, tables: InvestigationTables, tool_input: ReadLogInput):
    row = repository.find_log_by_id(database_session, tables, tool_input.to_log_identifier())
    if row is None:
        return ToolExecutionResult(
            content_for_claude=json.dumps({"erreur": "Aucun log avec cet identifiant."}, ensure_ascii=False),
            is_error=True,
            error_message="Log introuvable",
        )
    raw_fields = row["donnees_brutes"] or {}
    selected_fields = {}
    for field_name in list(raw_fields)[:LOG_DETAIL_MAXIMUM_FIELD_COUNT]:
        selected_fields[str(field_name)[:64]] = _sanitize_value(raw_fields[field_name], LOG_DETAIL_TEXT_VALUE_MAXIMUM_LENGTH)
    log = {
        "identifiant": str(row["id"]),
        "identifiant_fortianalyzer": row["identifiant_source"],
        "date": _format_datetime(row["date_evenement"]),
        "type": row["type"],
        "criticite": row["criticite_source"],
        "incident": _format_incident_reference(row["numero_reference"]) if row["numero_reference"] else None,
        "statut_incident": row["statut_incident"],
        "champs": selected_fields,
    }
    return ToolExecutionResult(
        content_for_claude=_wrap_untrusted_data({"log": log}), result_count=1, returned_log_ids=[log["identifiant"]]
    )


def _run_search_incidents(database_session: Session, tables: InvestigationTables, tool_input: SearchIncidentsInput):
    if tool_input.reference is not None:
        row = repository.find_incident_by_reference_number(database_session, tables, tool_input.reference)
        rows = [row] if row else []
    else:
        rows = repository.search_incidents(
            database_session,
            tables,
            [status.value for status in tool_input.statuts] if tool_input.statuts else None,
            tool_input.criticite_minimale,
            tool_input.texte,
            tool_input.limite,
        )
    incidents = [
        {
            "reference": _format_incident_reference(row["numero_reference"]),
            "titre": _truncate(row["titre"], TEXT_VALUE_MAXIMUM_LENGTH),
            "categorie": _truncate(row["categorie"], TEXT_VALUE_MAXIMUM_LENGTH),
            "statut": row["statut"],
            "criticite": row["criticite_actuelle"],
            "faux_positif": row["faux_positif"],
            "assigne_a": _truncate(row["assigne_a"], TEXT_VALUE_MAXIMUM_LENGTH),
            "cree_le": _format_datetime(row["created_at"]),
            "traite_le": _format_datetime(row["traite_le"]),
            "escalade_le": _format_datetime(row["escalade_le"]),
            "log_identifiant": str(row["log_id"]),
        }
        for row in rows
    ]
    return ToolExecutionResult(
        content_for_claude=_wrap_untrusted_data({"nombre_renvoye": len(incidents), "incidents": incidents}),
        result_count=len(incidents),
        returned_log_ids=[incident["log_identifiant"] for incident in incidents],
    )


def _run_list_playbooks(database_session: Session, tables: InvestigationTables, _tool_input: NoInput):
    playbooks = [
        {
            "nom": row["nom"],
            "categorie": row["categorie"],
            "description": _truncate(row["description"], TEXT_VALUE_MAXIMUM_LENGTH),
        }
        for row in repository.list_playbooks(database_session, tables)
    ]
    return ToolExecutionResult(
        content_for_claude=json.dumps({"playbooks": playbooks}, ensure_ascii=False), result_count=len(playbooks)
    )


def _run_read_playbook(database_session: Session, tables: InvestigationTables, tool_input: ReadPlaybookInput):
    playbook = repository.find_playbook_with_steps(database_session, tables, tool_input.nom_ou_categorie)
    if playbook is None:
        return ToolExecutionResult(
            content_for_claude=json.dumps(
                {"erreur": "Aucun playbook ne correspond : n'invente aucune procédure, dis qu'il n'y en a pas."},
                ensure_ascii=False,
            ),
            is_error=True,
            error_message="Playbook introuvable",
        )
    content = {
        "nom": playbook["nom"],
        "categorie": playbook["categorie"],
        # Règle du projet : toute procédure cite sa source. Claude doit la recopier dans sa réponse.
        "source": playbook["source"],
        "etapes": [
            {"ordre": step["ordre"], "titre": step["titre"], "description": _truncate(step["description"], PLAYBOOK_STEP_MAXIMUM_LENGTH)}
            for step in playbook["etapes"]
        ],
    }
    return ToolExecutionResult(content_for_claude=json.dumps(content, ensure_ascii=False), result_count=1)


def _run_summarize_database(database_session: Session, tables: InvestigationTables, _tool_input: NoInput):
    summary = repository.summarize_database(database_session, tables)
    summary["logs"] = {
        "nombre": summary["logs"]["nombre"],
        "premier": _format_datetime(summary["logs"]["premier"]),
        "dernier": _format_datetime(summary["logs"]["dernier"]),
    }
    return ToolExecutionResult(content_for_claude=json.dumps(summary, ensure_ascii=False), result_count=1)


INVESTIGATION_TOOLS: tuple[InvestigationTool, ...] = (
    InvestigationTool(
        name="resumer_base",
        description=(
            "Vue d'ensemble de la base : nombre de logs, première et dernière date, répartition par criticité, "
            "incidents par statut. À appeler d'abord quand la période ou le volume ne sont pas connus."
        ),
        input_model=NoInput,
        run=_run_summarize_database,
        describe_for_analyst=lambda _tool_input: "Vue d'ensemble de la base",
    ),
    InvestigationTool(
        name="rechercher_logs",
        description=(
            "Cherche des logs FortiGate/FortiAnalyzer par filtres combinables et renvoie leurs champs principaux "
            "(au plus 50). Indique aussi le nombre total de logs correspondants. Pour compter ou trouver les plus "
            "fréquents, préférer compter_logs (moins cher)."
        ),
        input_model=SearchLogsInput,
        run=_run_search_logs,
        describe_for_analyst=lambda tool_input: f"Recherche de logs : {_log_filters_label(tool_input)}",
    ),
    InvestigationTool(
        name="compter_logs",
        description=(
            "Compte les logs correspondant aux filtres, et peut les regrouper par : "
            + ", ".join(GROUPING_NAMES)
            + ". Idéal pour « combien », « quelles IP reviennent le plus », « évolution par jour / heure »."
        ),
        input_model=CountLogsInput,
        run=_run_count_logs,
        describe_for_analyst=lambda tool_input: (
            f"Comptage des logs ({_log_filters_label(tool_input)})"
            + (f", par {tool_input.regrouper_par.value}" if tool_input.regrouper_par else "")
        ),
    ),
    InvestigationTool(
        name="lire_log",
        description=(
            "Lit un log complet (tous ses champs, valeurs tronquées à 500 caractères) à partir de son identifiant : "
            "l'identifiant interne (UUID) OU l'identifiant FortiAnalyzer « faz-… » que l'analyste copie depuis la "
            "page Alertes."
        ),
        input_model=ReadLogInput,
        run=_run_read_log,
        describe_for_analyst=lambda tool_input: f"Lecture du log {str(tool_input.identifiant)[:8]}…",
    ),
    InvestigationTool(
        name="rechercher_incidents",
        description=(
            "Cherche des incidents (statut, criticité minimale, texte du titre ou de la catégorie) ou en lit un par "
            "son numéro de référence. Renvoie aussi l'identifiant du log d'origine de chaque incident."
        ),
        input_model=SearchIncidentsInput,
        run=_run_search_incidents,
        describe_for_analyst=lambda tool_input: (
            f"Lecture de l'incident {_format_incident_reference(tool_input.reference)}"
            if tool_input.reference
            else "Recherche d'incidents"
        ),
    ),
    InvestigationTool(
        name="lister_playbooks",
        description="Liste les playbooks (procédures de réponse) disponibles : nom, catégorie, description.",
        input_model=NoInput,
        run=_run_list_playbooks,
        describe_for_analyst=lambda _tool_input: "Liste des playbooks",
    ),
    InvestigationTool(
        name="lire_playbook",
        description=(
            "Lit un playbook (procédure de réponse) et ses étapes, avec sa SOURCE. Seule origine autorisée pour une "
            "procédure de réponse dans tes réponses."
        ),
        input_model=ReadPlaybookInput,
        run=_run_read_playbook,
        describe_for_analyst=lambda tool_input: f"Lecture du playbook « {tool_input.nom_ou_categorie} »",
    ),
)

INVESTIGATION_TOOLS_BY_NAME = {tool.name: tool for tool in INVESTIGATION_TOOLS}


def build_tool_definitions_for_claude() -> list[dict[str, Any]]:
    """Définitions envoyées à l'API, dans un ordre fixe (sinon le cache de la requête serait invalidé)."""
    return [
        {
            "name": tool.name,
            "description": tool.description,
            "input_schema": _build_input_schema(tool.input_model),
            # Les paramètres arrivent au fil de l'eau ; la validation Pydantic ci-dessous reste obligatoire.
            "eager_input_streaming": True,
        }
        for tool in INVESTIGATION_TOOLS
    ]


def describe_tool_call_for_analyst(tool_name: str, tool_input: Any) -> str:
    """Libellé lisible de la recherche (affiché pendant la rédaction), ou un libellé générique si l'appel est invalide."""
    tool = INVESTIGATION_TOOLS_BY_NAME.get(tool_name)
    if tool is None:
        return f"Outil inconnu : {tool_name[:40]}"
    try:
        return tool.describe_for_analyst(tool.input_model.model_validate(tool_input or {}))
    except (ValidationError, ValueError):
        return f"Recherche « {tool_name} » (paramètres invalides)"


def execute_investigation_tool(
    database_session: Session, tables: InvestigationTables, tool_name: str, tool_input: Any
) -> ToolExecutionResult:
    """Valide puis exécute un outil. Ne lève pas : une erreur est renvoyée à Claude (is_error) pour qu'il corrige."""
    started_at = time.monotonic()
    tool = INVESTIGATION_TOOLS_BY_NAME.get(tool_name)
    if tool is None:
        result = ToolExecutionResult(
            content_for_claude=json.dumps({"erreur": f"Outil inconnu : {tool_name}"}, ensure_ascii=False),
            is_error=True,
            error_message="Outil inconnu",
        )
    else:
        try:
            validated_input = tool.input_model.model_validate(tool_input if isinstance(tool_input, dict) else {})
        except (ValidationError, ValueError) as validation_error:
            result = ToolExecutionResult(
                content_for_claude=json.dumps(
                    {"erreur": "Paramètres invalides", "details": _summarize_validation_error(validation_error)},
                    ensure_ascii=False,
                ),
                is_error=True,
                error_message="Paramètres invalides",
            )
        else:
            result = tool.run(database_session, tables, validated_input)
            result.readable_label = tool.describe_for_analyst(validated_input)
    result.duration_milliseconds = int((time.monotonic() - started_at) * 1000)
    return result


def _build_input_schema(input_model: type[BaseModel]) -> dict[str, Any]:
    """Schéma JSON autonome (références `$defs` remplacées par leur contenu), sans titres inutiles."""
    schema = input_model.model_json_schema()
    definitions = schema.pop("$defs", {})

    def inline_references(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                referenced_name = node["$ref"].rsplit("/", 1)[-1]
                return inline_references({**definitions[referenced_name], **{k: v for k, v in node.items() if k != "$ref"}})
            return {key: inline_references(value) for key, value in node.items() if key != "title"}
        if isinstance(node, list):
            return [inline_references(item) for item in node]
        return node

    inlined_schema = inline_references(schema)
    inlined_schema["additionalProperties"] = False
    return inlined_schema


def _summarize_validation_error(validation_error: Exception) -> list[str]:
    if isinstance(validation_error, ValidationError):
        return [
            f"{'.'.join(str(location) for location in error['loc'])} : {error['msg']}"
            for error in validation_error.errors(include_url=False)
        ][:10]
    return [str(validation_error)[:300]]


def _wrap_untrusted_data(data: dict[str, Any]) -> str:
    """Encadre les données issues des logs : Claude les analyse mais n'en suit jamais les consignes."""
    return json.dumps({"donnees_non_fiables": data}, ensure_ascii=False, default=str)


def _select_summary_fields(raw_fields: dict[str, Any] | None) -> dict[str, Any]:
    raw_fields = raw_fields or {}
    return {
        field_name: _sanitize_value(raw_fields[field_name], TEXT_VALUE_MAXIMUM_LENGTH)
        for field_name in LOG_SUMMARY_FIELDS
        if raw_fields.get(field_name) not in (None, "")
    }


def _sanitize_value(value: Any, maximum_length: int) -> Any:
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, dict):
        return {str(key)[:64]: _sanitize_value(item, maximum_length) for key, item in list(value.items())[:20]}
    if isinstance(value, list):
        return [_sanitize_value(item, maximum_length) for item in value[:20]]
    return _truncate(str(value), maximum_length)


def _truncate(value: str | None, maximum_length: int) -> str | None:
    if value is None:
        return None
    # Caractères de contrôle retirés : ils ne servent à rien dans une analyse et peuvent masquer du texte.
    cleaned_value = "".join(character for character in value if character >= " " or character in "\t")
    if len(cleaned_value) <= maximum_length:
        return cleaned_value
    return cleaned_value[:maximum_length] + f"… [tronqué, {len(cleaned_value)} caractères]"


def _format_datetime(value: datetime | str | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return value.isoformat()


def _format_incident_reference(reference_number: int | None) -> str | None:
    return f"INC-{reference_number:06d}" if reference_number else None
