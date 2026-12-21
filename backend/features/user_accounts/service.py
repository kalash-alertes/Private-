"""Règles des comptes utilisateurs : connexion, sessions, création, suppression, changement de mot de passe.

Règles métier :
- deux rôles : `administrateur` (gère les comptes) et `analyste` (tout le reste) ; le contrôle d'accès est fait côté
  serveur par les dépendances HTTP (web_interface/authentication.py et authentication_dependencies.py), jamais par le
  seul affichage ;
- après MAXIMUM_FAILED_SIGN_IN_ATTEMPTS échecs, le compte est verrouillé SIGN_IN_LOCK_DURATION (essais de mots de passe) ;
- un administrateur ne peut ni supprimer son propre compte ni le dernier administrateur : l'application garde
  toujours quelqu'un capable de gérer les comptes ;
- changer un mot de passe ferme les sessions ouvertes du compte (sauf la session de l'auteur s'il change le sien) ;
- chaque connexion, déconnexion et action sur un compte est inscrite au journal d'audit, sans mot de passe.
Erreurs levées : ResourceNotFoundError, ResourceConflictError, BusinessRuleViolationError, SignInRefusedError.
"""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy.orm import Session

from backend.core.domain_errors import (
    BusinessRuleViolationError,
    DomainError,
    ResourceConflictError,
    ResourceNotFoundError,
)
from backend.core.settings import get_application_settings
from backend.core.utc_datetime_types import interpret_stored_datetime_as_utc
from backend.features.audit_journal import service as audit_journal_service
from backend.features.audit_journal.models import AuditEventType
from backend.features.audit_journal.schemas import NewAuditEventData
from backend.features.user_accounts import repository
from backend.features.user_accounts.models import UserAccount, UserRole
from backend.features.user_accounts.password_hashing import (
    hash_password,
    is_password_matching_hash,
    spend_password_verification_time,
)
from backend.features.user_accounts.schemas import (
    MAXIMUM_PASSWORD_LENGTH,
    SignedInUser,
    SignInResult,
    UserAccountCreate,
    UserAccountRead,
    UserPasswordChange,
)

MAXIMUM_FAILED_SIGN_IN_ATTEMPTS = 5
SIGN_IN_LOCK_DURATION = timedelta(minutes=15)
SESSION_TOKEN_BYTES = 32
SIGN_IN_REFUSED_MESSAGE = "Identifiant ou mot de passe incorrect."
AUDITED_USER_NAME_MAXIMUM_LENGTH = 64


class SignInRefusedError(DomainError):
    """Connexion refusée (mauvais identifiant ou mot de passe, compte verrouillé). Message volontairement vague."""

    error_code = "sign_in_refused"


def sign_in(database_session: Session, user_name: str, password: str, ip_address: str | None = None) -> SignInResult:
    """Vérifie l'identifiant et le mot de passe, ouvre une session et retourne son jeton. Lève SignInRefusedError."""
    now = datetime.now(UTC)
    normalized_user_name = user_name.strip().lower()[:AUDITED_USER_NAME_MAXIMUM_LENGTH]
    user = repository.find_user_by_name(database_session, normalized_user_name)
    if user is None or len(password) > MAXIMUM_PASSWORD_LENGTH:
        spend_password_verification_time(password[:MAXIMUM_PASSWORD_LENGTH])
        _record_sign_in_failure(database_session, normalized_user_name, ip_address, "identifiant inconnu")
        raise SignInRefusedError(SIGN_IN_REFUSED_MESSAGE)
    if user.verrouille_jusqu_a is not None and interpret_stored_datetime_as_utc(user.verrouille_jusqu_a) > now:
        _record_sign_in_failure(database_session, normalized_user_name, ip_address, "compte verrouillé")
        raise SignInRefusedError(
            "Trop d'essais : ce compte est verrouillé pendant quelques minutes. Réessayez plus tard."
        )
    if not is_password_matching_hash(password, user.empreinte_mot_de_passe):
        user.tentatives_connexion_echouees += 1
        if user.tentatives_connexion_echouees >= MAXIMUM_FAILED_SIGN_IN_ATTEMPTS:
            user.tentatives_connexion_echouees = 0
            user.verrouille_jusqu_a = now + SIGN_IN_LOCK_DURATION
        _record_sign_in_failure(database_session, normalized_user_name, ip_address, "mot de passe incorrect")
        raise SignInRefusedError(SIGN_IN_REFUSED_MESSAGE)

    user.tentatives_connexion_echouees = 0
    user.verrouille_jusqu_a = None
    user.date_derniere_connexion = now
    session_token = secrets.token_urlsafe(SESSION_TOKEN_BYTES)
    expires_at = now + timedelta(hours=get_application_settings().user_session_duration_hours)
    repository.delete_expired_sessions(database_session, now)
    repository.add_session(database_session, user.id, _hash_session_token(session_token), expires_at)
    audit_journal_service.record_audit_event(
        database_session,
        NewAuditEventData(
            type_evenement=AuditEventType.LOGIN_SUCCEEDED,
            description=f"Connexion de {user.nom_utilisateur}.",
            acteur=user.nom_utilisateur,
            type_ressource="utilisateur",
            identifiant_ressource=str(user.id),
            adresse_ip=ip_address,
        ),
    )
    database_session.commit()
    return SignInResult(session_token=session_token, user=_build_signed_in_user(user), expires_at=expires_at)


def read_signed_in_user(database_session: Session, session_token: str | None) -> SignedInUser | None:
    """Utilisateur de cette session, ou None si le jeton est absent, inconnu ou expiré. Ne modifie rien."""
    if not session_token or len(session_token) > 256:
        return None
    session_and_user = repository.find_session_with_user(database_session, _hash_session_token(session_token))
    if session_and_user is None:
        return None
    user_session, user = session_and_user
    if interpret_stored_datetime_as_utc(user_session.date_expiration) <= datetime.now(UTC):
        return None
    return _build_signed_in_user(user)


def sign_out(database_session: Session, session_token: str | None, ip_address: str | None = None) -> None:
    """Ferme la session (sans erreur si elle n'existe plus) et l'inscrit au journal."""
    signed_in_user = read_signed_in_user(database_session, session_token)
    if session_token:
        repository.delete_session(database_session, _hash_session_token(session_token))
    if signed_in_user is not None:
        audit_journal_service.record_audit_event(
            database_session,
            NewAuditEventData(
                type_evenement=AuditEventType.LOGOUT,
                description=f"Déconnexion de {signed_in_user.nom_utilisateur}.",
                acteur=signed_in_user.nom_utilisateur,
                type_ressource="utilisateur",
                identifiant_ressource=str(signed_in_user.id),
                adresse_ip=ip_address,
            ),
        )
    database_session.commit()


def list_user_accounts(database_session: Session) -> list[UserAccountRead]:
    return [UserAccountRead.model_validate(user) for user in repository.list_users(database_session)]


def create_user_account(
    database_session: Session,
    account_to_create: UserAccountCreate,
    acting_user: SignedInUser | None,
    ip_address: str | None = None,
) -> UserAccountRead:
    """Crée un compte. Lève ResourceConflictError si l'identifiant est déjà pris."""
    if repository.find_user_by_name(database_session, account_to_create.nom_utilisateur) is not None:
        raise ResourceConflictError(f"L'identifiant « {account_to_create.nom_utilisateur} » est déjà utilisé.")
    user = repository.add_user(
        database_session,
        {
            "nom_utilisateur": account_to_create.nom_utilisateur,
            "nom_affiche": account_to_create.nom_affiche,
            "role": account_to_create.role.value,
            "empreinte_mot_de_passe": hash_password(account_to_create.mot_de_passe),
        },
    )
    _record_account_event(
        database_session,
        AuditEventType.USER_CREATED,
        f"Compte {user.nom_utilisateur} créé (rôle : {user.role}).",
        user,
        acting_user,
        ip_address,
    )
    database_session.commit()
    return UserAccountRead.model_validate(user)


def delete_user_account(
    database_session: Session, user_id: UUID, acting_user: SignedInUser, ip_address: str | None = None
) -> None:
    """Supprime un compte et ferme ses sessions. Refuse son propre compte et le dernier administrateur."""
    user = _find_user_or_raise(database_session, user_id)
    if user.id == acting_user.id:
        raise BusinessRuleViolationError("Vous ne pouvez pas supprimer votre propre compte.")
    if user.role == UserRole.ADMINISTRATOR.value and repository.count_administrators(database_session) <= 1:
        raise BusinessRuleViolationError("Impossible de supprimer le dernier administrateur.")
    _record_account_event(
        database_session,
        AuditEventType.USER_DELETED,
        f"Compte {user.nom_utilisateur} supprimé.",
        user,
        acting_user,
        ip_address,
    )
    repository.delete_user(database_session, user)
    database_session.commit()


def change_user_password(
    database_session: Session,
    user_id: UUID,
    password_change: UserPasswordChange,
    acting_user: SignedInUser,
    acting_session_token: str | None = None,
    ip_address: str | None = None,
) -> None:
    """Remplace le mot de passe d'un compte, lève son verrouillage et ferme ses autres sessions."""
    user = _find_user_or_raise(database_session, user_id)
    user.empreinte_mot_de_passe = hash_password(password_change.mot_de_passe)
    user.tentatives_connexion_echouees = 0
    user.verrouille_jusqu_a = None
    kept_token_hash = (
        _hash_session_token(acting_session_token) if acting_session_token and user.id == acting_user.id else None
    )
    repository.delete_sessions_of_user(database_session, user.id, kept_token_hash)
    _record_account_event(
        database_session,
        AuditEventType.PASSWORD_CHANGED,
        f"Mot de passe du compte {user.nom_utilisateur} modifié.",
        user,
        acting_user,
        ip_address,
    )
    database_session.commit()


def create_initial_administrator_if_no_user_exists(
    database_session: Session, user_name: str, display_name: str, password: str
) -> bool:
    """Premier démarrage : crée l'administrateur décrit dans le .env si la table des comptes est vide.

    Retourne True si le compte a été créé. Ne fait rien dès qu'un compte existe (le .env ne peut donc pas
    réinitialiser un mot de passe ni recréer un compte supprimé). Lève ValidationError si les valeurs sont invalides.
    """
    if not user_name or not password or repository.count_users(database_session) > 0:
        return False
    create_user_account(
        database_session,
        UserAccountCreate(
            nom_utilisateur=user_name,
            nom_affiche=display_name or user_name,
            role=UserRole.ADMINISTRATOR,
            mot_de_passe=password,
        ),
        acting_user=None,
    )
    return True


def _find_user_or_raise(database_session: Session, user_id: UUID) -> UserAccount:
    user = repository.find_user_by_id(database_session, user_id)
    if user is None:
        raise ResourceNotFoundError("Ce compte n'existe pas (ou plus).")
    return user


def _build_signed_in_user(user: UserAccount) -> SignedInUser:
    return SignedInUser(id=user.id, nom_utilisateur=user.nom_utilisateur, nom_affiche=user.nom_affiche, role=user.role)


def _hash_session_token(session_token: str) -> str:
    # SHA-256 suffit ici (pas de sel ni de scrypt) : le jeton est aléatoire sur 256 bits, impossible à deviner.
    return hashlib.sha256(session_token.encode("utf-8")).hexdigest()


def _record_sign_in_failure(database_session: Session, user_name: str, ip_address: str | None, reason: str) -> None:
    # Validé tout de suite : l'échec doit rester au journal même si l'appelant lève ensuite une erreur.
    audit_journal_service.record_audit_event(
        database_session,
        NewAuditEventData(
            type_evenement=AuditEventType.LOGIN_FAILED,
            description=f"Connexion refusée ({reason}).",
            acteur=user_name or None,
            type_ressource="utilisateur",
            adresse_ip=ip_address,
        ),
    )
    database_session.commit()


def _record_account_event(
    database_session: Session,
    event_type: AuditEventType,
    description: str,
    user: UserAccount,
    acting_user: SignedInUser | None,
    ip_address: str | None,
) -> None:
    audit_journal_service.record_audit_event(
        database_session,
        NewAuditEventData(
            type_evenement=event_type,
            description=description,
            # Pas d'auteur = création automatique au premier démarrage (variables INITIAL_ADMINISTRATOR_*).
            acteur=acting_user.nom_utilisateur if acting_user else None,
            type_ressource="utilisateur",
            identifiant_ressource=str(user.id),
            adresse_ip=ip_address,
        ),
    )
