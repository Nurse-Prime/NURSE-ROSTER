"""The weekend-off block (spec S17), in one place.

A weekend off is four consecutive days off across the week seam: Fri+Sat at
the end of one week and Sun+Mon at the start of the next, off for any reason
(engine rest, D(r), leave). The history, the overdue facts and the month view
all ask this same question.
"""

from collections.abc import Sequence

from engine.model import ShiftState

_FRIDAY, _SATURDAY, _SUNDAY, _MONDAY = 5, 6, 0, 1


def completes_weekend_off(
    earlier: Sequence[ShiftState], later: Sequence[ShiftState]
) -> bool:
    """True when ``earlier`` ends Fri+Sat off and ``later`` starts Sun+Mon off.

    The caller checks the two weeks are consecutive (seven days apart): a
    block never spans a missing week.
    """
    return not (
        earlier[_FRIDAY].is_working
        or earlier[_SATURDAY].is_working
        or later[_SUNDAY].is_working
        or later[_MONDAY].is_working
    )
