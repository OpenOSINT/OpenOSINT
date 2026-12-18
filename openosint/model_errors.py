"""Why a model gave no answer, in a few words.

Only texts written here are shown. A provider's own message can repeat the request, its headers or the key.
"""

from __future__ import annotations

from urllib.parse import urlsplit

_BY_STATUS = {
    400: "the provider refused the request",
    401: "the provider refused the API key",
    403: "the provider refused access",
    404: "the model or the address was not found",
    408: "the request timed out",
    413: "the request is too large for the model",
    429: "the provider's rate limit or quota was reached",
}
# What a provider says, and what we say instead.
_KNOWN = (
    ("does not support tools", "this model cannot use tools; choose another one"),
    ("credit balance", "the provider says that the credit balance is too low"),
    ("context length", "the conversation is too long for this model"),
    ("prompt is too long", "the conversation is too long for this model"),
)


# Last line of an answer that the provider ended before the model did. Keep in step with web/static/adapters.js.
CUT_OFF = "⚠ This answer was cut off by the AI provider."
_CUT_OFF_REASONS = ("max_tokens", "length", "model_context_window_exceeded")


def is_cut_off(stop_reason: str | None) -> bool:
    """*stop_reason*: as the provider names it."""
    return stop_reason in _CUT_OFF_REASONS


def status_reason(status: int, body: str = "") -> str:
    """*body* is only searched for known phrases, never shown."""
    known = next((ours for theirs, ours in _KNOWN if theirs in body.lower()), "")
    default = "the provider had an internal error" if status >= 500 else "the provider gave an unexpected reply"
    return f"{known or _BY_STATUS.get(status, default)} (HTTP {status})"


def reason(exc: BaseException) -> str:
    status = getattr(exc, "status_code", None)
    if isinstance(status, int) and status > 0:
        return status_reason(status, str(exc))
    name = type(exc).__name__
    if "timeout" in name.lower():
        return "the request timed out"
    if "connect" in name.lower():
        return "the provider could not be reached"
    return f"unexpected error ({name})"


def safe_url(url: str) -> str:
    """The address without a user name, password, parameters or query, which can hold a key."""
    parts = urlsplit(url if "://" in url else f"//{url}")
    host = parts.netloc.rpartition("@")[2]
    path = parts.path.split(";")[0]
    return f"{parts.scheme}://{host}{path}" if parts.scheme else f"{host}{path}"
