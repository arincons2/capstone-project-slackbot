"""Output: error handling and recovery, plus the reasoner.

``process_response`` is the single entry point used by the engine: a PandasAI
``ErrorResponse`` goes to the error handler, anything else to the reasoner.
The result is always a plain ``str`` the Slackbot can send as-is.
"""

import logging

from capstone_project_slackbot.output.error_handling import (
    ErrorInfo,
    empty_result_error,
    handle_error,
    is_error_response,
    redact,
    unexpected_format_error,
)
from capstone_project_slackbot.output.reasoner import reason

logger = logging.getLogger(__name__)


def process_response(question, response) -> str:
    """Return the final user-facing text for a PandasAI ``response``."""
    try:
        if is_error_response(response):
            info = handle_error(response, question)
            logger.warning(
                "PandasAI failure (%s) for question %r:\n%s",
                info.category,
                question,
                info.diagnostic,
            )
            return info.user_message
        return reason(question, response)
    except Exception as exc:  # noqa: BLE001 - output must never crash the bot
        info = handle_error(exc, question)
        logger.warning(
            "Output processing failure (%s):\n%s", info.category, info.diagnostic
        )
        return info.user_message


__all__ = [
    "ErrorInfo",
    "empty_result_error",
    "handle_error",
    "is_error_response",
    "process_response",
    "reason",
    "redact",
    "unexpected_format_error",
]
