"""Appel en flux de l'API Claude (SDK officiel `anthropic`), derrière une interface simple et remplaçable.

L'assistant IA ne connaît que `ClaudeStreamingClient.stream_turn(...)` : un « tour » = une requête à l'API, dont le
texte est transmis morceau par morceau à `on_text_received`, et dont le résultat complet (blocs de contenu, appels
d'outils, jetons consommés) est rendu à la fin. Les tests utilisent un faux client qui implémente la même interface,
sans aucun appel réseau.

Choix d'API (vérifiés dans la documentation Anthropic, décembre 2026) :
- `client.beta.messages.stream(...)` + `fallbacks="default"` (bêta `server-side-fallback-2026-07-01`) : si le modèle
  décline une demande (faux positif des filtres de sécurité, possible sur des sujets « cyber »), l'API la rejoue
  d'elle-même sur un modèle de secours, dans le même appel ;
- `thinking` n'est pas envoyé : Opus 5.5 réfléchit toujours (mode adaptatif), la profondeur se règle par `effort` ;
- `cache_control` en haut de requête : la consigne et la liste des outils, identiques d'une question à l'autre,
  sont lues depuis le cache de l'API (environ 10 fois moins cher).
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import anthropic

SERVER_SIDE_FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ClaudeServiceUnavailableError(Exception):
    """L'API Claude n'a pas pu répondre (clé refusée, quota, réseau...). Le message est lisible par l'analyste."""


class ClaudeToolInputUnreadableError(Exception):
    """Les paramètres d'une recherche envoyés par Claude sont du JSON illisible : le tour doit être relancé."""


@dataclass(frozen=True)
class ClaudeToolUse:
    tool_use_id: str
    tool_name: str
    tool_input: Any


@dataclass
class ClaudeTurnResult:
    # Blocs de contenu exacts renvoyés par l'API (réflexion, texte, appels d'outils...), à rejouer tels quels.
    content_blocks: list[dict[str, Any]]
    stop_reason: str | None
    tool_uses: list[ClaudeToolUse] = field(default_factory=list)
    model: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    refusal_explanation: str | None = None


@dataclass(frozen=True)
class ClaudeTurnRequest:
    model: str
    system_prompt: str
    messages: Sequence[dict[str, Any]]
    tools: Sequence[dict[str, Any]]
    maximum_output_tokens: int
    effort: str
    # True au dernier tour autorisé : Claude ne peut plus lancer de recherche et doit conclure.
    is_tool_use_forbidden: bool = False


class ClaudeStreamingClient(Protocol):
    def stream_turn(self, request: ClaudeTurnRequest, on_text_received: Callable[[str], None]) -> ClaudeTurnResult:
        """Envoie un tour à Claude, transmet le texte au fil de l'eau, retourne le résultat complet."""
        ...


class AnthropicClaudeStreamingClient:
    """Implémentation réelle, sur le SDK Python officiel. Une instance est partagée par les threads du worker."""

    def __init__(self, api_key: str) -> None:
        # Le SDK réessaie déjà les erreurs passagères (429, 5xx, coupures) : pas de boucle de réessai ici.
        self._client = anthropic.Anthropic(api_key=api_key, max_retries=3, timeout=600.0)

    def stream_turn(self, request: ClaudeTurnRequest, on_text_received: Callable[[str], None]) -> ClaudeTurnResult:
        request_arguments: dict[str, Any] = {
            "model": request.model,
            "max_tokens": request.maximum_output_tokens,
            "system": request.system_prompt,
            "messages": list(request.messages),
            "tools": list(request.tools),
            "output_config": {"effort": request.effort},
            "cache_control": {"type": "ephemeral"},
            "betas": [SERVER_SIDE_FALLBACK_BETA],
            "fallbacks": "default",
        }
        if request.is_tool_use_forbidden:
            request_arguments["tool_choice"] = {"type": "none"}
        try:
            with self._client.beta.messages.stream(**request_arguments) as stream:
                for event in stream:
                    if event.type == "content_block_delta" and event.delta.type == "text_delta":
                        on_text_received(event.delta.text)
                final_message = stream.get_final_message()
        except anthropic.AuthenticationError as authentication_error:
            raise ClaudeServiceUnavailableError(
                "Clé API Anthropic refusée : vérifier ANTHROPIC_API_KEY dans le .env."
            ) from authentication_error
        except anthropic.PermissionDeniedError as permission_error:
            raise ClaudeServiceUnavailableError(
                "La clé API Anthropic n'a pas accès à ce modèle ou à cette fonction."
            ) from permission_error
        except anthropic.RateLimitError as rate_limit_error:
            raise ClaudeServiceUnavailableError(
                "Limite d'usage de l'API Anthropic atteinte (débit ou plafond de dépense) : réessayer plus tard."
            ) from rate_limit_error
        except anthropic.APIStatusError as status_error:
            raise ClaudeServiceUnavailableError(
                f"L'API Anthropic a renvoyé une erreur ({status_error.status_code})."
            ) from status_error
        except anthropic.APIConnectionError as connection_error:
            raise ClaudeServiceUnavailableError("Impossible de joindre l'API Anthropic (réseau).") from connection_error
        except ValueError as unreadable_tool_input_error:
            # Le SDK lève ValueError quand le JSON des paramètres d'un outil est illisible (voir la doc du SDK).
            raise ClaudeToolInputUnreadableError(str(unreadable_tool_input_error)) from unreadable_tool_input_error

        return _convert_final_message(final_message)


def _convert_final_message(final_message: Any) -> ClaudeTurnResult:
    content_blocks = [block.to_dict() for block in final_message.content]
    tool_uses = [
        ClaudeToolUse(tool_use_id=block.id, tool_name=block.name, tool_input=block.input)
        for block in final_message.content
        if block.type == "tool_use"
    ]
    refusal_explanation = None
    stop_details = getattr(final_message, "stop_details", None)
    if final_message.stop_reason == "refusal" and stop_details is not None:
        refusal_explanation = getattr(stop_details, "explanation", None)
    usage = final_message.usage
    input_tokens = (
        (usage.input_tokens or 0)
        + (getattr(usage, "cache_read_input_tokens", 0) or 0)
        + (getattr(usage, "cache_creation_input_tokens", 0) or 0)
    )
    return ClaudeTurnResult(
        content_blocks=content_blocks,
        stop_reason=final_message.stop_reason,
        tool_uses=tool_uses,
        model=final_message.model,
        input_tokens=input_tokens,
        output_tokens=usage.output_tokens or 0,
        refusal_explanation=refusal_explanation,
    )
