"""The one place the eval touches your bot.

run_eval.py calls ask_bot() once per question and checks what it returns.
"""

#from #my_bot.main import answer
import re

from capstone_project_slackbot.engine.pandasai_engine import ask_question  # noqa: E402

# Matches "payments: question" or "sessions: question" (case-insensitive).
PREFIX_PATTERN = re.compile(
    r"^\s*(payments|sessions)\s*:\s*(.+)", re.IGNORECASE | re.DOTALL
)

USAGE_MESSAGE = (
    "I couldn't tell which dataset you mean. Please start your message with "
    "`payments:` or `sessions:` followed by your question.\n\n"
    "Examples:\n"
    "• `payments: What is the total payment amount by method?`\n"
    "• `sessions: How does user activity change over time?`"
)


def parse_dataset_and_question(text):
    """Return (dataset_name, question) from a message, or None if invalid."""
    match = PREFIX_PATTERN.match(text or "")
    if not match:
        return None

    dataset_name = match.group(1).lower()
    question = match.group(2).strip()
    if not question:
        return None

    return dataset_name, question

def ask_bot(dataset_name: str, question: str) -> str:
    # Call the function that turns a question into your bot's answer, not Slack
    # itself. Import it at the top of this file and return the answer as text:
    
    
    parsed = parse_dataset_and_question(text)
    if parsed is None:
        say(USAGE_MESSAGE)
        return

    dataset_name, question = parsed

    try:
        return ask_question(dataset_name, question) #response = ask_question(dataset_name, question)
    except Exception:
        # Log the traceback but keep the Slack app running.
        #logger.exception("Error while processing question: %r", question)
        #say(
        #    "Sorry, something went wrong while processing your question. "
        #    "Please try rephrasing it or try again later."
        #   )

    #     from my_bot.main import answer
    #
         #def ask_bot(question: str) -> str:
             #return #ask_question(question) #answer(question)
        raise NotImplementedError("Connect your bot in eval/connect.py, then re-run.")
