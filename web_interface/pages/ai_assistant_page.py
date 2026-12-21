"""Onglet « Assistant IA » (`/ia`) : l'analyste pose une question, Claude cherche dans la base et répond en direct.

Pages : `/ia` (discussion plein écran, façon messagerie) et `/ia/historique` (toutes les conversations du navigateur).
Le menu latéral porte deux boutons : « Nouvelle conversation » et « Historique » (mini-fenêtre, GET /ia/historique/liste).

Parcours d'une question (détail : docs/technical/ai_assistant.md) :
1. le script `static/js/ai_assistant_page.js` envoie la question en JSON à `POST /ia/questions` ;
2. le service l'enregistre avec une réponse « en attente » : PostgreSQL envoie le signal `ia_nouvelle_question`,
   le worker `ia_worker` lance Claude Code, qui écrit sa réponse par morceaux dans la base ;
3. le script ouvre `GET /ia/reponses/{id}/flux` (Server-Sent Events) : à chaque signal `ia_fragment` (nouveau
   morceau) cette route relit la base et pousse le morceau ; au signal `ia_reponse_terminee` (Claude a fini),
   elle envoie la réponse complète. Sans signal, elle relit d'elle-même toutes les quelques secondes (secours).

Identité : pas encore d'authentification ; un cookie aléatoire (`soc_ia_utilisateur`) distingue les navigateurs.
Chacun ne voit que ses conversations. Ce n'est PAS une protection forte : voir la doc avant d'ouvrir l'accès au réseau.

Sécurité de l'affichage : la réponse de Claude est du texte, rendu par le script en éléments DOM (textContent),
jamais en HTML. Ni lien ni image n'est créé (canal classique de fuite de données) ; la page envoie en plus une
politique de sécurité du contenu (CSP) qui interdit les images, scripts et connexions vers d'autres sites.
"""

import contextlib
import json
import time
from collections.abc import AsyncIterator, Iterator
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Body, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from backend.core.database import get_database_session
from backend.core.domain_errors import DomainError, ResourceNotFoundError
from backend.core.http_error_handlers import find_http_status_code_for_domain_error
from backend.features.ai_assistant import service as ai_assistant_service
from backend.features.ai_assistant.ai_assistant_settings import get_ai_assistant_settings
from backend.features.ai_assistant.schemas import AiConversationSummaryRead, AiQuestionCreate
from web_interface.ai_answer_signal_hub import ai_answer_signal_hub
from web_interface.application_layout import build_application_layout_context
from web_interface.display_formatting import format_datetime_for_display
from web_interface.template_rendering import render_page

ai_assistant_page_router = APIRouter()

USER_IDENTIFIER_COOKIE_NAME = "soc_ia_utilisateur"
USER_IDENTIFIER_COOKIE_MAXIMUM_AGE_SECONDS = 400 * 24 * 3600
# Relecture de secours : rapide sans signaux (SQLite, tests), espacée quand PostgreSQL signale chaque morceau.
FALLBACK_READ_INTERVAL_WITHOUT_SIGNALS_SECONDS = 0.2
FALLBACK_READ_INTERVAL_WITH_SIGNALS_SECONDS = 1.0
STREAM_KEEPALIVE_INTERVAL_SECONDS = 15.0
# Une réponse qui n'avance plus pendant ce délai est abandonnée par le flux (le navigateur peut le rouvrir).
STREAM_MAXIMUM_DURATION_SECONDS = 15 * 60

# Interdit tout chargement ou envoi vers un autre site depuis cette page (images, scripts, requêtes).
# Les polices Google sont déjà utilisées par toute l'interface ; les styles en ligne restent permis (attributs style).
AI_ASSISTANT_CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self'; connect-src 'self'; img-src 'self' data:; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; "
    "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)

EXAMPLE_QUESTIONS = (
    "Résume l'activité des dernières 24 heures : volumes, criticités, événements marquants.",
    "Quelles adresses IP sources génèrent le plus d'échecs de connexion VPN cette semaine ?",
    "Quels incidents sont encore ouverts, et lesquels sont les plus critiques ?",
    "Existe-t-il un playbook pour une attaque par force brute sur le VPN ? Résume ses étapes avec sa source.",
)


@ai_assistant_page_router.get("/ia", response_class=HTMLResponse)
def show_ai_assistant_page(
    request: Request,
    database_session: Annotated[Session, Depends(get_database_session)],
    conversation: UUID | None = None,
) -> HTMLResponse:
    """Page de l'assistant, plein écran : conversation ouverte (ou accueil) et zone de saisie.

    Les conversations du navigateur s'ouvrent depuis le bouton « Historique » du menu latéral (mini-fenêtre).
    """
    user_identifier, is_new_user_identifier = _read_or_create_user_identifier(request)
    active_conversation = None
    if conversation is not None:
        with contextlib.suppress(ResourceNotFoundError):
            active_conversation = ai_assistant_service.read_conversation(database_session, conversation, user_identifier)
    settings = get_ai_assistant_settings()
    response = render_page(
        request,
        "ai_assistant.html",
        {
            # Page plein écran façon messagerie : pas d'en-tête de page (le titre reste dans le fil d'Ariane).
            **build_application_layout_context(database_session, "assistant_ia", "Assistant IA", ""),
            "active_navigation_sub_key": "" if active_conversation else "nouvelle_conversation",
            "active_conversation": active_conversation,
            "assistant_state": ai_assistant_service.read_assistant_state(database_session, user_identifier),
            "maximum_question_length": settings.ai_assistant_maximum_question_length,
            "example_questions": EXAMPLE_QUESTIONS,
        },
    )
    return _finish_ai_page_response(response, user_identifier, is_new_user_identifier)


@ai_assistant_page_router.get("/ia/historique", response_class=HTMLResponse)
def show_ai_conversation_history_page(
    request: Request,
    database_session: Annotated[Session, Depends(get_database_session)],
) -> HTMLResponse:
    """Historique : toutes les conversations de ce navigateur (les plus récentes d'abord), pour en rouvrir une."""
    user_identifier, is_new_user_identifier = _read_or_create_user_identifier(request)
    conversations = ai_assistant_service.list_conversations(database_session, user_identifier)
    response = render_page(
        request,
        "ai_assistant_history.html",
        {
            **build_application_layout_context(
                database_session,
                "assistant_ia",
                "Historique des conversations",
                "Vos échanges avec l'assistant IA. Ils ne sont visibles que depuis ce navigateur.",
            ),
            "active_navigation_sub_key": "historique_conversations",
            "conversations": conversations,
        },
    )
    return _finish_ai_page_response(response, user_identifier, is_new_user_identifier)


@ai_assistant_page_router.get("/ia/historique/liste")
def list_ai_conversations_for_sidebar_popup(
    request: Request,
    database_session: Annotated[Session, Depends(get_database_session)],
) -> JSONResponse:
    """Conversations de ce navigateur pour la mini-fenêtre « Historique » du menu latéral (toutes les pages).

    JSON `[{"url", "titre", "detail"}]`, les plus récentes d'abord. Le script l'affiche avec textContent (jamais en HTML).
    Un navigateur sans cookie reçoit une liste vide : aucun identifiant n'est créé ici.
    """
    user_identifier, is_new_user_identifier = _read_or_create_user_identifier(request)
    conversations = (
        [] if is_new_user_identifier else ai_assistant_service.list_conversations(database_session, user_identifier)
    )
    return JSONResponse(
        [_describe_conversation_for_popup(conversation) for conversation in conversations],
        headers={"Cache-Control": "no-store"},
    )


def _describe_conversation_for_popup(conversation: AiConversationSummaryRead) -> dict[str, str]:
    return {
        "url": f"/ia?conversation={conversation.id}",
        "titre": conversation.titre,
        "detail": format_datetime_for_display(conversation.updated_at),
    }


def _finish_ai_page_response(response: HTMLResponse, user_identifier: str, is_new_user_identifier: bool) -> HTMLResponse:
    """En-têtes communs aux pages de l'assistant : CSP stricte, pas de cache, cookie du navigateur si nouveau."""
    response.headers["Content-Security-Policy"] = AI_ASSISTANT_CONTENT_SECURITY_POLICY
    response.headers["Cache-Control"] = "no-store"
    if is_new_user_identifier:
        _set_user_identifier_cookie(response, user_identifier)
    return response


@ai_assistant_page_router.post("/ia/questions")
def ask_ai_assistant_question(
    request: Request,
    database_session: Annotated[Session, Depends(get_database_session)],
    question_payload: Annotated[dict[str, Any], Body()],
) -> JSONResponse:
    """Enregistre la question (JSON : question, conversation_id facultatif, nom_affiche facultatif).

    Réponses JSON uniquement (appelée par le script) : 201 + identifiants, ou {detail} avec 404 / 409 / 422.
    L'identifiant d'utilisateur vient du cookie, jamais du corps de la requête.
    """
    user_identifier, is_new_user_identifier = _read_or_create_user_identifier(request)
    try:
        question_to_create = AiQuestionCreate.model_validate(
            {**_keep_known_question_fields(question_payload), "identifiant_utilisateur": user_identifier}
        )
        created = ai_assistant_service.ask_question(database_session, question_to_create)
    except ValidationError:
        return JSONResponse({"detail": "Question vide ou invalide."}, status_code=422)
    except DomainError as domain_error:
        return JSONResponse(
            {"detail": domain_error.message, "error_code": domain_error.error_code},
            status_code=find_http_status_code_for_domain_error(domain_error),
        )
    response = JSONResponse(created.model_dump(mode="json"), status_code=201)
    if is_new_user_identifier:
        _set_user_identifier_cookie(response, user_identifier)
    return response


@ai_assistant_page_router.get("/ia/reponses/{message_id}/progression")
def read_ai_answer_progress(
    request: Request,
    message_id: UUID,
    database_session: Annotated[Session, Depends(get_database_session)],
    apres: int = 0,
) -> JSONResponse:
    """Nouveaux morceaux de la réponse (JSON) : solution de repli quand le navigateur ne garde pas le flux ouvert."""
    user_identifier, _ = _read_or_create_user_identifier(request)
    try:
        progress = ai_assistant_service.read_answer_progress(database_session, message_id, user_identifier, max(apres, 0))
    except ResourceNotFoundError as not_found_error:
        return JSONResponse({"detail": not_found_error.message}, status_code=404)
    return JSONResponse(progress.model_dump(mode="json"))


@ai_assistant_page_router.get("/ia/reponses/{message_id}/flux")
async def stream_ai_answer(request: Request, message_id: UUID, apres: int = 0) -> StreamingResponse:
    """Flux Server-Sent Events : événements `fragment` (morceau de texte, recherche, état) puis `fin` (réponse complète).

    Les lectures en base sont faites hors de la boucle d'événements (threadpool) : un flux lent ne bloque pas les autres.
    """
    user_identifier, _ = _read_or_create_user_identifier(request)
    ai_answer_signal_hub.start_if_possible()

    def read_progress(after_fragment_id: int):
        with _open_database_session(request) as database_session:
            return ai_assistant_service.read_answer_progress(database_session, message_id, user_identifier, after_fragment_id)

    async def produce_events() -> AsyncIterator[str]:
        after_fragment_id = max(apres, 0)
        started_at = time.monotonic()
        last_sent_at = time.monotonic()
        yield "retry: 2000\n\n"
        while True:
            if await request.is_disconnected():
                return
            try:
                progress = await run_in_threadpool(read_progress, after_fragment_id)
            except ResourceNotFoundError:
                yield _format_server_sent_event("erreur", {"detail": "Réponse introuvable."})
                return
            for fragment in progress.fragments:
                after_fragment_id = fragment.id
                yield _format_server_sent_event("fragment", fragment.model_dump(mode="json"), event_id=fragment.id)
                last_sent_at = time.monotonic()
            if progress.message_final is not None:
                yield _format_server_sent_event("fin", progress.message_final.model_dump(mode="json"))
                return
            if time.monotonic() - started_at > STREAM_MAXIMUM_DURATION_SECONDS:
                yield _format_server_sent_event("erreur", {"detail": "La réponse ne progresse plus : rechargez la page."})
                return
            if time.monotonic() - last_sent_at > STREAM_KEEPALIVE_INTERVAL_SECONDS:
                # Commentaire SSE : garde la connexion ouverte à travers les proxys.
                yield ": attente\n\n"
                last_sent_at = time.monotonic()
            await ai_answer_signal_hub.wait_for_answer_signal(
                str(message_id),
                FALLBACK_READ_INTERVAL_WITH_SIGNALS_SECONDS
                if ai_answer_signal_hub.is_listening
                else FALLBACK_READ_INTERVAL_WITHOUT_SIGNALS_SECONDS,
            )

    return StreamingResponse(
        produce_events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _format_server_sent_event(event_name: str, data: dict[str, Any], event_id: int | None = None) -> str:
    lines = [f"event: {event_name}"]
    if event_id is not None:
        lines.append(f"id: {event_id}")
    # json.dumps échappe les retours à la ligne : une seule ligne `data:` par événement.
    lines.append(f"data: {json.dumps(data, ensure_ascii=False)}")
    return "\n".join(lines) + "\n\n"


def _keep_known_question_fields(question_payload: dict[str, Any]) -> dict[str, Any]:
    return {key: question_payload[key] for key in ("question", "conversation_id", "nom_affiche") if key in question_payload}


def _read_or_create_user_identifier(request: Request) -> tuple[str, bool]:
    """Identifiant du navigateur lu dans le cookie, ou nouvel identifiant aléatoire (à poser dans la réponse)."""
    cookie_value = request.cookies.get(USER_IDENTIFIER_COOKIE_NAME, "")
    if 8 <= len(cookie_value) <= 64 and all(character.isalnum() or character == "-" for character in cookie_value):
        return cookie_value, False
    return str(uuid4()), True


def _set_user_identifier_cookie(response, user_identifier: str) -> None:
    response.set_cookie(
        USER_IDENTIFIER_COOKIE_NAME,
        user_identifier,
        max_age=USER_IDENTIFIER_COOKIE_MAXIMUM_AGE_SECONDS,
        httponly=True,
        samesite="strict",
    )


@contextlib.contextmanager
def _open_database_session(request: Request) -> Iterator[Session]:
    """Session ouverte par la même dépendance que les routes (remplaçable dans les tests), pour la durée d'une lecture.

    Le flux dure plusieurs minutes : il ne garde pas une session ouverte, il en prend une courte à chaque lecture.
    """
    session_provider = request.app.dependency_overrides.get(get_database_session, get_database_session)
    session_generator = session_provider()
    database_session = next(session_generator)
    try:
        yield database_session
    finally:
        with contextlib.suppress(StopIteration):
            next(session_generator)
