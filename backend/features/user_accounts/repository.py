"""Accès en base aux comptes et aux sessions. Aucun commit ici : le service valide ou annule la transaction."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from backend.features.user_accounts.models import UserAccount, UserRole, UserSession


def find_user_by_name(database_session: Session, user_name: str) -> UserAccount | None:
    return database_session.scalar(select(UserAccount).where(UserAccount.nom_utilisateur == user_name))


def find_user_by_id(database_session: Session, user_id: UUID) -> UserAccount | None:
    return database_session.get(UserAccount, user_id)


def list_users(database_session: Session) -> list[UserAccount]:
    return list(database_session.scalars(select(UserAccount).order_by(UserAccount.nom_utilisateur)))


def count_users(database_session: Session) -> int:
    return database_session.scalar(select(func.count()).select_from(UserAccount)) or 0


def count_administrators(database_session: Session) -> int:
    return (
        database_session.scalar(
            select(func.count()).select_from(UserAccount).where(UserAccount.role == UserRole.ADMINISTRATOR.value)
        )
        or 0
    )


def add_user(database_session: Session, user_values: dict) -> UserAccount:
    user = UserAccount(**user_values)
    database_session.add(user)
    database_session.flush()
    return user


def delete_user(database_session: Session, user: UserAccount) -> None:
    # Les sessions sont supprimées explicitement : SQLite (tests) n'applique ON DELETE CASCADE que si les clés
    # étrangères sont actives, et on ne veut jamais laisser une session orpheline utilisable.
    delete_sessions_of_user(database_session, user.id)
    database_session.delete(user)
    database_session.flush()


def add_session(database_session: Session, user_id: UUID, token_hash: str, expires_at: datetime) -> None:
    database_session.add(UserSession(utilisateur_id=user_id, empreinte_jeton=token_hash, date_expiration=expires_at))
    database_session.flush()


def find_session_with_user(database_session: Session, token_hash: str) -> tuple[UserSession, UserAccount] | None:
    row = database_session.execute(
        select(UserSession, UserAccount)
        .join(UserAccount, UserAccount.id == UserSession.utilisateur_id)
        .where(UserSession.empreinte_jeton == token_hash)
    ).first()
    return (row[0], row[1]) if row else None


def delete_session(database_session: Session, token_hash: str) -> None:
    database_session.execute(delete(UserSession).where(UserSession.empreinte_jeton == token_hash))


def delete_sessions_of_user(
    database_session: Session, user_id: UUID, kept_token_hash: str | None = None
) -> None:
    statement = delete(UserSession).where(UserSession.utilisateur_id == user_id)
    if kept_token_hash is not None:
        statement = statement.where(UserSession.empreinte_jeton != kept_token_hash)
    database_session.execute(statement)


def delete_expired_sessions(database_session: Session, now: datetime) -> None:
    database_session.execute(delete(UserSession).where(UserSession.date_expiration <= now))
