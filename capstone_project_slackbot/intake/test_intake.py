"""Tests for intake validation and guardrail (no DB, no network: fake LLM)."""

import json

import pytest

from capstone_project_slackbot.intake import guardrail, intake_check, validate_query
from capstone_project_slackbot.intake import validation as v
from capstone_project_slackbot.intake.schema_context import SchemaContext

CONTEXT = SchemaContext(
    dataset_names=("payments", "sessions", "users", "trials", "subscriptions"),
    description="Dataset: payments\n  Columns: amount_usd, method",
    model="fake-model",
)


def fake_llm(**fields):
    base = {
        "related": True,
        "data_exists": True,
        "ambiguous": False,
        "missing_info": False,
        "datasets": ["payments"],
        "reason": "",
        "clarification": "",
    }
    base.update(fields)
    return lambda prompt: json.dumps(base)


def check(llm):
    return intake_check("some question", context=CONTEXT, llm=llm)


# --- ALLOW ------------------------------------------------------------------
def test_clear_question_is_allowed():
    result, decision = check(fake_llm())
    assert result.status == v.ANSWERABLE
    assert decision.action == guardrail.ALLOW
    assert decision.allow_execution is True


# --- CLARIFY ----------------------------------------------------------------
def test_ambiguous_is_clarified_not_allowed():
    result, decision = check(
        fake_llm(ambiguous=True, clarification="Which metric do you mean?")
    )
    assert result.status == v.AMBIGUOUS
    assert decision.action == guardrail.CLARIFY
    assert decision.allow_execution is False
    assert decision.message == "Which metric do you mean?"


def test_missing_information_is_clarified_not_allowed():
    result, decision = check(
        fake_llm(missing_info=True, clarification="For which month?")
    )
    assert result.status == v.MISSING_INFORMATION
    assert decision.action == guardrail.CLARIFY
    assert decision.allow_execution is False
    assert decision.message == "For which month?"


def test_clarify_without_text_uses_default():
    _, decision = check(fake_llm(ambiguous=True))
    assert decision.message == guardrail.DEFAULT_CLARIFICATION


# --- REJECT -----------------------------------------------------------------
def test_unrelated_is_rejected():
    result, decision = check(
        fake_llm(related=False, datasets=[], reason="Not about data.")
    )
    assert result.status == v.UNRELATED
    assert decision.action == guardrail.REJECT
    assert decision.allow_execution is False
    assert decision.message == "Not about data."


def test_unavailable_data_is_rejected():
    result, decision = check(
        fake_llm(data_exists=False, reason="Payments has no country.")
    )
    assert result.status == v.DATA_UNAVAILABLE
    assert decision.action == guardrail.REJECT
    assert decision.allow_execution is False


def test_unrelated_wins_over_other_flags():
    result, decision = check(fake_llm(related=False, ambiguous=True, missing_info=True))
    assert result.status == v.UNRELATED
    assert decision.action == guardrail.REJECT


# --- Fail-closed: invalid / inconclusive ------------------------------------
@pytest.mark.parametrize(
    "raw",
    [
        "not json at all",
        "{broken",
        "[]",
        json.dumps({"related": True}),
        json.dumps(
            {
                "related": "yes",
                "data_exists": True,
                "ambiguous": False,
                "missing_info": False,
            }
        ),
        # answerable flags but no dataset identified
        json.dumps(
            {
                "related": True,
                "data_exists": True,
                "ambiguous": False,
                "missing_info": False,
                "datasets": ["unknown_table"],
            }
        ),
    ],
)
def test_bad_llm_output_never_allowed(raw):
    result, decision = check(lambda prompt: raw)
    assert result.status == v.INVALID
    assert decision.allow_execution is False


def test_llm_exception_never_allowed():
    def boom(prompt):
        raise RuntimeError("network down")

    result, decision = check(boom)
    assert result.status == v.INVALID
    assert decision.allow_execution is False


@pytest.mark.parametrize("question", ["", "   ", None, 123])
def test_empty_or_invalid_question_never_allowed(question):
    result = validate_query(question, context=CONTEXT, llm=fake_llm())
    assert result.status == v.INVALID
    assert guardrail.evaluate(result).allow_execution is False


# --- Guardrail robustness (consumes results only) ---------------------------
@pytest.mark.parametrize("bad", [None, "answerable", {"status": "answerable"}, 42])
def test_guardrail_rejects_non_results(bad):
    assert guardrail.evaluate(bad).allow_execution is False


def make_result(**overrides):
    fields = dict(
        status=v.ANSWERABLE,
        is_related=True,
        data_available=True,
        is_ambiguous=False,
        missing_information=False,
        datasets=("payments",),
    )
    fields.update(overrides)
    return v.ValidationResult(**fields)


@pytest.mark.parametrize(
    "overrides",
    [
        dict(is_ambiguous=True),
        dict(missing_information=True),
        dict(is_related=False),
        dict(data_available=False),
        dict(datasets=()),
        dict(status="something_else"),
        dict(status=v.INVALID),
        dict(is_related=1),  # truthy but not a real bool
    ],
)
def test_contradictory_or_unclean_answerable_is_not_allowed(overrides):
    assert guardrail.evaluate(make_result(**overrides)).allow_execution is False


def test_guardrail_does_not_validate(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("guardrail must not run validation")

    monkeypatch.setattr(v, "validate_query", forbidden)
    monkeypatch.setattr(v, "_default_llm", forbidden)
    assert guardrail.evaluate(make_result()).action == guardrail.ALLOW
    assert (
        guardrail.evaluate(make_result(status=v.UNRELATED, is_related=False)).action
        == guardrail.REJECT
    )


def test_only_allow_has_allow_execution_true():
    for status in v.STATUSES:
        decision = guardrail.evaluate(make_result(status=status))
        assert decision.allow_execution == (decision.action == guardrail.ALLOW)
