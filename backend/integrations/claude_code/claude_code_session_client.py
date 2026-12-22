"""Lance une session Claude Code pour rédiger UNE réponse, avec pour seuls outils les recherches de l'application.

Claude Code est l'agent de l'abonnement Claude (Pro / Max). Il est lancé par le SDK Claude Agent, qui embarque la
commande `claude` : rien à installer à part le paquet Python. Connexion : jeton longue durée de l'abonnement
(`claude setup-token`, variable CLAUDE_CODE_OAUTH_TOKEN). AUCUNE clé API n'est utilisée.

Périmètre de la session (défense en profondeur) :
- `tools=[]` : aucun outil intégré de Claude Code (ni Bash, ni lecture/écriture de fichiers, ni web, ni sous-agent) ;
- `allowed_tools` : uniquement nos outils `mcp__soc__*`, exécutés DANS ce processus (serveur MCP en mémoire) ;
- `disallowed_tools` : la liste des outils intégrés connus, refusés une seconde fois au cas où ;
- `can_use_tool` : tout autre outil demandé est refusé ;
- `setting_sources=[]` : aucun fichier CLAUDE.md, aucun réglage, aucun plugin lu sur le disque ;
- dossier de travail vide et temporaire ; le conteneur est en lecture seule (docker-compose.yml, ia_worker).

Le texte est transmis au fil de l'eau (événements partiels) ; chaque recherche passe par `run_tool`, fourni par
l'appelant, qui l'exécute en lecture seule et la trace. La fin de la session (message `result`) est le signal
« Claude a fini de répondre ».
"""

import asyncio
import json
import logging
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

logger = logging.getLogger(__name__)

TOOL_SERVER_NAME = "soc"
# Outils intégrés de Claude Code : tous refusés (en plus de `tools=[]`).
BUILT_IN_TOOLS_ALWAYS_REFUSED = (
    "Bash", "BashOutput", "KillShell", "Read", "Write", "Edit", "MultiEdit", "NotebookEdit", "Glob", "Grep", "LS",
    "WebFetch", "WebSearch", "Task", "Agent", "TodoWrite", "ExitPlanMode", "Skill", "SlashCommand",
    "ListMcpResourcesTool", "ReadMcpResourceTool",
)


class ClaudeCodeUnavailableError(Exception):
    """Claude Code n'a pas pu rédiger la réponse (connexion, quota de l'abonnement, panne) ; message lisible en français."""


@dataclass(frozen=True)
class ClaudeCodeToolDefinition:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass
class ClaudeCodeToolOutcome:
    """Ce que l'appelant renvoie après avoir exécuté une recherche (texte remis à Claude, erreur ou non)."""

    content_for_claude: str
    is_error: bool = False


@dataclass(frozen=True)
class ClaudeCodeAnswerRequest:
    model: str
    effort: str
    system_prompt: str
    prompt: str
    tools: Sequence[ClaudeCodeToolDefinition]
    maximum_turns: int


@dataclass
class ClaudeCodeAnswerResult:
    text: str
    model: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    session_id: str | None = None
    turn_count: int = 0
    stop_reason: str | None = None
    is_turn_limit_reached: bool = False
    tool_names_used: list[str] = field(default_factory=list)


class ClaudeCodeAnswerClient(Protocol):
    def generate_answer(
        self,
        request: ClaudeCodeAnswerRequest,
        on_text_received: Callable[[str], None],
        run_tool: Callable[[str, dict[str, Any]], ClaudeCodeToolOutcome],
    ) -> ClaudeCodeAnswerResult: ...


class ClaudeCodeTokenSource(Protocol):
    """Fournit le jeton de l'abonnement avant chaque réponse (fixe en production, renouvelable en développement)."""

    def read_token(self) -> str: ...


@dataclass(frozen=True)
class FixedClaudeCodeToken:
    """Jeton longue durée (`claude setup-token`) lu une fois dans l'environnement : le cas de la production."""

    token: str

    def read_token(self) -> str:
        return self.token


class ClaudeAgentSdkAnswerClient:
    """Implémentation réelle (SDK Claude Agent). Une instance sert plusieurs réponses, une par thread."""

    def __init__(self, token_source: ClaudeCodeTokenSource) -> None:
        # Relu avant chaque réponse : en développement, le jeton est remplacé quand il expire
        # (development_token_file_source.py) ; en production, c'est toujours le même.
        self._token_source = token_source

    def generate_answer(
        self,
        request: ClaudeCodeAnswerRequest,
        on_text_received: Callable[[str], None],
        run_tool: Callable[[str, dict[str, Any]], ClaudeCodeToolOutcome],
    ) -> ClaudeCodeAnswerResult:
        """Bloque jusqu'à la fin de la session. Lève ClaudeCodeUnavailableError si elle échoue."""
        # Chaque réponse tourne dans son propre thread du worker : une boucle asyncio dédiée par réponse.
        return asyncio.run(self._generate_answer(request, on_text_received, run_tool))

    async def _generate_answer(self, request, on_text_received, run_tool) -> ClaudeCodeAnswerResult:
        from claude_agent_sdk import (  # import local : le SDK n'est nécessaire que dans le conteneur ia_worker
            AssistantMessage,
            ClaudeAgentOptions,
            CLINotFoundError,
            PermissionResultDeny,
            ProcessError,
            ResultMessage,
            StreamEvent,
            create_sdk_mcp_server,
            query,
            tool,
        )

        result = ClaudeCodeAnswerResult(text="")
        oauth_token = await asyncio.to_thread(self._token_source.read_token)
        text_parts: list[str] = []
        allowed_tool_names = {f"mcp__{TOOL_SERVER_NAME}__{definition.name}" for definition in request.tools}

        def build_sdk_tool(definition: ClaudeCodeToolDefinition):
            @tool(definition.name, definition.description, definition.input_schema)
            async def handler(arguments: dict[str, Any]) -> dict[str, Any]:
                result.tool_names_used.append(definition.name)
                # Requêtes courtes (5 s au plus côté base) : exécutées dans un thread pour ne pas bloquer le flux.
                outcome = await asyncio.to_thread(run_tool, definition.name, arguments or {})
                response: dict[str, Any] = {"content": [{"type": "text", "text": outcome.content_for_claude}]}
                if outcome.is_error:
                    response["is_error"] = True
                return response

            return handler

        async def refuse_any_other_tool(tool_name: str, _tool_input: dict[str, Any], _context: Any):
            # N'est appelé que pour un outil non pré-autorisé : tout ce qui n'est pas une recherche de l'application.
            logger.warning("Outil refusé à Claude Code : %s", tool_name[:80])
            return PermissionResultDeny(message="Outil non autorisé : seules les recherches de l'application le sont.")

        tool_server = create_sdk_mcp_server(TOOL_SERVER_NAME, tools=[build_sdk_tool(definition) for definition in request.tools])
        with tempfile.TemporaryDirectory(prefix="ia_session_") as empty_working_directory:
            options = ClaudeAgentOptions(
                tools=[],
                allowed_tools=sorted(allowed_tool_names),
                disallowed_tools=list(BUILT_IN_TOOLS_ALWAYS_REFUSED),
                can_use_tool=refuse_any_other_tool,
                mcp_servers={TOOL_SERVER_NAME: tool_server},
                system_prompt=request.system_prompt,
                model=request.model,
                effort=request.effort,
                max_turns=request.maximum_turns,
                include_partial_messages=True,
                setting_sources=[],
                cwd=empty_working_directory,
                env={
                    "CLAUDE_CODE_OAUTH_TOKEN": oauth_token,
                    # Une clé API éventuellement présente dans l'environnement primerait sur l'abonnement : retirée.
                    "ANTHROPIC_API_KEY": "",
                    "DISABLE_AUTOUPDATER": "1",
                    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
                    "DISABLE_TELEMETRY": "1",
                },
                stderr=lambda line: logger.debug("claude: %s", line[:300]),
            )
            # Une erreur annoncée par Claude Code est notée puis levée APRÈS la fin du flux : interrompre la lecture
            # au milieu laisse le générateur du SDK se fermer plus tard, hors contexte (erreur « aclose() »).
            reported_error_message: str | None = None
            try:
                async for message in query(prompt=_single_user_message(request.prompt), options=options):
                    if isinstance(message, StreamEvent):
                        text_delta = _extract_text_delta(message.event)
                        if text_delta:
                            text_parts.append(text_delta)
                            on_text_received(text_delta)
                    elif isinstance(message, AssistantMessage):
                        result.model = message.model or result.model
                        if message.error and reported_error_message is None:
                            if message.error == "authentication_failed":
                                self._report_authentication_failure()
                            reported_error_message = _describe_assistant_error(
                                message.error, _read_assistant_message_text(message)
                            )
                    elif isinstance(message, ResultMessage):
                        result.session_id = message.session_id
                        result.turn_count = message.num_turns
                        result.stop_reason = message.stop_reason
                        result.input_tokens, result.output_tokens = _read_token_usage(message.usage)
                        if message.subtype == "error_max_turns":
                            result.is_turn_limit_reached = True
                        elif message.is_error and reported_error_message is None:
                            reported_error_message = _describe_result_error(message.result)
            except CLINotFoundError as cli_error:
                raise ClaudeCodeUnavailableError("Claude Code est introuvable dans le conteneur ia_worker (image à reconstruire).") from cli_error
            except ProcessError as process_error:
                # Claude Code quitte souvent en erreur APRÈS avoir annoncé la cause : on garde la cause, plus parlante.
                raise ClaudeCodeUnavailableError(
                    reported_error_message or
                    f"Claude Code s'est arrêté en erreur (code {process_error.exit_code}). Vérifier CLAUDE_CODE_OAUTH_TOKEN "
                    "et les journaux : docker compose logs ia_worker."
                ) from process_error
            except Exception as session_error:
                # Le SDK signale aussi un arrêt de Claude Code par une simple Exception (« Command failed ... »).
                if reported_error_message is None:
                    logger.warning("Session Claude Code interrompue : %s", str(session_error)[:200])
                    raise ClaudeCodeUnavailableError(
                        f"Échange avec Claude Code impossible ({type(session_error).__name__}). "
                        "Détail : docker compose logs ia_worker."
                    ) from session_error
            if reported_error_message is not None:
                raise ClaudeCodeUnavailableError(reported_error_message)
        result.text = "".join(text_parts)
        return result


    def _report_authentication_failure(self) -> None:
        # Seule la source de développement sait demander un nouveau jeton ; le jeton fixe n'a rien à faire.
        report_failure = getattr(self._token_source, "report_authentication_failure", None)
        if report_failure is not None:
            report_failure()


async def _single_user_message(prompt: str):
    """La question, en mode flux (exigé par `can_use_tool`) ; le SDK ferme l'entrée après le résultat final."""
    yield {"type": "user", "message": {"role": "user", "content": prompt}, "parent_tool_use_id": None, "session_id": ""}


def _extract_text_delta(event: dict[str, Any]) -> str:
    if event.get("type") != "content_block_delta":
        return ""
    delta = event.get("delta") or {}
    return delta.get("text", "") if delta.get("type") == "text_delta" else ""


def _read_token_usage(usage: dict[str, Any] | None) -> tuple[int, int]:
    usage = usage or {}
    input_tokens = sum(
        int(usage.get(key) or 0)
        for key in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    )
    return input_tokens, int(usage.get("output_tokens") or 0)


def _read_assistant_message_text(message: Any) -> str:
    """Texte d'un message de Claude Code ; en cas d'erreur, c'est le message renvoyé par le service (« API Error: … »)."""
    return " ".join(str(getattr(block, "text", "")) for block in (getattr(message, "content", None) or [])).strip()


ADMINISTRATOR_CONTACT_SUFFIX = " Si le problème persiste, prévenez un administrateur."

# Message montré à l'utilisateur (langage simple, sans détail technique) et consigne technique écrite dans les journaux
# du worker pour l'administrateur. L'application est utilisée par toute l'équipe : ni nom de variable, ni commande, ni
# nom de conteneur dans ce que voit l'analyste.
ASSISTANT_ERROR_EXPLANATIONS = {
    "authentication_failed": (
        "L'assistant IA n'est pas connecté à son abonnement pour le moment." + ADMINISTRATOR_CONTACT_SUFFIX,
        "jeton CLAUDE_CODE_OAUTH_TOKEN absent, expiré ou révoqué : le régénérer avec « claude setup-token », "
        "le mettre dans le .env puis relancer ia_worker.",
    ),
    "billing_error": (
        "L'abonnement de l'assistant IA ne permet pas cette utilisation." + ADMINISTRATOR_CONTACT_SUFFIX,
        "erreur de facturation : vérifier l'abonnement Claude du compte utilisé.",
    ),
    "rate_limit": (
        "Limite d'utilisation de l'assistant IA atteinte : réessayez un peu plus tard.",
        "limite d'utilisation de l'abonnement Claude atteinte.",
    ),
    "server_error": (
        "Le service de l'assistant IA est momentanément indisponible : réessayez dans quelques minutes.",
        "erreur serveur côté Claude.",
    ),
    "invalid_request": (
        "L'assistant IA n'a pas pu traiter la demande." + ADMINISTRATOR_CONTACT_SUFFIX,
        "requête refusée (modèle ou réglage invalide : voir AI_ASSISTANT_MODEL).",
    ),
}
UNKNOWN_ASSISTANT_ERROR_MESSAGE = "L'assistant IA n'a pas pu répondre. Réessayez." + ADMINISTRATOR_CONTACT_SUFFIX


def _describe_assistant_error(error_code: str, error_detail: str = "") -> str:
    """Message simple pour l'utilisateur ; la cause technique (code, texte du service) part dans les journaux."""
    detail = error_detail.replace("\n", " ")[:300]
    if "claude_code_version_too_old" in detail or "does not support this model" in detail:
        logger.warning(
            "Claude Code trop ancien pour ce modèle : mettre à jour claude-agent-sdk (requirements.txt) puis "
            "reconstruire l'image ia_worker. Détail : %s", detail,
        )
        return UNKNOWN_ASSISTANT_ERROR_MESSAGE
    user_message, administrator_instruction = ASSISTANT_ERROR_EXPLANATIONS.get(
        error_code, (UNKNOWN_ASSISTANT_ERROR_MESSAGE, "erreur non répertoriée.")
    )
    logger.warning("Claude Code (%s) : %s Détail : %s", error_code, administrator_instruction, detail or "aucun")
    return user_message


def _describe_result_error(result_text: str | None) -> str:
    detail = (result_text or "").strip().replace("\n", " ")[:200]
    lowered = detail.lower()
    if "login" in lowered or "auth" in lowered or "token" in lowered or "api key" in lowered:
        return _describe_assistant_error("authentication_failed", detail)
    if "limit" in lowered:
        return _describe_assistant_error("rate_limit", detail)
    return _describe_assistant_error("unknown", detail)


def describe_tool_input_for_logs(tool_input: dict[str, Any]) -> str:
    """Paramètres d'une recherche, abrégés pour un journal (jamais de résultat ni de donnée de log)."""
    return json.dumps(tool_input, ensure_ascii=False, default=str)[:200]
