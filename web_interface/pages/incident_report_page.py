"""Rapport d'incidents (`/incidents/rapport?incident=<id>&incident=<id>...`) : document à imprimer ou enregistrer en PDF.

Un seul incident depuis sa fiche, ou plusieurs cochés dans l'onglet « Traités ». Le PDF est produit par le navigateur
(fenêtre d'impression, mise en page dans static/css/incident_report.css) : aucune dépendance de plus sur le serveur.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from backend.core.database import get_database_session
from backend.features.incidents import incident_report
from backend.features.user_accounts.schemas import SignedInUser
from web_interface.application_layout import build_application_layout_context
from web_interface.authentication import require_signed_in_user
from web_interface.template_rendering import render_page

incident_report_page_router = APIRouter()


@incident_report_page_router.get("/incidents/rapport", response_class=HTMLResponse)
def show_incident_report_page(
    request: Request,
    database_session: Annotated[Session, Depends(get_database_session)],
    signed_in_user: Annotated[SignedInUser, Depends(require_signed_in_user)],
    incident: Annotated[list[UUID], Query()] = [],
) -> HTMLResponse:
    """Affiche le rapport. Sélection vide, incident absent ou encore ouvert → page d'erreur avec le motif."""
    report = incident_report.build_incident_report(database_session, incident)
    # Ce titre devient aussi le nom proposé pour le fichier PDF.
    report_title = (
        f"Rapport d'incident {report.incidents[0].incident.reference}"
        if len(report.incidents) == 1
        else f"Rapport sur {len(report.incidents)} incidents"
    )
    return render_page(
        request,
        "incident_report.html",
        {
            **build_application_layout_context(
                database_session, "incidents", report_title, "Vérifiez le contenu, puis enregistrez-le en PDF."
            ),
            "report": report,
            "report_author": signed_in_user.nom_affiche,
        },
    )
