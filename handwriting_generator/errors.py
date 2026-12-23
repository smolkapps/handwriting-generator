"""Errors that are safe and useful to show to the person writing."""

from __future__ import annotations


class HandwritingError(Exception):
    """A problem the user can act on.

    The message is always written for the user, so the CLI prints it as is and
    the studio returns it as is. Anything else that escapes is a bug: it gets
    logged, and the user sees a generic message instead of a stack trace.
    """

    code = "invalid"


class NotFound(HandwritingError):
    code = "not_found"


class LimitReached(HandwritingError):
    code = "limit"


class UnreadableImage(HandwritingError):
    code = "unreadable_image"


class ReaderBusy(HandwritingError):
    """The system's text reader failed. Nothing is wrong with the photo."""

    code = "reader_busy"
