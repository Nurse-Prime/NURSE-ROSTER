"""Pre-solve capacity advice: what this team can staff without overtime.

The single source of truth for the sustainable-target rule (design doc
docs/superpowers/specs/2026-07-12-sustainable-target-guidance-design.md).
Advisory arithmetic only — a deliberately simple upper bound that ignores RN
mix and day alignment. Feasibility remains the solver's job; this module can
never make a week legal or infeasible by itself, and the web layer must never
re-derive these numbers.
"""

import datetime
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import Enum

from engine.config import FacilityConfig
from engine.model import DayOffRequest, LeaveEntry, Nurse, Rank

# Best achievable block-presences on a <=40h, rule-respecting week with w
# workable days, derived from 11f + 6h <= 40, f + h <= w, and no adjacent
# fulls (H9). Converges to the standard 2F+3H week (S2) at w = 5 — this IS
# the standard week, generalised to leave-shortened ones (design doc §3).
_PRESENCES_BY_WORKABLE_DAYS = {0: 0, 1: 2, 2: 3, 3: 5, 4: 6}
_STANDARD_PRESENCES = 7  # 2 fulls (2 blocks each) + 3 halves
_BLOCKS_PER_WEEK = 14
_DAYS_PER_WEEK = 7
# An extra presence beyond the sustainable supply is roughly a half->full
# upgrade (+5 paid hours). Validated against the live 2026-07-12 find:
# predicted 70h, observed 71h above standard.
_OVERTIME_HOURS_PER_EXTRA_PRESENCE = 5


class CapacityState(Enum):
    """How the configured target relates to this week's sustainable supply."""

    OK = "ok"  # target <= sustainable: standard weeks can meet demand
    ABOVE_SUSTAINABLE = "above_sustainable"  # floor <= sustainable < target
    BELOW_FLOOR = "below_floor"  # even the floor forces overtime


@dataclass(frozen=True)
class CapacityAdvice:
    """The numbers the guidance banner needs — all derived, none stored."""

    team_size: int  # floor nurses (SRN excluded, as in all coverage)
    supply: int  # achievable standard-week presences this week
    sustainable: int  # supply // 14 — per-block target without overtime
    target: int  # the configured demand, echoed for the banner
    floor: int  # the configured hard minimum (H4), echoed
    state: CapacityState
    deficit: int  # presences short of target demand (0 when OK)
    overtime_estimate: int  # ~ deficit x 5 paid hours across the team
    min_team: int  # smallest team sustaining the floor: 2 x floor


def advise_capacity(
    nurses: Sequence[Nurse],
    config: FacilityConfig,
    week_start: datetime.date | None = None,
    requests: Iterable[DayOffRequest] = (),
    leave: Iterable[LeaveEntry] = (),
) -> CapacityAdvice:
    """Advise on the target-vs-team fit for one week.

    ``week_start`` is only needed to clip off-day pins to the week; callers
    with no pins (the settings hint) may omit it for a team-only estimate.
    """
    off_by_nurse = _off_days_in_week(week_start, requests, leave)
    floor_nurses = [n for n in nurses if n.rank is not Rank.SRN]
    supply = sum(
        _presences(_DAYS_PER_WEEK - len(off_by_nurse.get(n.name, set())))
        for n in floor_nurses
    )
    sustainable = supply // _BLOCKS_PER_WEEK
    if config.coverage_target <= sustainable:
        state = CapacityState.OK
    elif config.coverage_floor <= sustainable:
        state = CapacityState.ABOVE_SUSTAINABLE
    else:
        state = CapacityState.BELOW_FLOOR
    deficit = max(0, config.coverage_target * _BLOCKS_PER_WEEK - supply)
    return CapacityAdvice(
        team_size=len(floor_nurses),
        supply=supply,
        sustainable=sustainable,
        target=config.coverage_target,
        floor=config.coverage_floor,
        state=state,
        deficit=deficit,
        overtime_estimate=deficit * _OVERTIME_HOURS_PER_EXTRA_PRESENCE,
        min_team=2 * config.coverage_floor,  # 7N >= 14 x floor
    )


def _presences(workable_days: int) -> int:
    return _PRESENCES_BY_WORKABLE_DAYS.get(workable_days, _STANDARD_PRESENCES)


def _off_days_in_week(
    week_start: datetime.date | None,
    requests: Iterable[DayOffRequest],
    leave: Iterable[LeaveEntry],
) -> dict[str, set[datetime.date]]:
    """Distinct pinned-off dates per nurse, clipped to the week; a request and
    a leave day on the same date count once."""
    requests = list(requests)
    leave = list(leave)
    if week_start is None:
        if requests or leave:
            raise ValueError("week_start is required when passing off-day pins")
        return {}
    week = {week_start + datetime.timedelta(days=i) for i in range(_DAYS_PER_WEEK)}
    off: dict[str, set[datetime.date]] = {}
    for request in requests:
        if request.date in week:
            off.setdefault(request.nurse_name, set()).add(request.date)
    for entry in leave:
        day = entry.start
        while day <= entry.end:
            if day in week:
                off.setdefault(entry.nurse_name, set()).add(day)
            day += datetime.timedelta(days=1)
    return off
