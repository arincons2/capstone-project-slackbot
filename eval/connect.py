"""The one place the eval touches your bot.

run_eval.py calls ask_bot() once per question and checks what it returns.
"""

#from #my_bot.main import answer
from capstone_project_slackbot.engine.pandasai_engine import ask_question  # noqa: E402


def ask_bot(question: str) -> str:
    """Send a question to the bot and return its answer as text."""

    response = ask_question(question)

    # The engine may already return a regular string.
    if isinstance(response, str):
        return response

    # Extract the actual answer from PandasAI response objects.
    value = getattr(response, "value", None)

    if value is not None:
        return str(value)

    # Fallback for other response types.
    return str(response)