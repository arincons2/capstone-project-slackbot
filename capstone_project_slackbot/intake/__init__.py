"""Intake: query validation plus guardrail, to run before PandasAI executes."""

from capstone_project_slackbot.intake.guardrail import (
    ALLOW,
    CLARIFY,
    REJECT,
    GuardrailDecision,
    evaluate,
)
from capstone_project_slackbot.intake.validation import (
    ValidationResult,
    validate_query,
)


def intake_check(question, context=None, llm=None):
    """Validate ``question`` and return ``(ValidationResult, GuardrailDecision)``.

    The Slackbot should call PandasAI only if ``decision.allow_execution`` is
    True; otherwise it should reply with ``decision.message``.
    """
    result = validate_query(question, context=context, llm=llm)
    return result, evaluate(result)


__all__ = [
    "ALLOW",
    "CLARIFY",
    "REJECT",
    "GuardrailDecision",
    "ValidationResult",
    "evaluate",
    "intake_check",
    "validate_query",
]
