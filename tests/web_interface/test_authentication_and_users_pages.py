"""Connexion, rôles et gestion des comptes, testés de bout en bout par HTTP (aucun court-circuit d'authentification).

Vérifie surtout que le contrôle d'accès est fait par le SERVEUR : un analyste qui appelle directement les adresses de
la gestion des comptes est refusé, même s'il n'a jamais vu le lien.
"""

import pytest
from sqlalchemy import select

from backend.features.user_accounts import service as user_accounts_service
from backend.features.user_accounts.authentication_dependencies import (
    INTERNAL_SERVICE_HEADER_NAME,
    SESSION_COOKIE_NAME,
    read_internal_service_token,
)
from backend.features.user_accounts.models import UserAccount, UserRole
from backend.features.user_accounts.schemas import UserAccountCreate

PASSWORD = "phrase de passe de test"
HTML_ACCEPT = {"accept": "text/html"}


@pytest.fixture
def accounts(database_session) -> None:
    for user_name, role in (("chef", UserRole.ADMINISTRATOR), ("alice", UserRole.ANALYST)):
        user_accounts_service.create_user_account(
            database_session,
            UserAccountCreate(nom_utilisateur=user_name, nom_affiche=user_name.title(), role=role, mot_de_passe=PASSWORD),
            acting_user=None,
        )


def sign_in(client, user_name: str, password: str = PASSWORD, redirect_target: str = ""):
    return client.post(
        "/connexion", data={"nom_utilisateur": user_name, "mot_de_passe": password, "suivant": redirect_target}
    )


def test_pages_redirect_to_sign_in_and_scripts_get_401(unauthenticated_web_client) -> None:
    page = unauthenticated_web_client.get("/incidents?statut=nouveau", headers=HTML_ACCEPT)
    script_call = unauthenticated_web_client.get("/ia/historique/liste")

    assert page.status_code == 303
    assert page.headers["location"] == "/connexion?suivant=%2Fincidents%3Fstatut%3Dnouveau"
    assert script_call.status_code == 401


def test_sign_in_page_is_public(unauthenticated_web_client) -> None:
    page = unauthenticated_web_client.get("/connexion")

    assert page.status_code == 200 and 'name="mot_de_passe"' in page.text
    assert page.headers["x-frame-options"] == "DENY"


def test_successful_sign_in_sets_a_protected_cookie_and_returns_to_the_requested_page(
    unauthenticated_web_client, accounts
) -> None:
    response = sign_in(unauthenticated_web_client, "alice", redirect_target="/alertes")

    assert response.status_code == 303 and response.headers["location"] == "/alertes"
    cookie_header = response.headers["set-cookie"].lower()
    assert "httponly" in cookie_header and "samesite=lax" in cookie_header
    assert unauthenticated_web_client.get("/alertes", headers=HTML_ACCEPT).status_code == 200


def test_wrong_password_shows_the_form_again_without_the_password(unauthenticated_web_client, accounts) -> None:
    response = sign_in(unauthenticated_web_client, "alice", "mauvais mot de passe")

    assert response.status_code == 401
    assert "Identifiant ou mot de passe incorrect" in response.text and "mauvais mot de passe" not in response.text
    assert SESSION_COOKIE_NAME not in response.cookies


def test_sign_in_never_redirects_to_another_site(unauthenticated_web_client, accounts) -> None:
    for malicious_target in ("//exemple.com", "https://exemple.com/", "/\\exemple.com"):
        unauthenticated_web_client.cookies.clear()
        assert sign_in(unauthenticated_web_client, "alice", redirect_target=malicious_target).headers["location"] == "/"


def test_analyst_is_refused_on_every_users_management_address(unauthenticated_web_client, accounts, database_session) -> None:
    sign_in(unauthenticated_web_client, "alice")
    administrator_id = database_session.scalar(select(UserAccount.id).where(UserAccount.nom_utilisateur == "chef"))
    database_session.rollback()

    dashboard = unauthenticated_web_client.get("/", headers=HTML_ACCEPT)
    page = unauthenticated_web_client.get("/parametres/utilisateurs", headers=HTML_ACCEPT)
    create = unauthenticated_web_client.post(
        "/parametres/utilisateurs",
        data={"nom_utilisateur": "intrus", "nom_affiche": "Intrus", "role": "administrateur",
              "mot_de_passe": PASSWORD, "confirmation_mot_de_passe": PASSWORD},
        headers=HTML_ACCEPT,
    )
    delete = unauthenticated_web_client.post(f"/parametres/utilisateurs/{administrator_id}/suppression", headers=HTML_ACCEPT)
    password = unauthenticated_web_client.post(
        f"/parametres/utilisateurs/{administrator_id}/mot-de-passe",
        data={"mot_de_passe": PASSWORD + "x", "confirmation_mot_de_passe": PASSWORD + "x"},
        headers=HTML_ACCEPT,
    )

    assert dashboard.status_code == 200 and 'href="/parametres/utilisateurs"' not in dashboard.text
    assert {page.status_code, create.status_code, delete.status_code, password.status_code} == {403}
    assert database_session.scalar(select(UserAccount).where(UserAccount.nom_utilisateur == "intrus")) is None
    assert user_accounts_service.sign_in(database_session, "chef", PASSWORD).user.nom_utilisateur == "chef"


def test_analyst_is_refused_on_the_whole_settings_section(unauthenticated_web_client, accounts) -> None:
    """Paramètres entier réservé aux administrateurs : pages, formulaires et entrées du menu."""
    sign_in(unauthenticated_web_client, "alice")

    refused_pages = [
        unauthenticated_web_client.get(address, headers=HTML_ACCEPT)
        for address in (
            "/parametres", "/parametres/reponse-incidents", "/parametres/playbooks", "/parametres/playbooks/nouveau",
            "/parametres/journal-audit", "/parametres/acces-claude",
        )
    ]
    refused_forms = [
        unauthenticated_web_client.post(address, data=form, headers=HTML_ACCEPT)
        for address, form in (
            ("/parametres/reponse-incidents/delais/critique", {"delai_heures": "1"}),
            ("/parametres/reponse-incidents/escalade", {}),
            ("/parametres/playbooks/synchroniser", {}),
            ("/parametres/acces-claude/test", {}),
            ("/parametres/acces-claude/synchronisation", {}),
            ("/parametres/playbooks/nouveau", {"nom": "Intrus"}),
        )
    ]
    dashboard = unauthenticated_web_client.get("/", headers=HTML_ACCEPT)

    assert {response.status_code for response in refused_pages + refused_forms} == {403}
    assert dashboard.status_code == 200
    assert 'href="/parametres' not in dashboard.text
    assert unauthenticated_web_client.get("/ia", headers=HTML_ACCEPT).status_code == 200
    assert unauthenticated_web_client.get("/alertes", headers=HTML_ACCEPT).status_code == 200


def test_administrator_creates_changes_password_and_deletes_an_account(
    unauthenticated_web_client, accounts, database_session
) -> None:
    sign_in(unauthenticated_web_client, "chef")

    created = unauthenticated_web_client.post(
        "/parametres/utilisateurs",
        data={"nom_utilisateur": "Bob.Martin", "nom_affiche": "Bob Martin", "role": "analyste",
              "mot_de_passe": PASSWORD, "confirmation_mot_de_passe": PASSWORD},
    )
    bob_id = database_session.scalar(select(UserAccount.id).where(UserAccount.nom_utilisateur == "bob.martin"))
    # Termine la lecture : SQLite n'accepte pas l'écriture de l'application pendant une transaction ouverte ici.
    database_session.rollback()
    changed = unauthenticated_web_client.post(
        f"/parametres/utilisateurs/{bob_id}/mot-de-passe",
        data={"mot_de_passe": "autre phrase de passe", "confirmation_mot_de_passe": "autre phrase de passe"},
    )
    page = unauthenticated_web_client.get("/parametres/utilisateurs?notice=mot_de_passe_modifie")
    deleted = unauthenticated_web_client.post(f"/parametres/utilisateurs/{bob_id}/suppression")

    assert created.headers["location"] == "/parametres/utilisateurs?notice=utilisateur_cree"
    assert changed.headers["location"] == "/parametres/utilisateurs?notice=mot_de_passe_modifie"
    assert page.status_code == 200 and "Bob Martin" in page.text
    assert deleted.headers["location"] == "/parametres/utilisateurs?notice=utilisateur_supprime"
    database_session.expire_all()
    assert database_session.get(UserAccount, bob_id) is None


def test_mismatched_password_confirmation_is_refused_without_echoing_it(unauthenticated_web_client, accounts) -> None:
    sign_in(unauthenticated_web_client, "chef")

    response = unauthenticated_web_client.post(
        "/parametres/utilisateurs",
        data={"nom_utilisateur": "bob", "nom_affiche": "Bob", "role": "analyste",
              "mot_de_passe": PASSWORD, "confirmation_mot_de_passe": "secret-different-123"},
    )

    assert response.status_code == 422 and "ne sont pas identiques" in response.text
    assert "secret-different-123" not in response.text and PASSWORD not in response.text


def test_sign_out_ends_the_session_server_side(unauthenticated_web_client, accounts) -> None:
    sign_in(unauthenticated_web_client, "alice")
    session_token = unauthenticated_web_client.cookies.get(SESSION_COOKIE_NAME)

    signed_out = unauthenticated_web_client.post("/deconnexion")
    # Même en renvoyant l'ancien cookie (copié avant la déconnexion), la session n'existe plus.
    unauthenticated_web_client.cookies.set(SESSION_COOKIE_NAME, session_token)
    replay = unauthenticated_web_client.get("/", headers=HTML_ACCEPT)

    assert signed_out.headers["location"] == "/connexion"
    assert replay.status_code == 303 and replay.headers["location"].startswith("/connexion")


def test_form_sent_from_another_site_is_rejected(unauthenticated_web_client, accounts) -> None:
    sign_in(unauthenticated_web_client, "chef")

    response = unauthenticated_web_client.post(
        "/parametres/utilisateurs",
        data={"nom_utilisateur": "piege", "nom_affiche": "Piège", "role": "administrateur",
              "mot_de_passe": PASSWORD, "confirmation_mot_de_passe": PASSWORD},
        headers={"origin": "https://site-malveillant.example", **HTML_ACCEPT},
    )

    assert response.status_code == 403


def test_backend_api_requires_a_session_or_the_internal_token(database_session_factory, monkeypatch) -> None:
    """L'API JSON (conteneur backend) est protégée elle aussi : sans session ni jeton interne, 401."""
    from fastapi.testclient import TestClient

    from backend.core.database import get_database_session
    from backend.main import application

    def open_test_database_session():
        with database_session_factory() as session:
            yield session

    application.dependency_overrides[get_database_session] = open_test_database_session
    try:
        with TestClient(application, base_url="http://testserver/api") as api_client:
            anonymous = api_client.get("/incidents")
            internal = api_client.get("/incidents", headers={INTERNAL_SERVICE_HEADER_NAME: read_internal_service_token()})
            forged = api_client.get("/incidents", headers={INTERNAL_SERVICE_HEADER_NAME: "jeton-devine-au-hasard"})
            health = api_client.get("/health")
    finally:
        application.dependency_overrides.clear()

    assert anonymous.status_code == 401 and forged.status_code == 401
    assert internal.status_code == 200 and health.status_code == 200


def test_backend_settings_api_refuses_an_analyst_session(database_session_factory, accounts, database_session) -> None:
    """/api/parametres/... : session d'analyste refusée (403), administrateur et service frontend admis."""
    from fastapi.testclient import TestClient

    from backend.core.database import get_database_session
    from backend.features.user_accounts.authentication_dependencies import SESSION_COOKIE_NAME
    from backend.main import application

    analyst_token = user_accounts_service.sign_in(database_session, "alice", PASSWORD).session_token
    administrator_token = user_accounts_service.sign_in(database_session, "chef", PASSWORD).session_token
    database_session.rollback()

    def open_test_database_session():
        with database_session_factory() as session:
            yield session

    application.dependency_overrides[get_database_session] = open_test_database_session
    try:
        with TestClient(application, base_url="http://testserver/api") as api_client:
            api_client.cookies.set(SESSION_COOKIE_NAME, analyst_token)
            analyst_incidents = api_client.get("/incidents")
            analyst_playbooks = api_client.get("/parametres/playbooks")
            analyst_audit = api_client.get("/parametres/journal-audit")
            api_client.cookies.set(SESSION_COOKIE_NAME, administrator_token)
            administrator_playbooks = api_client.get("/parametres/playbooks")
            api_client.cookies.clear()
            internal_playbooks = api_client.get(
                "/parametres/playbooks", headers={INTERNAL_SERVICE_HEADER_NAME: read_internal_service_token()}
            )
    finally:
        application.dependency_overrides.clear()

    assert analyst_incidents.status_code == 200
    assert analyst_playbooks.status_code == 403 and analyst_audit.status_code == 403
    assert administrator_playbooks.status_code == 200 and internal_playbooks.status_code == 200


def test_password_fields_get_the_show_password_script_and_menu_has_no_investigation_group(
    unauthenticated_web_client, web_client,
) -> None:
    """Œil des mots de passe sur la connexion et les comptes ; menu en deux groupes (Investigation fusionné)."""
    sign_in_page = unauthenticated_web_client.get("/connexion")
    users_page = web_client.get("/parametres/utilisateurs")
    script = web_client.get("/static/js/password_visibility.js")

    assert '<script src="/static/js/password_visibility.js"></script>' in sign_in_page.text
    assert '<script src="/static/js/password_visibility.js"></script>' in users_page.text
    assert script.status_code == 200 and 'type = "button"' in script.text
    assert "INVESTIGATION" not in users_page.text
    assert 'href="/ia"' in users_page.text and 'href="/parametres/playbooks"' in users_page.text
