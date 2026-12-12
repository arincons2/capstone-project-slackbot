"""Slack entry point: connects direct messages to the PandasAI engine.

Run from the project root with:
    poetry run python -m capstone_project_slackbot.main

Message format (explicit dataset prefix):
    payments: What is the total payment amount by method?
    sessions: How does user activity change over time?
"""

import logging
import os
import re
from pathlib import Path

from dotenv import load_dotenv
from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler

# Load the project's root .env BEFORE importing the engine (it reads DB_* vars).
PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env")

from capstone_project_slackbot.engine.pandasai_engine import ask_question  # noqa: E402

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Slack limits message text to ~40,000 chars; stay well below it.
MAX_MESSAGE_LENGTH = 3000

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


def format_response(response):
    """Convert a PandasAI response object into text suitable for Slack."""
    # PandasAI 3.x response objects usually expose their content as `.value`.
    value = getattr(response, "value", response)
    text = str(value).strip() if value is not None else ""

    if not text:
        return "I couldn't generate an answer for that question."

    if len(text) > MAX_MESSAGE_LENGTH:
        text = text[:MAX_MESSAGE_LENGTH] + "\n… (answer truncated)"

    return text


def create_app():
    """Initialize the Slack Bolt app and register the message listener."""
    bot_token = os.getenv("SLACK_BOT_TOKEN")
    if not bot_token:
        raise ValueError("Missing environment variable: SLACK_BOT_TOKEN")

    # The signing secret is optional in Socket Mode; pass it if available.
    signing_secret = os.getenv("SLACK_SIGNING_SECRET")
    app = App(token=bot_token, signing_secret=signing_secret)

    @app.event("message")
    def handle_message(event, say):
        """Answer direct-message questions using the PandasAI engine."""
        # Ignore edits/deletes/joins etc. and anything sent by a bot
        # (including this bot's own replies).
        if event.get("subtype") or event.get("bot_id"):
            return

        # Only handle direct messages.
        if event.get("channel_type") != "im":
            return

        text = event.get("text", "")
        if not text.strip():
            return

        parsed = parse_dataset_and_question(text)
        if parsed is None:
            say(USAGE_MESSAGE)
            return

        dataset_name, question = parsed

        try:
            say(f"Analyzing the *{dataset_name}* dataset… this may take a moment.")
            response = ask_question(dataset_name, question)
            say(format_response(response))
        except Exception:
            # Log the traceback but keep the Slack app running.
            logger.exception("Error while processing question: %r", question)
            say(
                "Sorry, something went wrong while processing your question. "
                "Please try rephrasing it or try again later."
            )

    return app


def main():
    """Start the Slack app in Socket Mode."""
    app_token = os.getenv("SLACK_APP_TOKEN")
    if not app_token:
        raise ValueError("Missing environment variable: SLACK_APP_TOKEN")

    app = create_app()
    logger.info("Starting Slack bot in Socket Mode...")
    SocketModeHandler(app, app_token).start()


if __name__ == "__main__":
    main()
