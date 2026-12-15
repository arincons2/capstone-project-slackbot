"""Tests for the reasoner (no live DB or API)."""

import re
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pandas as pd

from capstone_project_slackbot.output import reason
from capstone_project_slackbot.output.reasoner import MAX_ROWS


def number(v):
    return SimpleNamespace(type="number", value=v)


def string(v):
    return SimpleNamespace(type="string", value=v)


def frame(df):
    return SimpleNamespace(type="dataframe", value=df)


def numbers_in(text):
    return {n.replace(",", "") for n in re.findall(r"\d[\d,]*\.?\d*", text)}


def test_numerical_result():
    assert reason("How many users?", number(1234)) == "The result is 1,234."


def test_numerical_precision_is_preserved():
    assert "1,234,567.8912" in reason("q", number(1234567.8912))
    assert "0.30000000000000004" in reason("q", number(0.1 + 0.2))
    assert "12345678901234567890" in reason("q", number(12345678901234567890)).replace(
        ",", ""
    )
    assert "19.99" in reason("q", number(Decimal("19.99")))
    # tiny floats must not switch to scientific notation
    assert "e-" not in reason("q", number(0.0000001)).lower()


def test_numpy_scalars_are_unwrapped():
    import numpy as np

    assert "5.5" in reason("q", number(np.float64(5.5)))
    assert "7" in reason("q", number(np.int64(7)))


def test_multiple_rows():
    df = pd.DataFrame(
        {"plan": ["basic", "pro", "team"], "revenue": [100.5, 2500.25, 40]}
    )
    out = reason("revenue by plan", frame(df))
    assert out.startswith("Results (3 rows):")
    assert "plan: pro, revenue: 2,500.25" in out
    assert "plan: basic, revenue: 100.5" in out


def test_dates_and_categories():
    df = pd.DataFrame(
        {
            "month": [pd.Timestamp("2026-06-01"), pd.Timestamp("2026-07-01")],
            "method": ["Apple Pay", "PayPal"],
        }
    )
    out = reason("q", frame(df))
    assert "2026-06-01" in out and "2026-07-01" in out
    assert "Apple Pay" in out and "PayPal" in out
    assert "00:00:00" not in out
    assert "2026-03-05" in reason("q", {"d": date(2026, 3, 5)})
    assert "2026-03-05 10:30:00" in reason("q", {"d": datetime(2026, 3, 5, 10, 30)})


def test_single_row_and_single_cell():
    assert reason("q", frame(pd.DataFrame({"n": [42]}))) == "The result is 42."
    out = reason("q", frame(pd.DataFrame({"plan": ["pro"], "total": [10]})))
    assert out == "Result: plan: pro, total: 10"


def test_large_tables_are_capped_and_say_so():
    df = pd.DataFrame({"i": range(MAX_ROWS + 5)})
    out = reason("q", frame(df))
    assert f"first {MAX_ROWS} of {MAX_ROWS + 5} rows" in out
    assert out.count("\n- ") == MAX_ROWS


def test_empty_results_do_not_invent_an_answer():
    for empty in (
        frame(pd.DataFrame({"a": []})),
        string(""),
        string(None),
        SimpleNamespace(type="string", value=[]),
        SimpleNamespace(type="string", value={}),
    ):
        out = reason("q", empty)
        assert "didn't find any data" in out
        assert not re.search(r"\d", out)


def test_unexpected_format_is_reported_not_guessed():
    out = reason("q", SimpleNamespace(type="string", value=object()))
    assert "couldn't interpret" in out
    assert "object at" not in out  # no raw repr leaked


def test_strings_pass_through_unchanged():
    text = "The plan that brought in the most revenue was 'pro', with $1,234.50."
    assert reason("q", text) == text
    assert reason("q", string(text)) == text


def test_dict_result():
    out = reason("q", {"total": 1500.5, "count": 3})
    assert out == "total: 1,500.5\ncount: 3"


def test_reasoner_does_not_invent_values():
    df = pd.DataFrame({"plan": ["a", "b"], "total": [1234.56, 78.9]})
    out = reason("q", frame(df))
    assert numbers_in(out) <= {"2", "1234.56", "78.9"}  # "2" is the row count
    out = reason("q", number(987654.321))
    assert numbers_in(out) <= {"987654.321"}


def test_error_response_is_routed_to_error_handling():
    resp = SimpleNamespace(
        type="error", value="x", error="CodeExecutionError", last_code_executed=""
    )
    assert "rephrase" in reason("q", resp).lower()
