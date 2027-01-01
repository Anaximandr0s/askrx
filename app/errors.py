from __future__ import annotations

POLICY_BLOCKED = "policy_blocked"
RATE_LIMITED = "rate_limited"
MODEL_REFUSED = "model_refused"
VALIDATION_ERROR = "validation_error"
EXECUTION_ERROR = "execution_error"
NETWORK_ERROR = "network_error"
STALE_PLAN = "stale_plan"


class AgentError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 502):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def error_body(code: str, message: str) -> dict:
    return {
        "detail": message,
        "error_code": code,
        "error": {"code": code, "message": message},
    }


def classify_llm_error(error: Exception) -> AgentError:
    if isinstance(error, AgentError):
        return error
    status = getattr(error, "status_code", None)
    name = type(error).__name__
    if status == 429 or "RateLimit" in name:
        return AgentError(
            RATE_LIMITED,
            "The language model is rate-limited right now. Wait a moment and try again.",
            429,
        )
    if "Auth" in name or "Permission" in name:
        return AgentError(
            NETWORK_ERROR,
            "The language model provider rejected the API credentials. Check GROQ_API_KEY.",
            502,
        )
    if status in (400, 404) or "BadRequest" in name or "NotFound" in name:
        return AgentError(
            VALIDATION_ERROR,
            "The language model rejected the request. Check the selected model and try again.",
            422,
        )
    return AgentError(
        NETWORK_ERROR,
        "The language model service is unavailable or timed out. Check connectivity and try again.",
        502,
    )
