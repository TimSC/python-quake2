"""Exceptions raised by q2data."""

__all__ = ["FormatError"]


class FormatError(ValueError):
    """A file is not in the expected format, or is damaged."""
