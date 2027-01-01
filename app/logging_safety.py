import reprlib


def sanitize_log_value(value: object) -> str:
    """Return a single-line representation safe for log injection."""
    text = reprlib.repr(value)
    return text.replace("\r", "\\r").replace("\n", "\\n")
