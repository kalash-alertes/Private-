"""Comptes utilisateurs : empreintes de mots de passe, connexion, verrouillage, sessions, règles de gestion des comptes."""

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from backend.core.domain_errors import BusinessRuleViolationError, ResourceConflictError
from backend.features.audit_journal.models import AuditEvent
from backend.features.user_accounts import service
from backend.features.user_accounts.models import UserAccount, UserRole, UserSession
from backend.features.user_accounts.password_hashing import hash_password, is_password_matching_hash
from backend.features.user_accounts.schemas import SignedInUser, UserAccountCreate, UserPasswordChange
from backend.features.user_accounts.service import SignInRefusedError

GOOD_PASSWORD = "une phrase de passe solide"


def create_account(database_session, user_name: str, role: UserRole = UserRole.ANALYST, acting_user=None):
    return service.create_user_account(
        database_session,
        UserAccountCreate(nom_utilisateur=user_name, nom_affiche=user_name.title(), role=role, mot_de_passe=GOOD_PASSWORD),
        acting_user,
    )


def as_signed_in_user(account) -> SignedInUser:
    return SignedInUser(id=account.id, nom_utilisateur=account.nom_utilisateur, nom_affiche=account.nom_affiche, role=account.role)


def test_password_hash_is_salted_and_verifiable() -> None:
    first_hash, second_hash = hash_password(GOOD_PASSWORD), hash_password(GOOD_PASSWORD)

    assert first_hash != second_hash and GOOD_PASSWORD not in first_hash
    assert is_password_matching_hash(GOOD_PASSWORD, first_hash)
    assert not is_password_matching_hash("mauvais mot de passe", first_hash)
    assert not is_password_matching_hash(GOOD_PASSWORD, "empreinte-illisible")


def test_sign_in_opens_a_session_stored_only_as_a_hash(database_session) -> None:
    create_account(database_session, "alice")

    result = service.sign_in(database_session, "  ALICE ", GOOD_PASSWORD, "10.0.0.5")

    stored_session = database_session.scalar(select(UserSession))
    assert stored_session.empreinte_jeton != result.session_token and len(stored_session.empreinte_jeton) == 64
    assert service.read_signed_in_user(database_session, result.session_token).nom_utilisateur == "alice"
    assert service.read_signed_in_user(database_session, "jeton-inventé") is None
    event_types = set(database_session.scalars(select(AuditEvent.type_evenement)))
    assert {"utilisateur_cree", "connexion_reussie"} <= event_types


def test_wrong_password_and_unknown_user_get_the_same_vague_message(database_session) -> None:
    create_account(database_session, "alice")

    with pytest.raises(SignInRefusedError) as wrong_password:
        service.sign_in(database_session, "alice", "pas le bon mot de passe")
    with pytest.raises(SignInRefusedError) as unknown_user:
        service.sign_in(database_session, "inconnu", GOOD_PASSWORD)

    assert wrong_password.value.message == unknown_user.value.message == service.SIGN_IN_REFUSED_MESSAGE
    assert database_session.scalar(select(AuditEvent).where(AuditEvent.type_evenement == "connexion_echouee"))


def test_account_is_locked_after_repeated_failures_even_with_the_right_password(database_session) -> None:
    create_account(database_session, "alice")
    for _ in range(service.MAXIMUM_FAILED_SIGN_IN_ATTEMPTS):
        with pytest.raises(SignInRefusedError):
            service.sign_in(database_session, "alice", "mauvais mot de passe")

    with pytest.raises(SignInRefusedError) as locked:
        service.sign_in(database_session, "alice", GOOD_PASSWORD)

    assert "verrouillé" in locked.value.message


def test_expired_session_is_rejected(database_session) -> None:
    create_account(database_session, "alice")
    result = service.sign_in(database_session, "alice", GOOD_PASSWORD)
    database_session.scalar(select(UserSession)).date_expiration = datetime.now(UTC) - timedelta(minutes=1)
    database_session.commit()

    assert service.read_signed_in_user(database_session, result.session_token) is None


def test_sign_out_invalidates_the_session(database_session) -> None:
    create_account(database_session, "alice")
    result = service.sign_in(database_session, "alice", GOOD_PASSWORD)

    service.sign_out(database_session, result.session_token)

    assert service.read_signed_in_user(database_session, result.session_token) is None


def test_user_name_must_be_unique_case_insensitive(database_session) -> None:
    create_account(database_session, "alice")

    with pytest.raises(ResourceConflictError):
        create_account(database_session, "Alice")


def test_invalid_account_values_are_refused() -> None:
    with pytest.raises(ValidationError):
        UserAccountCreate(nom_utilisateur="a b", nom_affiche="A", role="analyste", mot_de_passe=GOOD_PASSWORD)
    with pytest.raises(ValidationError):
        UserAccountCreate(nom_utilisateur="alice", nom_affiche="A", role="analyste", mot_de_passe="court")
    with pytest.raises(ValidationError):
        UserAccountCreate(nom_utilisateur="alice", nom_affiche="A", role="superutilisateur", mot_de_passe=GOOD_PASSWORD)


def test_administrator_cannot_delete_own_account_nor_the_last_administrator(database_session) -> None:
    administrator = create_account(database_session, "chef", UserRole.ADMINISTRATOR)
    other_administrator = create_account(database_session, "adjoint", UserRole.ADMINISTRATOR)

    with pytest.raises(BusinessRuleViolationError):
        service.delete_user_account(database_session, administrator.id, as_signed_in_user(administrator))

    service.delete_user_account(database_session, other_administrator.id, as_signed_in_user(administrator))
    assert database_session.get(UserAccount, other_administrator.id) is None


def test_deleting_an_account_closes_its_sessions(database_session) -> None:
    administrator = create_account(database_session, "chef", UserRole.ADMINISTRATOR)
    analyst = create_account(database_session, "alice")
    analyst_session = service.sign_in(database_session, "alice", GOOD_PASSWORD)

    service.delete_user_account(database_session, analyst.id, as_signed_in_user(administrator))

    assert service.read_signed_in_user(database_session, analyst_session.session_token) is None


def test_password_change_closes_other_sessions_and_keeps_the_authors_own(database_session) -> None:
    administrator = create_account(database_session, "chef", UserRole.ADMINISTRATOR)
    create_account(database_session, "alice")
    analyst_session = service.sign_in(database_session, "alice", GOOD_PASSWORD)
    administrator_session = service.sign_in(database_session, "chef", GOOD_PASSWORD)
    analyst = database_session.scalar(select(UserAccount).where(UserAccount.nom_utilisateur == "alice"))

    new_password = UserPasswordChange(mot_de_passe="nouvelle phrase de passe")
    service.change_user_password(database_session, analyst.id, new_password, as_signed_in_user(administrator))
    service.change_user_password(
        database_session, administrator.id, new_password, as_signed_in_user(administrator), administrator_session.session_token
    )

    assert service.read_signed_in_user(database_session, analyst_session.session_token) is None
    assert service.read_signed_in_user(database_session, administrator_session.session_token) is not None
    assert service.sign_in(database_session, "alice", "nouvelle phrase de passe").user.nom_utilisateur == "alice"


def test_initial_administrator_is_created_only_when_no_account_exists(database_session) -> None:
    assert service.create_initial_administrator_if_no_user_exists(database_session, "Admin", "", GOOD_PASSWORD)
    assert not service.create_initial_administrator_if_no_user_exists(database_session, "autre", "", GOOD_PASSWORD)

    accounts = service.list_user_accounts(database_session)
    assert [(account.nom_utilisateur, account.role) for account in accounts] == [("admin", UserRole.ADMINISTRATOR)]
