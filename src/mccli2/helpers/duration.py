"""Parsing of CLI durations."""

from .errors import CmdError, ERR_USAGE

_MULTIPLIERS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def parse_duration(value, *, default_unit="m", max_seconds=0xffffffff):
    """Parse a duration with an optional s, m, h, or d suffix."""
    text = str(value).strip().lower()
    multiplier = _MULTIPLIERS[default_unit]
    if text and text[-1] in _MULTIPLIERS:
        multiplier = _MULTIPLIERS[text[-1]]
    number = text[:-1] if text and text[-1] in _MULTIPLIERS else text
    try:
        seconds = int(float(number) * multiplier)
    except (TypeError, ValueError, OverflowError):
        raise CmdError("duration must be a number with optional s, m, h, or d suffix", ERR_USAGE) from None
    if not 0 <= seconds <= max_seconds:
        raise CmdError(f"duration must be from 0 to {max_seconds} seconds", ERR_USAGE)
    return seconds
