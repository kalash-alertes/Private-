"""Signaux PostgreSQL de l'assistant IA (migration 0006), vérifiés sur un VRAI PostgreSQL.

question enregistrée -> `ia_nouvelle_question` ; morceau écrit -> `ia_fragment` ; réponse terminée ->
`ia_reponse_terminee`. Chaque signal porte l'identifiant de la réponse et ne part qu'à la validation (commit).
"""

from datetime import UTC, datetime

from sqlalchemy.orm import sessionmaker

from backend.features.ai_assistant import claude_connection_service, repository, service
from backend.features.ai_assistant.database_signals import (
    ANSWER_FINISHED_SIGNAL_CHANNEL,
    CONNECTION_REQUEST_SIGNAL_CHANNEL,
    FRAGMENT_SIGNAL_CHANNEL,
    QUESTION_SIGNAL_CHANNEL,
    PostgresqlSignalListener,
    build_postgresql_connection_string,
)
from backend.features.ai_assistant.models import AiMessageStatus
from backend.features.ai_assistant.schemas import AiQuestionCreate, ConnectionTestCreate


def test_question_fragment_and_end_of_answer_are_signalled_at_commit(migrated_postgresql_database_engine):
    listener = PostgresqlSignalListener(
        build_postgresql_connection_string(migrated_postgresql_database_engine.url.render_as_string(hide_password=False)),
        (QUESTION_SIGNAL_CHANNEL, FRAGMENT_SIGNAL_CHANNEL, ANSWER_FINISHED_SIGNAL_CHANNEL),
    )
    session_factory = sessionmaker(bind=migrated_postgresql_database_engine, expire_on_commit=False)
    try:
        assert listener.wait_for_signals(0.1) == []  # ouvre la connexion et s'abonne

        with session_factory() as database_session:
            created = service.ask_question(
                database_session, AiQuestionCreate(identifiant_utilisateur="navigateur-signal-01", question="Bonjour")
            )
            answer_id = str(created.reponse_message_id)
            # ask_question valide lui-même sa transaction : le signal est déjà parti.
            assert listener.wait_for_signals(2) == [(QUESTION_SIGNAL_CHANNEL, answer_id)]

            repository.add_fragment(database_session, created.reponse_message_id, "texte", "Bon")
            assert listener.wait_for_signals(0.3) == []  # pas encore validé : aucun signal
            database_session.commit()
            assert listener.wait_for_signals(2) == [(FRAGMENT_SIGNAL_CHANNEL, answer_id)]

            answer = repository.find_message(database_session, created.reponse_message_id)
            answer.statut = AiMessageStatus.DONE.value
            answer.contenu = "Bonjour."
            answer.fin_traitement = datetime.now(UTC)
            database_session.commit()
            assert listener.wait_for_signals(2) == [(ANSWER_FINISHED_SIGNAL_CHANNEL, answer_id)]
    finally:
        listener.close()


def test_administrator_connection_request_wakes_the_worker(migrated_postgresql_database_engine):
    listener = PostgresqlSignalListener(
        build_postgresql_connection_string(migrated_postgresql_database_engine.url.render_as_string(hide_password=False)),
        (CONNECTION_REQUEST_SIGNAL_CHANNEL,),
    )
    session_factory = sessionmaker(bind=migrated_postgresql_database_engine, expire_on_commit=False)
    try:
        listener.wait_for_signals(0.1)
        with session_factory() as database_session:
            repository.save_service_state(database_session, datetime.now(UTC), True, "modele-test")
            created = claude_connection_service.request_connection_test(database_session, ConnectionTestCreate(), "chef")
        assert listener.wait_for_signals(2) == [(CONNECTION_REQUEST_SIGNAL_CHANNEL, str(created.id))]
    finally:
        listener.close()
