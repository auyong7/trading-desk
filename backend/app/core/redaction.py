"""Safe rendering of values that may be written to logs or alerts."""
import re

_QUERY_SECRET = re.compile(
    r"([?&](?:api[_-]?key|apikey|access[_-]?token|token|secret|password)=)[^&#\s]*",
    re.IGNORECASE,
)
_BEARER_SECRET = re.compile(
    r"(\bbearer\s+)[^\s,;]+",
    re.IGNORECASE,
)
_AUTHORIZATION_SECRET = re.compile(
    r"(\bauthorization\s*[:=]\s*)(?:bearer\s+)?[^\s,;]+",
    re.IGNORECASE,
)
_JSON_SECRET = re.compile(
    r'("(?:api[_-]?key|apikey|access[_-]?token|token|secret|password)"\s*:\s*")[^"]*',
    re.IGNORECASE,
)


def redact_sensitive_data(value: object) -> str:
    """Return a log-safe representation without credentials in URLs or text.

    HTTP client exceptions commonly embed their request URL.  Several market
    data providers authenticate with query parameters, so rendering those
    exceptions directly would otherwise disclose credentials to logs, alerts,
    or task dead-letter records.
    """
    text = str(value)
    text = _QUERY_SECRET.sub(r"\1<redacted>", text)
    text = _BEARER_SECRET.sub(r"\1<redacted>", text)
    text = _AUTHORIZATION_SECRET.sub(r"\1<redacted>", text)
    return _JSON_SECRET.sub(r'\1<redacted>', text)
