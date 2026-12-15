"""Query validation: decide whether a question can be answered from the data.

This module only *describes* the question (it never allows or blocks anything).
The guardrail in ``guardrail.py`` consumes the ``ValidationResult`` returned here.
"""

import json
import re
from dataclasses import dataclass
from datetime import date
from typing import Callable, Optional

from capstone_project_slackbot.intake.schema_context import (
    SchemaContext,
    load_schema_context,
)

# --- Validation statuses ----------------------------------------------------
ANSWERABLE = "answerable"
UNRELATED = "unrelated"
DATA_UNAVAILABLE = "data_unavailable"
AMBIGUOUS = "ambiguous"
MISSING_INFORMATION = "missing_information"
INVALID = "invalid"  # validation failed or was inconclusive

STATUSES = (
    ANSWERABLE,
    UNRELATED,
    DATA_UNAVAILABLE,
    AMBIGUOUS,
    MISSING_INFORMATION,
    INVALID,
)


@dataclass(frozen=True)
class ValidationResult:
    """Structured outcome of validating one question."""

    status: str
    is_related: bool  # question concerns the available datasets
    data_available: bool  # the needed data exists in those datasets
    is_ambiguous: bool
    missing_information: bool  # an essential parameter is missing
    datasets: tuple = ()  # datasets that would be needed
    reason: str = ""
    clarification: str = ""  # what to ask the user, if anything


def _invalid(reason: str) -> ValidationResult:
    """Result for any failure: never answerable."""
    return ValidationResult(
        status=INVALID,
        is_related=False,
        data_available=False,
        is_ambiguous=False,
        missing_information=False,
        reason=reason,
    )


def build_validation_prompt(question: str, context: SchemaContext) -> str:
    """Prompt asking the LLM to assess the question against the schemas."""
    return (
        "You validate questions before they are run against a database.\n"
        "Available datasets (the ONLY data that exists):\n\n"
        f"{context.description}\n\n"
        f"Today's date: {date.today().isoformat()}\n"
        f"Question: {question}\n\n"
        "Assess the question and reply ONLY with JSON using exactly these keys:\n"
        '{"related": bool, "data_exists": bool, "ambiguous": bool, '
        '"missing_info": bool, "datasets": [dataset names needed], '
        '"reason": "short explanation", "clarification": "question to ask the user, or empty"}\n'
        "- related: true if the question is about the data in these datasets "
        "(subscriptions, payments, users, sessions, trials); false for anything else.\n"
        "- data_exists: true only if every column/metric the question needs exists in "
        "these datasets (e.g. a question about a country of payments has no such column). "
        "Joins on shared id columns are allowed.\n"
        "- ambiguous: true if the question has several plausible interpretations or the "
        "choice of dataset/metric is unclear.\n"
        "- missing_info: true if an essential parameter (time period, metric, group, "
        "threshold, ...) is needed for a reliable answer but not given and cannot be "
        "reasonably inferred.\n"
        "- If ambiguous or missing_info is true, write a clarification question.\n"
        "Do not answer the question itself."
    )


def _default_llm(model: str) -> Callable[[str], str]:
    def call(prompt: str) -> str:
        from litellm import completion

        result = completion(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0,
        )
        return result.choices[0].message.content or ""

    return call


def _as_bool(value) -> Optional[bool]:
    return value if isinstance(value, bool) else None


def parse_validation_response(raw: str, context: SchemaContext) -> ValidationResult:
    """Turn the LLM reply into a ValidationResult; anything malformed is INVALID."""
    match = re.search(r"\{.*\}", raw or "", re.DOTALL)
    if not match:
        return _invalid("Validator returned no JSON.")
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return _invalid("Validator returned malformed JSON.")
    if not isinstance(data, dict):
        return _invalid("Validator returned an unexpected structure.")

    related = _as_bool(data.get("related"))
    data_exists = _as_bool(data.get("data_exists"))
    ambiguous = _as_bool(data.get("ambiguous"))
    missing = _as_bool(data.get("missing_info"))
    if None in (related, data_exists, ambiguous, missing):
        return _invalid("Validator response had missing or non-boolean fields.")

    datasets = data.get("datasets", [])
    if not isinstance(datasets, list):
        return _invalid("Validator response had invalid 'datasets'.")
    datasets = tuple(
        d.lower()
        for d in datasets
        if isinstance(d, str) and d.lower() in context.dataset_names
    )

    reason = data.get("reason") if isinstance(data.get("reason"), str) else ""
    clarification = (
        data.get("clarification") if isinstance(data.get("clarification"), str) else ""
    )

    # Precedence: unrelated > data unavailable > ambiguous > missing info.
    if not related:
        status = UNRELATED
    elif not data_exists:
        status = DATA_UNAVAILABLE
    elif ambiguous:
        status = AMBIGUOUS
    elif missing:
        status = MISSING_INFORMATION
    elif not datasets:
        return _invalid("Validator did not identify any dataset for the question.")
    else:
        status = ANSWERABLE

    return ValidationResult(
        status=status,
        is_related=related,
        data_available=data_exists,
        is_ambiguous=ambiguous,
        missing_information=missing,
        datasets=datasets,
        reason=reason.strip(),
        clarification=clarification.strip(),
    )


def validate_query(
    question: str,
    context: Optional[SchemaContext] = None,
    llm: Optional[Callable[[str], str]] = None,
) -> ValidationResult:
    """Validate ``question`` against the available datasets.

    ``context`` and ``llm`` are injectable (for tests or reuse); by default the
    context comes from the existing engine and the LLM is called via litellm.
    Never raises: any failure yields an ``INVALID`` result.
    """
    if not isinstance(question, str) or not question.strip():
        return _invalid("The question is empty.")

    try:
        context = context or load_schema_context()
        llm = llm or _default_llm(context.model)
        raw = llm(build_validation_prompt(question.strip(), context))
        return parse_validation_response(raw, context)
    except Exception as exc:  # noqa: BLE001 - fail closed on any error
        return _invalid(f"Validation could not be completed ({type(exc).__name__}).")
