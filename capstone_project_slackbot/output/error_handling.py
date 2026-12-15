"""Error handling and recovery for the output subsystem.

Turns a failure (an exception, or a PandasAI ``ErrorResponse``) into a
structured ``ErrorInfo``: category, known cause, suggested recovery, a safe
user-facing message, and a redacted diagnostic for developers.

Design rules:
- Never retries, never rewrites SQL or the question. ``retry_allowed`` is
  advice for the user only.
- Never puts raw error text, credentials or connection strings in
  ``user_message``.
- When the cause cannot be determined, says so instead of inventing one.
- ``handle_error`` never raises.
"""

import os
import re
import traceback
from dataclasses import dataclass

# --- Categories -------------------------------------------------------------
DB_CONNECTION = "db_connection"
SQL_EXECUTION = "sql_execution"
LLM_API = "llm_api"
TIMEOUT = "timeout"
PROCESSING = "processing"  # PandasAI could not generate/execute code
EMPTY_RESULT = "empty_result"
UNEXPECTED_FORMAT = "unexpected_format"
UNKNOWN = "unknown"

CATEGORIES = (
    DB_CONNECTION,
    SQL_EXECUTION,
    LLM_API,
    TIMEOUT,
    PROCESSING,
    EMPTY_RESULT,
    UNEXPECTED_FORMAT,
    UNKNOWN,
)


@dataclass(frozen=True)
class ErrorInfo:
    """Structured description of a failure."""

    failed: bool
    category: str
    cause: str  # known cause, or an explicit "not determined" statement
    solution: str  # suggested recovery action (advice, never executed)
    user_message: str  # safe to show in Slack
    recoverable: bool  # True if trying again later / rephrasing may help
    retry_allowed: bool  # True if the *user* may simply retry the same question
    diagnostic: str = ""  # redacted technical detail, for logs only


# --- Redaction --------------------------------------------------------------
_REDACTED = "[REDACTED]"
_SECRET_ENV_HINTS = ("PASS", "KEY", "TOKEN", "SECRET")
_EXACT_SECRET_ENV = ("DB_USER", "DB_HOST")

_REDACTION_PATTERNS = (
    # scheme://user:password@host:port/db -> mask the whole authority
    # (greedy up to the LAST "@", since passwords may contain "@")
    (re.compile(r"([a-zA-Z][a-zA-Z0-9+.\-]*://)[^\s/]*@[^\s/]*"), r"\1" + _REDACTED),
    # password=..., pwd: ..., api_key=..., token=..., secret=...
    (
        re.compile(
            r"(?i)\b(password|passwd|pwd|api[_-]?key|apikey|token|secret)"
            r"(['\"]?\s*[:=]\s*['\"]?)[^\s,;'\"&)]+"
        ),
        r"\1\2" + _REDACTED,
    ),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]+"), "Bearer " + _REDACTED),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"), _REDACTED),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{8,}"), _REDACTED),
)


def _secret_values():
    values = []
    for name, value in os.environ.items():
        if not value or len(value) < 4:
            continue
        upper = name.upper()
        if upper in _EXACT_SECRET_ENV or any(h in upper for h in _SECRET_ENV_HINTS):
            values.append(value)
    # longest first so a value containing another is masked entirely
    return sorted(set(values), key=len, reverse=True)


def redact(text) -> str:
    """Mask credentials, connection strings and tokens in ``text``."""
    try:
        text = str(text)
        for secret in _secret_values():
            text = text.replace(secret, _REDACTED)
        for pattern, replacement in _REDACTION_PATTERNS:
            text = pattern.sub(replacement, text)
        return text
    except Exception:  # noqa: BLE001 - redaction must never raise
        return _REDACTED


# --- Classification ---------------------------------------------------------
def _exception_chain(exc):
    seen = []
    while exc is not None and exc not in seen and len(seen) < 6:
        seen.append(exc)
        exc = exc.__cause__ or exc.__context__
    return seen


def _type_names(exc):
    """Names (and modules) of the exception classes in its MRO, lowercased."""
    names = []
    for cls in type(exc).__mro__:
        names.append(f"{cls.__module__}.{cls.__name__}".lower())
    return " ".join(names)


def _has(text, *needles):
    return any(n in text for n in needles)


_LLM_AUTH = (
    "authenticationerror",
    "apikeynotfound",
    "pandasaiapikeyerror",
    "invalid api key",
    "incorrect api key",
    "invalid_api_key",
    "insufficient_quota",
    "permissiondenied",
    "notfounderror",
)
_LLM_TRANSIENT = (
    "ratelimit",
    "rate limit",
    "serviceunavailable",
    "overloaded",
    "apiconnectionerror",
    "internalservererror",
    "bad gateway",
    "service unavailable",
)
_DB_CONN = (
    "could not connect",
    "connection refused",
    "could not translate host",
    "password authentication failed",
    "server closed the connection",
    "connection to server",
    "no pg_hba",
    "database system is starting",
    "ssl connection",
    "name or service not known",
    "getaddrinfo failed",
)
_DB_AUTH = ("password authentication failed", "no pg_hba", "authentication failed")
_SQL = (
    "syntaxerror",
    "undefinedcolumn",
    "undefinedtable",
    "undefinedfunction",
    "programmingerror",
    "psycopg2.errors",
    "invalidtextrepresentation",
    "datatypemismatch",
    "division by zero",
    'relation "',
    'column "',
    "sqlalchemy.exc.",
    "executesqlqueryn",
    "syntax error at or near",
)
_PROCESSING = (
    "codeexecutionerror",
    "nocodefounderror",
    "noresultfounderror",
    "invalidllmoutputtype",
    "invalidoutputvaluemismatch",
    "maliciousqueryerror",
    "maliciouscodegenerated",
    "baimporterror",
    "badimporterror",
    "unable to get your answer",
    "not able to get your answer",
)


def _build(category, cause, solution, user_message, recoverable, retry_allowed, diag):
    return ErrorInfo(
        failed=True,
        category=category,
        cause=cause,
        solution=solution,
        user_message=user_message,
        recoverable=recoverable,
        retry_allowed=retry_allowed,
        diagnostic=redact(diag),
    )


def _classify(type_names, text, from_error_response):
    """Return (category, recoverable, retry_allowed, cause_key) from signals."""
    low = text.lower()

    # LLM / API
    if _has(type_names, "litellm", "openai") or _has(low, *_LLM_AUTH, *_LLM_TRANSIENT):
        if _has(type_names + " " + low, *_LLM_AUTH):
            return LLM_API, False, False, "llm_auth"
        return LLM_API, True, True, "llm_transient"

    # DB connection
    if _has(
        type_names,
        "psycopg2.operationalerror",
        "sqlalchemy.exc.operationalerror",
        "sqlalchemy.exc.interfaceerror",
        "connectionerror",
        "connectionrefused",
    ) or _has(low, *_DB_CONN):
        if _has(low, *_DB_AUTH):
            return DB_CONNECTION, False, False, "db_auth"
        return DB_CONNECTION, True, True, "db_down"

    # Timeouts
    if _has(type_names, "timeouterror", "timeout") or _has(low, "timed out", "timeout"):
        return TIMEOUT, True, True, "timeout"

    # SQL execution
    if _has(type_names, "sqlalchemy.exc.", "psycopg2.") or _has(low, *_SQL):
        return SQL_EXECUTION, False, False, "sql"

    # PandasAI processing
    if from_error_response or _has(type_names, "pandasai") or _has(low, *_PROCESSING):
        if _has(low, "maliciousqueryerror", "maliciouscodegenerated"):
            return PROCESSING, False, False, "blocked"
        return PROCESSING, True, False, "processing"

    return UNKNOWN, False, False, "unknown"


_MESSAGES = {
    "llm_auth": dict(
        cause="The language-model service rejected the request (authentication, quota or model access).",
        solution="An administrator needs to check the API key, quota and model access.",
        user="I can't answer right now because of a configuration problem on my side. "
        "Please let the administrator know.",
    ),
    "llm_transient": dict(
        cause="The language-model service was temporarily unavailable or rate-limited.",
        solution="Wait a little and ask the same question again.",
        user="The AI service is temporarily unavailable or busy. "
        "Please try the same question again in a minute.",
    ),
    "db_auth": dict(
        cause="The database rejected the connection (authentication or access rules).",
        solution="An administrator needs to check the database access settings.",
        user="I can't reach the database because of an access problem on my side. "
        "Please let the administrator know.",
    ),
    "db_down": dict(
        cause="The database could not be reached or the connection was lost.",
        solution="Try again shortly; if it keeps failing, an administrator should check the database.",
        user="I couldn't connect to the database right now. Please try again in a moment.",
    ),
    "timeout": dict(
        cause="The operation took longer than allowed.",
        solution="Try again, or ask a narrower question (for example, a specific time period).",
        user="That took too long to answer. Please try again, or narrow the question "
        "(for example to a specific time period).",
    ),
    "sql": dict(
        cause="The database rejected the generated query.",
        solution="Rephrase the question, naming the metric, table or time period you mean.",
        user="I couldn't run a valid query for that question. "
        "Could you rephrase it, mentioning the metric and time period you want?",
    ),
    "blocked": dict(
        cause="The generated code was blocked by a safety check.",
        solution="Ask a read-only analytical question about the data.",
        user="I can't run that request. Please ask a question about the data "
        "(for example totals, averages or counts).",
    ),
    "processing": dict(
        cause="PandasAI could not produce a working answer after its built-in retries.",
        solution="Rephrase the question more specifically (metric, dataset, time period).",
        user="I wasn't able to work out an answer to that. "
        "Could you rephrase it, mentioning the metric and time period you want?",
    ),
    "unknown": dict(
        cause="Not determined: the available information does not identify a specific cause.",
        solution="Try again later; if the problem persists, report it to the administrator.",
        user="Sorry, something went wrong while processing your question. "
        "Please try again later.",
    ),
}


def handle_error(error, question=None) -> ErrorInfo:
    """Classify ``error`` (an exception or PandasAI ``ErrorResponse``).

    Never raises. ``question`` is accepted for context but never altered.
    """
    try:
        if isinstance(error, BaseException):
            chain = _exception_chain(error)
            type_names = " ".join(_type_names(e) for e in chain)
            text = " ".join(str(e) for e in chain)
            diag = "".join(
                traceback.format_exception(type(error), error, error.__traceback__)
            )
            from_response = False
        elif getattr(error, "type", None) == "error":  # PandasAI ErrorResponse
            type_names = ""
            text = str(getattr(error, "error", "") or "")
            diag = (
                f"{text}\nLast code executed:\n"
                f"{getattr(error, 'last_code_executed', '') or ''}"
            )
            from_response = True
        else:
            return unexpected_format_error(
                f"error object of type {type(error).__name__}"
            )

        category, recoverable, retry_allowed, key = _classify(
            type_names, text, from_response
        )
        msg = _MESSAGES[key]
        return _build(
            category,
            msg["cause"],
            msg["solution"],
            msg["user"],
            recoverable,
            retry_allowed,
            diag,
        )
    except Exception as exc:  # noqa: BLE001 - the handler itself must be safe
        msg = _MESSAGES["unknown"]
        return _build(
            UNKNOWN,
            msg["cause"],
            msg["solution"],
            msg["user"],
            False,
            False,
            f"error handler failed: {type(exc).__name__}",
        )


def empty_result_error(detail="") -> ErrorInfo:
    """The query ran but returned nothing usable."""
    return _build(
        EMPTY_RESULT,
        "The query returned no data for this question.",
        "Check the filters (such as the time period) or ask about a broader range.",
        "I didn't find any data matching that question. "
        "Try a different time period or fewer filters.",
        True,
        False,
        detail or "empty result",
    )


def unexpected_format_error(detail="") -> ErrorInfo:
    """The result had a type the output layer does not know how to interpret."""
    return _build(
        UNEXPECTED_FORMAT,
        "The result came back in a format I don't know how to read.",
        "Report this to the administrator; rephrasing may produce a different format.",
        "I got a result I couldn't interpret reliably, so I won't guess. "
        "Please try rephrasing your question.",
        False,
        False,
        detail or "unexpected result format",
    )


def is_error_response(response) -> bool:
    """True for a PandasAI ``ErrorResponse`` (it is returned, not raised)."""
    return getattr(response, "type", None) == "error"
