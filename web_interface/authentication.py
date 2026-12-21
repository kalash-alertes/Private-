"""Contrôle d'accès des pages : connexion obligatoire partout, gestion des comptes réservée aux administrateurs.

Appliqué CÔTÉ SERVEUR, jamais par le seul affichage :
- `require_signed_in_user` est posée sur TOUTES les routes des pages (web_interface_registration.py), sauf la page de
  connexion et /health. Sans session valide : redirection vers /connexion (navigation) ou 401 JSON (scripts) ;
- `require_administrator` est posée sur chaque route de la gestion des comptes : un analyste reçoit 403 même s'il
  tape l'adresse à la main ou envoie le formulaire lui-même ;
- `reject_cross_site_form_submission` refuse un POST venant d'un autre site (CSRF), en plus du cookie SameSite=Lax.
Le menu cache aussi l'entrée « Utilisateurs » aux analystes, mais c'est du confort, pas de la sécurité.
"""

from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from backend.core.database import get_database_session
from backend.features.user_accounts import service as user_accounts_service
from backend.features.user_accounts.authentication_dependencies import SESSION_COOKIE_NAME
from backend.features.user_accounts.schemas import SignedInUser

UNSAFE_HTTP_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


class SignInRequiredError(Exception):
    """Aucune session valide : la page demande une connexion."""


class AdministratorRoleRequiredError(Exception):
    """Utilisateur connecté, mais la page est réservée aux administrateurs."""


class CrossSiteRequestRejectedError(Exception):
    """Formulaire envoyé depuis un autre site que l'application."""


def require_signed_in_user(
    request: Request, database_session: Annotated[Session, Depends(get_database_session)]
) -> SignedInUser:
    """Utilisateur de la session (aussi rangé dans `request.state.signed_in_user` pour les gabarits).

    Lève SignInRequiredError si le cookie est absent, inconnu ou expiré.
    """
    reject_cross_site_form_submission(request)
    signed_in_user = user_accounts_service.read_signed_in_user(database_session, request.cookies.get(SESSION_COOKIE_NAME))
    if signed_in_user is None:
        raise SignInRequiredError()
    request.state.signed_in_user = signed_in_user
    return signed_in_user


def require_administrator(signed_in_user: Annotated[SignedInUser, Depends(require_signed_in_user)]) -> SignedInUser:
    """Laisse passer un administrateur ; lève AdministratorRoleRequiredError pour un analyste."""
    if not signed_in_user.is_administrator:
        raise AdministratorRoleRequiredError()
    return signed_in_user


def reject_cross_site_form_submission(request: Request) -> None:
    """Refuse un POST/PUT/PATCH/DELETE dont l'origine (en-tête Origin, sinon Referer) n'est pas l'application.

    Le navigateur ajoute ces en-têtes lui-même et une page d'un autre site ne peut pas les falsifier. Une requête
    sans aucun des deux (outil en ligne de commande) passe : elle ne peut de toute façon pas emprunter le cookie
    d'un navigateur. Lève CrossSiteRequestRejectedError.
    """
    if request.method not in UNSAFE_HTTP_METHODS:
        return
    claimed_origin = request.headers.get("origin") or request.headers.get("referer")
    if not claimed_origin:
        return
    if urlsplit(claimed_origin).netloc.lower() != request.headers.get("host", "").lower():
        raise CrossSiteRequestRejectedError()


def read_client_ip_address(request: Request) -> str | None:
    """Adresse du client pour le journal d'audit (derrière un proxy : celle du proxy)."""
    return request.client.host if request.client else None


def is_safe_redirect_target(target: str | None) -> bool:
    """Vrai pour un chemin de l'application (« /incidents?x=1 ») ; faux pour une adresse vers un autre site
    (« //exemple.com », « https://... », « /\\exemple.com ») : empêche la redirection ouverte après connexion."""
    return bool(target) and target.startswith("/") and not target.startswith(("//", "/\\"))
