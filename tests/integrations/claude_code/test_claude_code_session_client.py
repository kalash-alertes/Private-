"""Client Claude Code : lecture du flux et messages d'erreur (aucun processus Claude Code lancé)."""

from backend.integrations.claude_code import claude_code_session_client as client_module


def test_only_text_deltas_are_streamed():
    text_event = {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Bonjour"}}
    tool_input_event = {"type": "content_block_delta", "delta": {"type": "input_json_delta", "partial_json": "{"}}
    assert client_module._extract_text_delta(text_event) == "Bonjour"
    assert client_module._extract_text_delta(tool_input_event) == ""
    assert client_module._extract_text_delta({"type": "message_start"}) == ""


def test_token_usage_includes_cached_input():
    usage = {"input_tokens": 10, "cache_read_input_tokens": 1000, "cache_creation_input_tokens": 5, "output_tokens": 42}
    assert client_module._read_token_usage(usage) == (1015, 42)
    assert client_module._read_token_usage(None) == (0, 0)


def test_errors_are_plain_for_users_and_technical_in_the_logs(caplog):
    """L'utilisateur lit une phrase simple ; la consigne technique (jeton, commande) va dans les journaux."""
    with caplog.at_level("WARNING"):
        authentication_message = client_module._describe_assistant_error("authentication_failed")
        api_key_message = client_module._describe_result_error("Invalid API key · Please run /login")

    for user_message in (authentication_message, api_key_message):
        assert "administrateur" in user_message
        assert "setup-token" not in user_message and "CLAUDE_CODE_OAUTH_TOKEN" not in user_message
    assert "claude setup-token" in caplog.text
    assert "réessayez" in client_module._describe_assistant_error("rate_limit")


def test_unknown_error_keeps_the_service_message_in_the_logs_only(caplog):
    service_message = 'API Error: 400 {"error":{"message":"Server overloaded, retry later"}}'
    with caplog.at_level("WARNING"):
        user_message = client_module._describe_assistant_error("unknown", service_message)

    assert user_message == client_module.UNKNOWN_ASSISTANT_ERROR_MESSAGE
    assert "Server overloaded" not in user_message and "Server overloaded" in caplog.text


def test_too_old_claude_code_version_is_logged_for_the_administrator(caplog):
    service_message = (
        'API Error: 400 {"error":{"message":"Claude Code 2.1.121 does not support this model; version 2.1.280 or '
        'newer is required.","details":{"error_code":"claude_code_version_too_old"}}}'
    )
    with caplog.at_level("WARNING"):
        explanation = client_module._describe_assistant_error("unknown", service_message)
    assert "claude-agent-sdk" not in explanation
    assert "claude-agent-sdk" in caplog.text and "reconstruire l'image" in caplog.text


def test_every_built_in_tool_family_is_refused():
    refused = set(client_module.BUILT_IN_TOOLS_ALWAYS_REFUSED)
    assert {"Bash", "Read", "Write", "Edit", "WebFetch", "WebSearch", "Task", "Glob", "Grep"} <= refused
