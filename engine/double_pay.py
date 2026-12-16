"""Premium days: the days paid double, Sunday and public holidays (decision 042).

One source of truth for which days count, read by the objective (S15/S16)
and the warnings.
"""

SUNDAY = 0  # the roster week always starts on Sunday (engine.model)


def premium_days(holidays: frozenset[int]) -> frozenset[int]:
    """Sunday plus the week's public holidays; a Sunday holiday counts once."""
    return frozenset({SUNDAY}) | holidays
