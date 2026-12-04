"""
Clock helpers.

Use :func:`utc_now` wherever the current time is needed, so every timestamp
is timezone-aware UTC and tests have a single function to patch.
"""

from datetime import datetime, timezone


def utc_now() -> datetime:
    """Return the current time as a timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)
