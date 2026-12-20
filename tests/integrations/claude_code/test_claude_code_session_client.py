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


def test_errors_are_explained_in_french_without_detail_leak():
    assert "claude setup-token" in client_module._describe_assistant_error("authentication_failed")
    assert "abonnement" in client_module._describe_assistant_error("rate_limit")
    assert "claude setup-token" in client_module._describe_result_error("Invalid API key · Please run /login")
    assert client_module._describe_result_error(None) == "Claude Code n'a pas pu répondre."


def test_every_built_in_tool_family_is_refused():
    refused = set(client_module.BUILT_IN_TOOLS_ALWAYS_REFUSED)
    assert {"Bash", "Read", "Write", "Edit", "WebFetch", "WebSearch", "Task", "Glob", "Grep"} <= refused
