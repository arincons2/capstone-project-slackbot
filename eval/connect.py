"""The one place the eval touches your bot.

run_eval.py calls ask_bot() once per question and checks what it returns.
"""

import logging

from capstone_project_slackbot.engine.pandasai_engine import ask_question

logger = logging.getLogger(__name__)


def ask_bot(question: str) -> str:
    """Return the bot's answer to `question` as text (no Slack involved)."""
    try:
        response = ask_question(question)
    except Exception:
        # run_eval.py records the exception as a failed question.
        logger.exception("Error while processing question: %r", question)
        raise

    # PandasAI 3.x response objects expose their content as `.value`.
    return str(getattr(response, "value", response))
