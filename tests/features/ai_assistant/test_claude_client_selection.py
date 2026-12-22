"""Choix du jeton du worker : fixe (production) ou recopié depuis le poste de développement."""

from pydantic import SecretStr

from backend.features.ai_assistant.ai_assistant_settings import AiAssistantSettings
from backend.features.ai_assistant.assistant_worker import create_claude_client_from_settings
from backend.integrations.claude_code.claude_code_session_client import FixedClaudeCodeToken
from backend.integrations.claude_code.development_token_file_source import DevelopmentTokenFileSource


def build_settings(**values) -> AiAssistantSettings:
    return AiAssistantSettings(_env_file=None, **values)


def test_without_any_token_the_assistant_is_disabled() -> None:
    assert create_claude_client_from_settings(build_settings(claude_code_oauth_token=None)) is None


def test_production_uses_the_fixed_long_lived_token() -> None:
    client = create_claude_client_from_settings(build_settings(claude_code_oauth_token=SecretStr("jeton-synthetique")))

    assert isinstance(client._token_source, FixedClaudeCodeToken)
    assert client._token_source.read_token() == "jeton-synthetique"


def test_development_sync_directory_takes_precedence(tmp_path) -> None:
    client = create_claude_client_from_settings(
        build_settings(claude_code_oauth_token=None, claude_code_dev_token_sync_directory=str(tmp_path))
    )

    assert isinstance(client._token_source, DevelopmentTokenFileSource)
