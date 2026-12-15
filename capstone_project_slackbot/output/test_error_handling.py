"""Tests for the error handling and recovery mechanism (no live DB or API)."""

from types import SimpleNamespace

import pytest

from capstone_project_slackbot.output import handle_error, process_response, redact
from capstone_project_slackbot.output import error_handling as eh

SECRET_PASS = "S3cr3tP@ssw0rd!"
SECRET_KEY = "sk-abcdef1234567890XYZ"
CONN = f"postgresql://admin:{SECRET_PASS}@db.internal:5432/prod"


@pytest.fixture(autouse=True)
def db_env(monkeypatch):
    """The real host/user come from env vars (.env); the redactor masks them."""
    monkeypatch.setenv("DB_HOST", "db.internal")
    monkeypatch.setenv("DB_USER", "admin")


def error_response(trace):
    """Mimics pandasai.core.response.ErrorResponse (returned, not raised)."""
    return SimpleNamespace(
        type="error",
        value="Unfortunately, I was not able to get your answer. Please try again.",
        error=trace,
        last_code_executed="execute_sql_query('SELECT 1')",
    )


class OperationalError(Exception):  # stands in for psycopg2.OperationalError
    pass


OperationalError.__module__ = "psycopg2"


class RateLimitError(Exception):
    pass


RateLimitError.__module__ = "litellm.exceptions"


def assert_safe(info):
    for secret in (SECRET_PASS, SECRET_KEY, "db.internal", "admin"):
        assert secret not in info.user_message
        assert secret not in info.diagnostic
    assert "Traceback" not in info.user_message


def test_database_connection_failure():
    exc = OperationalError(f'could not connect to server at "db.internal": {CONN}')
    info = handle_error(exc)
    assert info.failed and info.category == eh.DB_CONNECTION
    assert info.recoverable and info.retry_allowed
    assert info.cause and info.solution
    assert_safe(info)


def test_database_authentication_failure_is_not_retryable():
    info = handle_error(
        OperationalError('password authentication failed for user "admin"')
    )
    assert info.category == eh.DB_CONNECTION
    assert not info.recoverable and not info.retry_allowed


def test_sql_execution_failure_from_error_response():
    trace = (
        "Traceback...\npandasai.exceptions.CodeExecutionError\n"
        'psycopg2.errors.UndefinedColumn: column "foo" does not exist'
    )
    info = handle_error(error_response(trace))
    assert info.category == eh.SQL_EXECUTION
    assert not info.retry_allowed  # same SQL would fail again
    assert "rephrase" in info.solution.lower()


def test_pandasai_processing_error():
    info = handle_error(error_response("Traceback...\nCodeExecutionError: boom"))
    assert info.failed and info.category == eh.PROCESSING
    assert not info.retry_allowed
    assert info.user_message


def test_llm_rate_limit_is_recoverable():
    info = handle_error(RateLimitError(f"Rate limit reached, key {SECRET_KEY}"))
    assert info.category == eh.LLM_API
    assert info.recoverable and info.retry_allowed
    assert_safe(info)


def test_llm_auth_failure_is_not_recoverable():
    info = handle_error(Exception("AuthenticationError: Incorrect API key provided"))
    assert info.category == eh.LLM_API and not info.recoverable


def test_timeout():
    info = handle_error(TimeoutError("operation timed out"))
    assert info.category == eh.TIMEOUT and info.recoverable


def test_empty_and_unexpected_format_helpers():
    empty = eh.empty_result_error()
    assert empty.failed and empty.category == eh.EMPTY_RESULT
    odd = eh.unexpected_format_error("weird")
    assert odd.category == eh.UNEXPECTED_FORMAT and not odd.retry_allowed


def test_unexpected_exception_does_not_invent_a_cause():
    info = handle_error(RuntimeError("something odd"))
    assert info.failed and info.category == eh.UNKNOWN
    assert "not determined" in info.cause.lower()
    assert not info.retry_allowed
    assert "something odd" not in info.user_message


def test_handler_never_raises_on_garbage():
    for garbage in (None, 42, object(), "text", {"a": 1}):
        info = handle_error(garbage)
        assert info.failed and info.user_message


def test_no_secrets_leak_from_error_response(monkeypatch):
    monkeypatch.setenv("DB_PASS", SECRET_PASS)
    monkeypatch.setenv("OPENAI_API_KEY", SECRET_KEY)
    trace = f"connect({CONN}) password={SECRET_PASS} Authorization: Bearer {SECRET_KEY}"
    info = handle_error(error_response(trace))
    assert_safe(info)
    assert "[REDACTED]" in info.diagnostic


def test_redact_masks_connection_strings_and_tokens():
    out = redact(f"{CONN} api_key={SECRET_KEY} password: {SECRET_PASS}")
    assert SECRET_PASS not in out and SECRET_KEY not in out
    assert "admin" not in out


def test_redact_masks_env_values(monkeypatch):
    monkeypatch.setenv("DB_HOST", "very-private-host.example")
    assert "very-private-host" not in redact("failed on very-private-host.example")


def test_successful_execution_does_not_trigger_error_handling():
    ok = SimpleNamespace(type="number", value=42)
    assert process_response("How many?", ok) == "The result is 42."
    assert not eh.is_error_response(ok)


def test_process_response_turns_error_response_into_safe_message():
    resp = error_response(f"CodeExecutionError {CONN}")
    text = process_response("q", resp)
    assert SECRET_PASS not in text and "Traceback" not in text
    assert text == handle_error(resp).user_message


@pytest.mark.parametrize("value", [None, "", float("nan")])
def test_empty_results_do_not_crash(value):
    assert process_response("q", SimpleNamespace(type="string", value=value))
