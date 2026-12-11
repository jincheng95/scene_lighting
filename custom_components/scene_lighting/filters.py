"""Python twins of the Jinja filters the lighting scripts use.

Parity with the scripts depends on these matching Home Assistant's template
filters exactly, including their quirks. Each function names the filter it
mirrors.
"""

from __future__ import annotations

from typing import Any

from jinja2.filters import do_int

_RAISE: Any = object()


def to_int(value: Any, default: Any = _RAISE) -> int:
    """`| int` and `| int(default)`.

    Jinja tries `int()`, then `int(float())`, so "42.7" gives 42. Home Assistant
    returns the default on overflow and raises when no default was given.
    """
    try:
        result = do_int(value, default=_RAISE)
    except OverflowError:
        result = _RAISE
    if result is _RAISE:
        if default is _RAISE:
            raise ValueError(f"int got invalid input {value!r} and no default")
        return default
    return result


def to_float(value: Any, default: Any = _RAISE) -> float:
    """`| float` and `| float(default)`."""
    try:
        return float(value)
    except (ValueError, TypeError, OverflowError):
        if default is _RAISE:
            raise ValueError(f"float got invalid input {value!r} and no default") from None
        return default


def ha_round(value: Any) -> int:
    """`| round` and `| round(0)`.

    Home Assistant's round uses Python's `round()`, so halves go to the even
    neighbour, and returns an int at precision 0.
    """
    return int(round(float(value), 0))


def jinja_str(value: Any) -> str:
    """The `~` operator's string conversion."""
    return value if isinstance(value, str) else str(value)
