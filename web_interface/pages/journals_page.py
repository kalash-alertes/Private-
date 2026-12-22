"""Page « Journaux » (`/journaux`) : source des alertes (démonstration ou FortiAnalyzer) et historique des imports
(réussites, échecs, nombres de logs). La collecte est automatique (boucle du backend) : pas de bouton manuel sur la page."""

from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from backend.core.database import get_database_session
from backend.core.pagination import PaginationParameters
from backend.features.import_runs import service as import_runs_service
from backend.features.import_runs.models import ImportRunStatus
from backend.features.import_runs.schemas import ImportRunListFilters
from web_interface import backend_gateway
from web_interface.application_layout import build_application_layout_context
from web_interface.display_formatting import IMPORT_RUN_STATUS_LABELS
from web_interface.page_number_navigation import RequestedPageNumber, compute_page_offset
from web_interface.template_rendering import render_page

journals_page_router = APIRouter()

IMPORT_RUNS_PER_PAGE = 25


@journals_page_router.get("/journaux", response_class=HTMLResponse)
def show_journals_page(
    request: Request,
    database_session: Annotated[Session, Depends(get_database_session)],
    statut: ImportRunStatus | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    page: RequestedPageNumber = None,
    notice: str | None = None,
) -> HTMLResponse:
    """Historique paginé des exécutions d'import, les plus récentes d'abord."""
    import_runs_page = import_runs_service.list_import_runs(
        database_session,
        ImportRunListFilters(statut=statut),
        PaginationParameters(limit=IMPORT_RUNS_PER_PAGE, offset=compute_page_offset(page, offset, IMPORT_RUNS_PER_PAGE)),
    )
    return render_page(
        request,
        "journals.html",
        {
            **build_application_layout_context(
                database_session,
                "journaux",
                "Journaux",
                "Réception des logs FortiAnalyzer et historique des collectes.",
                notice_key=notice,
            ),
            "collection_configuration": backend_gateway.read_collection_configuration(),
            "import_runs_page": import_runs_page,
            "import_run_statuses": list(IMPORT_RUN_STATUS_LABELS.items()),
            "selected_status": statut,
            "filter_query": urlencode({"statut": statut.value} if statut else {}),
        },
    )

