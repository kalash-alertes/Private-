"""Signaux de l'assistant IA : URL d'écoute et relais vers les flux du navigateur (sans base PostgreSQL)."""

import asyncio

from backend.features.ai_assistant.database_signals import build_postgresql_connection_string
from web_interface.ai_answer_signal_hub import AiAnswerSignalHub


def test_connection_string_is_converted_for_psycopg_and_none_for_sqlite():
    assert (
        build_postgresql_connection_string("postgresql+psycopg://soc_ia_redacteur:secret@database:5432/soc")
        == "postgresql://soc_ia_redacteur:secret@database:5432/soc"
    )
    assert build_postgresql_connection_string("sqlite:///./test.db") is None
    assert build_postgresql_connection_string("") is None


def test_signal_wakes_only_the_streams_following_that_answer():
    hub = AiAnswerSignalHub()

    async def scenario():
        followed = asyncio.create_task(hub.wait_for_answer_signal("reponse-1", timeout_seconds=5))
        other = asyncio.create_task(hub.wait_for_answer_signal("reponse-2", timeout_seconds=0.3))
        await asyncio.sleep(0.05)
        hub.notify_answer_signal("reponse-1")
        return await followed, await other

    assert asyncio.run(scenario()) == (True, False)


def test_without_signal_the_stream_falls_back_to_timed_reading():
    hub = AiAnswerSignalHub()
    assert asyncio.run(hub.wait_for_answer_signal("reponse-1", timeout_seconds=0.05)) is False
    hub.notify_answer_signal("reponse-1")  # plus personne n'attend : sans effet, sans erreur
