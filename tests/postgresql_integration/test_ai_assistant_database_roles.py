"""Comptes PostgreSQL de l'assistant IA (migration 0005) : vérifie sur un VRAI PostgreSQL ce que chacun peut faire.

C'est la barrière principale de l'assistant : même si Claude était trompé par un log malveillant, ses recherches
passent par `soc_ia_lecteur`, qui ne peut lire que les vues `ia_lecture` et n'écrire nulle part.

ATTENTION : un rôle PostgreSQL vaut pour tout le serveur, pas pour une seule base. Ces tests changent le mot de passe
des deux rôles (puis les désactivent). Si la base de test est sur le même serveur que l'application, relancer ensuite
le backend (`docker compose restart backend ia_worker`) pour remettre les mots de passe du .env.
"""

import pytest
from sqlalchemy import create_engine, make_url, text
from sqlalchemy.exc import DBAPIError

from scripts.configure_ai_database_roles import configure_ai_database_roles

READER_PASSWORD = "MotDePasseLecteurDeTest0123456789"
WRITER_PASSWORD = "MotDePasseRedacteurDeTest012345678"


@pytest.fixture
def ai_role_engines(migrated_postgresql_database_engine):
    database_url = migrated_postgresql_database_engine.url
    login_enabled_by_role_name = configure_ai_database_roles(
        database_url.render_as_string(hide_password=False),
        {"AI_DATABASE_READER_PASSWORD": READER_PASSWORD, "AI_DATABASE_WRITER_PASSWORD": WRITER_PASSWORD},
    )
    assert login_enabled_by_role_name == {"soc_ia_lecteur": True, "soc_ia_redacteur": True}
    reader_engine = create_engine(make_url(database_url).set(username="soc_ia_lecteur", password=READER_PASSWORD))
    writer_engine = create_engine(make_url(database_url).set(username="soc_ia_redacteur", password=WRITER_PASSWORD))
    yield reader_engine, writer_engine
    reader_engine.dispose()
    writer_engine.dispose()


def assert_statement_refused(engine, statement: str) -> None:
    with engine.connect() as connection, pytest.raises(DBAPIError):
        connection.execute(text(statement))


def test_reader_role_reads_only_the_curated_views(ai_role_engines):
    reader_engine, _ = ai_role_engines
    with reader_engine.connect() as connection:
        for view_name in ("logs", "incidents", "playbooks", "etapes_playbook"):
            connection.execute(text(f"SELECT count(*) FROM ia_lecture.{view_name}")).scalar_one()
        assert connection.execute(text("SHOW default_transaction_read_only")).scalar_one() == "on"
        assert connection.execute(text("SHOW statement_timeout")).scalar_one() == "5s"

    assert_statement_refused(reader_engine, "SELECT count(*) FROM public.logs")
    assert_statement_refused(reader_engine, "SELECT count(*) FROM ia_conversations")
    assert_statement_refused(reader_engine, "SELECT count(*) FROM journal_audit")
    # Écriture refusée même en levant la lecture seule de la session : le rôle n'a aucun droit d'écriture.
    assert_statement_refused(
        reader_engine,
        "SET default_transaction_read_only = off; "
        "UPDATE ia_lecture.logs SET type = 'modifie' WHERE false",
    )
    assert_statement_refused(reader_engine, "CREATE TABLE public.piege (id int)")
    assert_statement_refused(reader_engine, "CREATE TEMPORARY TABLE piege (id int)")


def test_writer_role_writes_only_assistant_tables(ai_role_engines):
    _, writer_engine = ai_role_engines
    with writer_engine.connect() as connection:
        connection.execute(text("SELECT count(*) FROM ia_messages")).scalar_one()
        connection.execute(
            text(
                "INSERT INTO ia_etat_service (id, derniere_activite, claude_code_configure, modele) "
                "VALUES (1, now(), false, 'test') ON CONFLICT (id) DO UPDATE SET derniere_activite = now()"
            )
        )
        connection.commit()

    assert_statement_refused(writer_engine, "SELECT count(*) FROM public.logs")
    assert_statement_refused(writer_engine, "SELECT count(*) FROM incidents")
    # Demandes de la page Accès à Claude : le worker les lit et les termine, sans pouvoir en créer ni en supprimer.
    with writer_engine.begin() as connection:
        connection.execute(text("UPDATE ia_demandes_connexion SET modele = 'x' WHERE false"))
    assert_statement_refused(writer_engine, "DELETE FROM ia_demandes_connexion")
    assert_statement_refused(
        writer_engine,
        "INSERT INTO ia_demandes_connexion (id, type, statut, demande_par) "
        "VALUES (gen_random_uuid(), 'synchronisation_cle', 'en_attente', 'x')",
    )
    assert_statement_refused(writer_engine, "DELETE FROM ia_messages")
    assert_statement_refused(writer_engine, "DELETE FROM ia_fragments_message")
    assert_statement_refused(writer_engine, "INSERT INTO ia_conversations (id, identifiant_utilisateur, titre) VALUES (gen_random_uuid(), 'x', 'x')")


def test_roles_without_password_cannot_log_in(migrated_postgresql_database_engine):
    database_url = migrated_postgresql_database_engine.url
    login_enabled_by_role_name = configure_ai_database_roles(database_url.render_as_string(hide_password=False), {})

    assert login_enabled_by_role_name == {"soc_ia_lecteur": False, "soc_ia_redacteur": False}
    reader_engine = create_engine(make_url(database_url).set(username="soc_ia_lecteur", password=READER_PASSWORD))
    with pytest.raises(DBAPIError):
        reader_engine.connect()
    reader_engine.dispose()
