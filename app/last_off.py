"""The last-off answer and the one formula that turns it into a carry-over count.

A nurse's answer to "when was <name> last off?" is stored as the date itself plus
the Saturday seam the question was about (spec §6). The 0-6 count the engine
needs is derived here, in one place, each time a roster is made. An answer
about a different seam is never trusted for a count it cannot prove: a stale
answer can only read as more rest, never as an illegal run (H7).
"""

import datetime
from dataclasses import dataclass

from engine import STATUTORY_LIMITS


@dataclass(frozen=True)
class LastOff:
    as_of: datetime.date
    day: datetime.date | None


def streak_on(answer: LastOff, seam: datetime.date) -> int:
    cap = STATUTORY_LIMITS.max_consecutive_days
    if answer.day is None or answer.as_of > seam:
        return cap
    return max(0, min(cap, (seam - answer.day).days))


def is_current(answer: LastOff | None, seam: datetime.date) -> bool:
    return answer is not None and answer.as_of == seam


def seam_before(week_start: datetime.date) -> datetime.date:
    return week_start - datetime.timedelta(days=1)
