"""Branchement de l'interface web sur l'application FastAPI : pages, fichiers statiques, pages d'erreur HTML,
contrôle d'accès (connexion obligatoire, voir authentication.py) et en-têtes de sécurité.

Appelé par `web_interface/main.py`. Les erreurs des pages sont affichées en HTML ; les réponses `/api` gardent leur
format JSON, utile pour signaler qu'aucune route API n'est servie par le frontend.
"""

from pathlib import Path
from urllib.parse import quote

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.exception_handlers import http_exception_handler

from backend.core.domain_errors import DomainError
from backend.core.http_error_handlers import (
    convert_domain_error_to_json_response,
    find_http_status_code_for_domain_error,
)
from web_interface.authentication import (
    AdministratorRoleRequiredError,
    CrossSiteRequestRejectedError,
    SignInRequiredError,
    require_administrator,
    require_signed_in_user,
)
from web_interface.pages.ai_assistant_page import ai_assistant_page_router
from web_interface.pages.alerts_page import alerts_page_router
from web_interface.pages.dashboard_page import dashboard_page_router
from web_interface.pages.incident_creation_page import incident_creation_page_router
from web_interface.pages.incident_detail_page import incident_detail_page_router
from web_interface.pages.incident_report_page import incident_report_page_router
from web_interface.pages.incidents_page import incidents_page_router
from web_interface.pages.journals_page import journals_page_router
from web_interface.pages.playbooks_pages import playbooks_pages_router
from web_interface.pages.raw_syslog_feed_page import raw_syslog_feed_page_router
from web_interface.pages.settings_audit_journal_page import settings_audit_journal_page_router
from web_interface.pages.settings_claude_access_page import settings_claude_access_page_router
from web_interface.pages.settings_incident_response_page import settings_incident_response_page_router
from web_interface.pages.settings_users_page import settings_users_page_router
from web_interface.pages.sign_in_page import sign_in_page_router
from web_interface.template_rendering import page_templates

STATIC_FILES_DIRECTORY = Path(__file__).resolve().parent / "static"


class RevalidatedStaticFiles(StaticFiles):
    """Fichiers statiques que le navigateur revalide à chaque chargement (réponse 304 s'ils n'ont pas changé).

    Sans en-tête Cache-Control, Chrome réutilisait d'anciennes feuilles de style après une mise à jour : la page
    nouvelle s'affichait avec le style d'avant. La revalidation par ETag ne coûte qu'une petite requête.
    """

    def file_response(self, *arguments, **keyword_arguments):
        response = super().file_response(*arguments, **keyword_arguments)
        response.headers["Cache-Control"] = "no-cache"
        return response

# Pages ouvertes à tout compte connecté (administrateur ou analyste).
PAGE_ROUTERS = [
    dashboard_page_router,
    incidents_page_router,
    # Avant la fiche : sinon « nouveau » et « rapport » seraient lus comme des identifiants d'incident (422).
    incident_creation_page_router,
    incident_report_page_router,
    incident_detail_page_router,
    alerts_page_router,
    journals_page_router,
    raw_syslog_feed_page_router,
    ai_assistant_page_router,
]

# Toute la section Paramètres (/parametres/...) : administrateurs seulement. Un analyste reçoit 403, qu'il passe par
# un lien, tape l'adresse ou envoie un formulaire à la main. Le menu masque aussi ces entrées, mais par simple confort.
ADMINISTRATOR_PAGE_ROUTERS = [
    settings_incident_response_page_router,
    playbooks_pages_router,
    settings_audit_journal_page_router,
    settings_users_page_router,
    settings_claude_access_page_router,
]

# En-têtes ajoutés à toutes les réponses : pas d'affichage dans un cadre d'un autre site (clic piégé), pas de
# devinette du type de fichier, adresse des pages jamais envoyée à un autre site.
SECURITY_HEADERS = {
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}

ERROR_TITLES_BY_STATUS_CODE = {
    403: "Accès refusé",
    404: "Page introuvable",
    409: "Action impossible",
    422: "Demande invalide",
    502: "Service temporairement indisponible",
}


def register_web_interface(application: FastAPI, api_path_prefix: str) -> None:
    """Ajoute les pages et les fichiers statiques ; installe les gestionnaires d'erreurs HTML/JSON selon l'adresse."""
    application.mount("/static", RevalidatedStaticFiles(directory=str(STATIC_FILES_DIRECTORY)), name="static")
    # Seule la page de connexion est publique ; toutes les autres exigent une session (contrôlée par le serveur).
    application.include_router(sign_in_page_router, include_in_schema=False)
    for page_router in PAGE_ROUTERS:
        application.include_router(page_router, include_in_schema=False, dependencies=[Depends(require_signed_in_user)])
    for administrator_page_router in ADMINISTRATOR_PAGE_ROUTERS:
        application.include_router(
            administrator_page_router, include_in_schema=False, dependencies=[Depends(require_administrator)]
        )

    @application.middleware("http")
    async def add_security_headers(request: Request, call_next):
        response = await call_next(request)
        for header_name, header_value in SECURITY_HEADERS.items():
            response.headers.setdefault(header_name, header_value)
        return response

    def is_api_request(request: Request) -> bool:
        return request.url.path.startswith(f"{api_path_prefix}/") or request.url.path.startswith("/static/")

    async def handle_domain_error(request: Request, domain_error: DomainError):
        if is_api_request(request):
            return await convert_domain_error_to_json_response(request, domain_error)
        return _render_error_page(request, find_http_status_code_for_domain_error(domain_error), domain_error.message)

    async def handle_request_validation_error(request: Request, validation_error: RequestValidationError):
        if is_api_request(request):
            return await request_validation_exception_handler(request, validation_error)
        return _render_error_page(request, 422, "Un paramètre de l'adresse ou du formulaire est invalide.")

    async def handle_http_error(request: Request, http_error: StarletteHTTPException):
        if is_api_request(request) or http_error.status_code not in ERROR_TITLES_BY_STATUS_CODE:
            return await http_exception_handler(request, http_error)
        error_message = (
            str(http_error.detail)
            if http_error.status_code == 502
            else "Cette page n'existe pas."
        )
        return _render_error_page(request, http_error.status_code, error_message)

    async def handle_sign_in_required(request: Request, _error: SignInRequiredError):
        # Navigation (GET d'une page) : retour vers la page demandée après connexion. Script (fetch, flux) : 401 JSON,
        # que le script affiche au lieu de recevoir la page de connexion en guise de réponse.
        if _is_page_navigation(request):
            requested_path = request.url.path + (f"?{request.url.query}" if request.url.query else "")
            return RedirectResponse(f"/connexion?suivant={quote(requested_path, safe='')}", status_code=303)
        if "text/html" in request.headers.get("accept", ""):
            return RedirectResponse("/connexion", status_code=303)
        return JSONResponse({"detail": "Session expirée : reconnectez-vous."}, status_code=401)

    async def handle_administrator_role_required(request: Request, _error: AdministratorRoleRequiredError):
        message = "Cette section est réservée aux administrateurs."
        if "text/html" not in request.headers.get("accept", ""):
            return JSONResponse({"detail": message}, status_code=403)
        return _render_error_page(request, 403, message)

    async def handle_cross_site_request(request: Request, _error: CrossSiteRequestRejectedError):
        return _render_error_page(request, 403, "Formulaire refusé : il n'a pas été envoyé depuis cette application.")

    application.add_exception_handler(SignInRequiredError, handle_sign_in_required)
    application.add_exception_handler(AdministratorRoleRequiredError, handle_administrator_role_required)
    application.add_exception_handler(CrossSiteRequestRejectedError, handle_cross_site_request)
    application.add_exception_handler(DomainError, handle_domain_error)
    application.add_exception_handler(RequestValidationError, handle_request_validation_error)
    application.add_exception_handler(StarletteHTTPException, handle_http_error)


def _is_page_navigation(request: Request) -> bool:
    return request.method == "GET" and "text/html" in request.headers.get("accept", "")


def _render_error_page(request: Request, status_code: int, error_message: str):
    return page_templates.TemplateResponse(
        request=request,
        name="pages/error.html",
        context={"error_title": ERROR_TITLES_BY_STATUS_CODE.get(status_code, "Erreur"), "error_message": error_message},
        status_code=status_code,
    )
