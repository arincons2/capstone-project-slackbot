"""Integration tests: Slack message handler -> intake -> engine.

No DB, Slack or network access. The engine module is replaced by a stub (so
importing ``main`` does not connect to anything), the validation LLM is faked,
and the real Slack ``message`` handler registered by ``create_app`` is driven
directly. The real ``validate_query`` and ``evaluate`` run unmodified.
"""

import json
import sys
import types

import pytest

from capstone_project_slackbot.intake import validation as v


@pytest.fixture
def main_module(monkeypatch):
    calls = []

    engine = types.ModuleType("capstone_project_slackbot.engine.pandasai_engine")
    engine.DATASET_METADATA = {"payments": {}, "users": {}}
    engine._describe_datasets = lambda: "Dataset: payments\nDataset: users"
    engine.CLASSIFIER_MODEL = "fake-model"
    engine.UNRELATED_MESSAGE = "unrelated"

    def ask_question(question):
        calls.append(question)
        return "ENGINE ANSWER"

    engine.ask_question = ask_question
    monkeypatch.setitem(
        sys.modules, "capstone_project_slackbot.engine.pandasai_engine", engine
    )
    monkeypatch.delitem(sys.modules, "capstone_project_slackbot.main", raising=False)

    import capstone_project_slackbot.main as main

    main.engine_calls = calls
    return main


def _fake_llm(monkeypatch, **fields):
    data = {
        "related": True,
        "data_exists": True,
        "ambiguous": False,
        "missing_info": False,
        "datasets": ["users"],
        "reason": "",
        "clarification": "",
    }
    data.update(fields)
    monkeypatch.setattr(v, "_default_llm", lambda model: lambda prompt: json.dumps(data))


def _send(main, monkeypatch, text):
    """Drive the real registered Slack message handler; return what it said."""
    handlers = {}

    class FakeApp:
        def __init__(self, **kwargs):
            pass

        def event(self, name):
            def register(fn):
                handlers[name] = fn
                return fn

            return register

    monkeypatch.setenv("SLACK_BOT_TOKEN", "xoxb-test")
    monkeypatch.setattr(main, "App", FakeApp)
    main.create_app()

    said = []
    handlers["message"]({"channel_type": "im", "text": text}, said.append)
    return said


def test_allow_calls_engine_and_returns_its_answer(main_module, monkeypatch):
    _fake_llm(monkeypatch)
    said = _send(main_module, monkeypatch, "How many users signed up in January 2026?")
    assert main_module.engine_calls == ["How many users signed up in January 2026?"]
    assert said[-1] == "ENGINE ANSWER"


def test_clarify_does_not_call_engine(main_module, monkeypatch):
    _fake_llm(monkeypatch, ambiguous=True, clarification="Which metric do you mean?")
    said = _send(main_module, monkeypatch, "Which plan is best?")
    assert main_module.engine_calls == []
    assert said[-1] == "Which metric do you mean?"


def test_reject_does_not_call_engine(main_module, monkeypatch):
    _fake_llm(monkeypatch, related=False, datasets=[], reason="Not about the data.")
    said = _send(main_module, monkeypatch, "What is the weather in Paris?")
    assert main_module.engine_calls == []
    assert said[-1] == "Not about the data."


def test_validator_failure_fails_closed(main_module, monkeypatch):
    def boom(model):
        def call(prompt):
            raise RuntimeError("LLM down")

        return call

    monkeypatch.setattr(v, "_default_llm", boom)
    said = _send(main_module, monkeypatch, "How many users signed up?")
    assert main_module.engine_calls == []
    assert "rephrase" in said[-1]


def test_engine_error_does_not_crash_handler(main_module, monkeypatch):
    _fake_llm(monkeypatch)

    def failing(question):
        raise RuntimeError("db down")

    monkeypatch.setattr(main_module, "ask_question", failing)
    said = _send(main_module, monkeypatch, "How many users signed up?")
    assert said[-1]  # a safe error message was sent, no exception escaped
