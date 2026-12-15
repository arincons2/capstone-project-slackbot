"""Reasoner: turn a successful PandasAI result into a concise text answer.

Deterministic on purpose: no LLM call, no SQL. It only re-presents values that
are already in the result, so it cannot change or invent any number, date or
category. Plain strings and PandasAI text answers pass through unchanged.
"""

import math
from datetime import date, datetime
from decimal import Decimal

from capstone_project_slackbot.output.error_handling import (
    empty_result_error,
    handle_error,
    is_error_response,
    unexpected_format_error,
)

MAX_ROWS = 20


def _is_missing(value) -> bool:
    if value is None:
        return True
    try:
        return isinstance(value, float) and math.isnan(value)
    except Exception:  # noqa: BLE001
        return False


def _unwrap_numpy(value):
    # numpy / pandas scalars -> plain Python, without changing the value
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):
        try:
            return value.item()
        except Exception:  # noqa: BLE001
            return value
    return value


def format_number(value) -> str:
    """Full-precision number with thousands separators (no rounding)."""
    value = _unwrap_numpy(value)
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        if math.isinf(value):
            return str(value)
        return format(Decimal(repr(value)), ",f")
    if isinstance(value, Decimal):
        return format(value, ",f")
    return str(value)


def format_cell(value) -> str:
    """Format one value from a table, dict or scalar result."""
    if _is_missing(value):
        return "N/A"
    value = _unwrap_numpy(value)
    if _is_missing(value):
        return "N/A"
    if isinstance(value, datetime):
        if (value.hour, value.minute, value.second, value.microsecond) == (0, 0, 0, 0):
            return value.date().isoformat()
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (bool, int, float, Decimal)):
        return format_number(value)
    return str(value)


def _empty_message() -> str:
    return empty_result_error().user_message


def _format_records(columns, rows) -> str:
    """Render tabular data. ``rows`` is a list of sequences."""
    if not rows:
        return _empty_message()

    if len(rows) == 1 and len(columns) == 1:
        return f"The result is {format_cell(rows[0][0])}."

    if len(rows) == 1:
        pairs = ", ".join(f"{c}: {format_cell(v)}" for c, v in zip(columns, rows[0]))
        return f"Result: {pairs}"

    shown = rows[:MAX_ROWS]
    lines = [
        "- " + ", ".join(f"{c}: {format_cell(v)}" for c, v in zip(columns, row))
        for row in shown
    ]
    header = f"Results ({len(rows)} rows):"
    if len(rows) > MAX_ROWS:
        header = f"Results (showing first {MAX_ROWS} of {len(rows)} rows):"
    return header + "\n" + "\n".join(lines)


def _interpret(value) -> str:
    """Interpret a raw result value; raises TypeError for unknown formats."""
    if _is_missing(value):
        return _empty_message()

    if isinstance(value, str):
        text = value.strip()
        return text if text else _empty_message()

    # pandas DataFrame / Series (duck-typed to avoid a hard import)
    if (
        hasattr(value, "to_dict")
        and hasattr(value, "columns")
        and hasattr(value, "itertuples")
    ):
        columns = [str(c) for c in value.columns]
        rows = [list(r) for r in value.itertuples(index=False, name=None)]
        return _format_records(columns, rows)
    if hasattr(value, "to_frame") and hasattr(value, "index"):  # Series
        rows = [[k, v] for k, v in value.items()]
        return _format_records(["index", "value"], rows)

    if isinstance(value, dict):
        if not value:
            return _empty_message()
        return "\n".join(f"{k}: {format_cell(v)}" for k, v in value.items())

    if isinstance(value, (list, tuple)):
        if not value:
            return _empty_message()
        if all(isinstance(r, dict) for r in value):
            columns = list(dict.fromkeys(k for r in value for k in r))
            rows = [[r.get(c) for c in columns] for r in value]
            return _format_records([str(c) for c in columns], rows)
        if all(isinstance(r, (str, int, float, Decimal, date)) for r in value):
            return _format_records(["value"], [[r] for r in value])
        raise TypeError("list with unsupported items")

    if isinstance(value, (bool, int, float, Decimal)) or hasattr(value, "item"):
        unwrapped = _unwrap_numpy(value)
        if isinstance(unwrapped, (bool, int, float, Decimal)):
            if _is_missing(unwrapped):
                return _empty_message()
            return f"The result is {format_number(unwrapped)}."
    if isinstance(value, (date, datetime)):
        return f"The result is {format_cell(value)}."

    raise TypeError(f"unsupported result type {type(value).__name__}")


def reason(question, response) -> str:
    """Return the final answer text for a successful ``response``.

    ``response`` may be a PandasAI response object (``.value``) or a raw value.
    ``question`` is accepted for context; it is never used to alter values.
    """
    if is_error_response(response):
        return handle_error(response, question).user_message

    kind = getattr(response, "type", None)
    value = getattr(response, "value", response)

    # Charts are file paths/objects produced by PandasAI: pass through.
    if kind == "chart":
        return str(value)

    try:
        # PandasAI text answers are already prose: keep them as written.
        return _interpret(value)
    except TypeError as exc:
        return unexpected_format_error(str(exc)).user_message
