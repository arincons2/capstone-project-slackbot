"""Guardrail: turn a ValidationResult into ALLOW / CLARIFY / REJECT.

The guardrail never validates the question itself; it only evaluates the
structured result produced by ``validation.validate_query``. It is fail-closed:
only a fully consistent, clean "answerable" result authorizes PandasAI.
"""

from dataclasses import dataclass

from capstone_project_slackbot.intake.validation import (
    AMBIGUOUS,
    ANSWERABLE,
    DATA_UNAVAILABLE,
    MISSING_INFORMATION,
    UNRELATED,
    ValidationResult,
)

ALLOW = "ALLOW"
CLARIFY = "CLARIFY"
REJECT = "REJECT"

DEFAULT_CLARIFICATION = (
    "Could you give more detail or rephrase your question "
    "(which data, metric and time period you mean)?"
)
DEFAULT_UNRELATED = (
    "I can't answer that question: I only have data about payments, "
    "sessions, users, trials and subscriptions."
)
DEFAULT_UNAVAILABLE = (
    "I can't answer that: the data needed for this question is not available "
    "in my datasets."
)
DEFAULT_INCONCLUSIVE = (
    "I couldn't verify that I can answer this reliably. "
    "Could you rephrase your question?"
)


@dataclass(frozen=True)
class GuardrailDecision:
    """What the Slackbot should do with the question."""

    action: str  # ALLOW, CLARIFY or REJECT
    allow_execution: bool  # True only when action == ALLOW
    message: str = ""  # clarification request or explanation for the user


def _is_clean_answerable(result: ValidationResult) -> bool:
    """True only if status and every flag agree the question is answerable."""
    return (
        result.status == ANSWERABLE
        and result.is_related is True
        and result.data_available is True
        and result.is_ambiguous is False
        and result.missing_information is False
        and isinstance(result.datasets, tuple)
        and len(result.datasets) > 0
    )


def evaluate(result) -> GuardrailDecision:
    """Decide ALLOW, CLARIFY or REJECT from a validation result."""
    # Anything that is not a proper result (None, wrong type) is inconclusive.
    if not isinstance(result, ValidationResult):
        return GuardrailDecision(CLARIFY, False, DEFAULT_INCONCLUSIVE)

    if _is_clean_answerable(result):
        return GuardrailDecision(ALLOW, True, "")

    reason = result.reason if isinstance(result.reason, str) else ""

    if result.status == UNRELATED:
        return GuardrailDecision(REJECT, False, reason or DEFAULT_UNRELATED)
    if result.status == DATA_UNAVAILABLE:
        return GuardrailDecision(REJECT, False, reason or DEFAULT_UNAVAILABLE)
    if result.status in (AMBIGUOUS, MISSING_INFORMATION):
        clarification = (
            result.clarification if isinstance(result.clarification, str) else ""
        )
        return GuardrailDecision(CLARIFY, False, clarification or DEFAULT_CLARIFICATION)

    # INVALID, unknown status, or contradictory "answerable" result.
    return GuardrailDecision(CLARIFY, False, DEFAULT_INCONCLUSIVE)
