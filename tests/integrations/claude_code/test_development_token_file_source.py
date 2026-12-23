"""Tests de la recopie du jeton en développement : lecture, signal d'expiration, attente du nouveau jeton."""

import threading
import time

from backend.integrations.claude_code.development_token_file_source import (
    EXPIRATION_FILE_NAME,
    REFRESH_REQUEST_FILE_NAME,
    TOKEN_FILE_NAME,
    DevelopmentTokenFileSource,
)


def write_token(sync_directory, token: str, expires_in_seconds: float) -> None:
    (sync_directory / EXPIRATION_FILE_NAME).write_text(str(int((time.time() + expires_in_seconds) * 1000)))
    (sync_directory / TOKEN_FILE_NAME).write_text(token)


def test_valid_token_is_used_without_any_refresh_signal(tmp_path) -> None:
    write_token(tmp_path, "jeton-synthetique-valide", expires_in_seconds=3600)

    assert DevelopmentTokenFileSource(tmp_path).read_token() == "jeton-synthetique-valide"
    assert not (tmp_path / REFRESH_REQUEST_FILE_NAME).exists()


def test_expired_token_sends_the_signal_and_waits_for_the_new_one(tmp_path) -> None:
    write_token(tmp_path, "jeton-synthetique-expire", expires_in_seconds=-10)

    def windows_script_answers_the_signal() -> None:
        deadline = time.monotonic() + 5
        while not (tmp_path / REFRESH_REQUEST_FILE_NAME).exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        write_token(tmp_path, "jeton-synthetique-neuf", expires_in_seconds=3600)

    fake_windows_script = threading.Thread(target=windows_script_answers_the_signal)
    fake_windows_script.start()
    token = DevelopmentTokenFileSource(tmp_path, refresh_wait_seconds=5, poll_interval_seconds=0.01).read_token()
    fake_windows_script.join()

    assert token == "jeton-synthetique-neuf"
    assert "jeton expiré" in (tmp_path / REFRESH_REQUEST_FILE_NAME).read_text()


def test_without_an_answer_the_last_token_is_returned_after_the_wait(tmp_path) -> None:
    token_source = DevelopmentTokenFileSource(tmp_path, refresh_wait_seconds=0.05, poll_interval_seconds=0.01)

    assert token_source.read_token() == ""
    assert (tmp_path / REFRESH_REQUEST_FILE_NAME).exists()


def test_refused_token_asks_for_a_new_copy(tmp_path) -> None:
    DevelopmentTokenFileSource(tmp_path).report_authentication_failure()

    assert "refusé" in (tmp_path / REFRESH_REQUEST_FILE_NAME).read_text()


def test_manual_synchronization_explains_a_silent_script(tmp_path) -> None:
    write_token(tmp_path, "jeton-synthetique-valide", expires_in_seconds=3600)
    token_source = DevelopmentTokenFileSource(tmp_path, refresh_wait_seconds=0.05, poll_interval_seconds=0.01)

    assert "ne répond pas" in token_source.synchronize_now()


def test_manual_synchronization_without_shared_directory_is_explained(tmp_path) -> None:
    assert "pas accessible" in DevelopmentTokenFileSource(tmp_path / "absent").synchronize_now()


def test_expiration_date_is_read_in_utc_or_unknown(tmp_path) -> None:
    assert DevelopmentTokenFileSource(tmp_path).read_expiration() is None
    write_token(tmp_path, "jeton-synthetique", expires_in_seconds=3600)
    assert DevelopmentTokenFileSource(tmp_path).read_expiration().utcoffset().total_seconds() == 0
