"""Contrôle d'accès de l'API JSON du backend (`/api/...`), appliqué à toutes ses routes par backend/main.py.

Deux façons d'être admis :
1. un cookie de session valide (le même que celui de l'interface : un analyste connecté peut appeler l'API) ;
2. l'en-tête `X-Service-Interne` portant le jeton interne (read_internal_service_token) : utilisé par le conteneur
   frontend pour ses appels au backend (web_interface/backend_gateway.py), qui ne passent pas par le navigateur.
Sinon : 401. Les routes de paramètres (`/api/parametres/...`) utilisent require_administrator_api_caller : une session
d'analyste y reçoit 403, comme dans l'interface. Aucune route de l'API ne gère les comptes : la gestion des comptes (réservée aux administrateurs) n'existe
que dans l'interface, où elle est protégée par web_interface/authentication.py.
"""

import hashlib
import hmac
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from backend.core.database import get_database_session
from backend.core.settings import get_application_settings
from backend.features.user_accounts import service as user_accounts_service
from backend.features.user_accounts.schemas import SignedInUser

SESSION_COOKIE_NAME = "soc_session"
INTERNAL_SERVICE_HEADER_NAME = "X-Service-Interne"


def require_authenticated_api_caller(
    request: Request, database_session: Annotated[Session, Depends(get_database_session)]
) -> SignedInUser | None:
    """Laisse passer un utilisateur connecté (retourné) ou le service frontend (None). Lève HTTPException 401."""
    if is_internal_service_request(request):
        return None
    signed_in_user = user_accounts_service.read_signed_in_user(
        database_session, request.cookies.get(SESSION_COOKIE_NAME)
    )
    if signed_in_user is None:
        raise HTTPException(status_code=401, detail="Authentification requise.")
    return signed_in_user


def require_administrator_api_caller(
    caller: Annotated[SignedInUser | None, Depends(require_authenticated_api_caller)],
) -> SignedInUser | None:
    """Comme require_authenticated_api_caller, mais une session d'analyste est refusée. Lève HTTPException 401/403.

    Le service frontend (caller None) est admis : il ne relaie que des actions déjà autorisées par l'interface.
    """
    if caller is not None and not caller.is_administrator:
        raise HTTPException(status_code=403, detail="Réservé aux administrateurs.")
    return caller


def is_internal_service_request(request: Request) -> bool:
    """Vrai si l'en-tête porte le jeton interne attendu (comparaison en temps constant)."""
    received_token = request.headers.get(INTERNAL_SERVICE_HEADER_NAME, "")
    return bool(received_token) and hmac.compare_digest(received_token.encode(), read_internal_service_token().encode())


def read_internal_service_token() -> str:
    """Jeton des appels frontend -> backend : INTERNAL_SERVICE_TOKEN s'il est défini, sinon dérivé de DATABASE_URL.

    Pourquoi dériver : les deux conteneurs ont déjà la même DATABASE_URL (avec le mot de passe de la base), secret qui
    donne de toute façon un accès complet aux données. Sans ce repli, un .env sans INTERNAL_SERVICE_TOKEN casserait
    toutes les pages (chacune lit l'état de la collecte auprès du backend).
    """
    settings = get_application_settings()
    if settings.internal_service_token:
        return settings.internal_service_token
    return hmac.new(settings.database_url.encode(), b"intelligentsia-soc-frontend-backend", hashlib.sha256).hexdigest()
