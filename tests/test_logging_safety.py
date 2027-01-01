from app.logging_safety import sanitize_log_value


def test_sanitize_log_value_escapes_crlf():
    assert sanitize_log_value("question\r\nINJECTED") == "'question\\r\\nINJECTED'"


def test_sanitize_log_value_handles_newlines_and_quotes():
    value = 'chat\nname "quoted"\rend'
    sanitized = sanitize_log_value(value)
    assert "\r" not in sanitized
    assert "\n" not in sanitized
    assert "\\r" in sanitized
    assert "\\n" in sanitized
