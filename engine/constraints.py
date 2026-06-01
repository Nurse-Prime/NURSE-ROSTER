"""Hard constraint implementations (H1–H7) for the CP-SAT model.

One function per constraint. Each mutates the model in place; all return None.
Constraint IDs reference engine-spec.md §3 — the authoritative rule source.
"""

import datetime

from ortools.sat.python import cp_model

from engine.config import FacilityConfig
from engine.model import DayOffRequest, LeaveEntry, Nurse, Rank, ShiftState

# The four states the solver chooses among for each (nurse, day).
# REST_REQUESTED and LEAVE are not decisions — they are enforced by H2 (forcing REST),
# then translated back in the output extraction step.
SCHED_STATES: tuple[ShiftState, ...] = (
    ShiftState.AM,
    ShiftState.PM,
    ShiftState.FULL,
    ShiftState.REST,
)

NUM_DAYS: int = 7  # Sunday (index 0) … Saturday (index 6)

# Type alias: shift_vars[nurse_idx][day_idx][ShiftState] = BoolVar (domain {0,1})
ShiftVars = list[list[dict[ShiftState, cp_model.IntVar]]]


def add_h1(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    num_nurses: int,
) -> None:
    """H1: exactly one state per (nurse, day)."""
    for n in range(num_nurses):
        for d in range(NUM_DAYS):
            model.add_exactly_one(list(shift_vars[n][d].values()))


def add_h2(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    nurses: list[Nurse],
    requests: list[DayOffRequest],
    leave: list[LeaveEntry],
    week_start: datetime.date,
) -> None:
    """H2: D(r) pins and leave days cannot have any working shift assigned."""
    nurse_index: dict[str, int] = {n.name: i for i, n in enumerate(nurses)}
    pinned: set[tuple[int, int]] = set()

    for req in requests:
        if req.nurse_name not in nurse_index:
            continue
        day_idx = (req.date - week_start).days
        if 0 <= day_idx < NUM_DAYS:
            pinned.add((nurse_index[req.nurse_name], day_idx))

    for entry in leave:
        if entry.nurse_name not in nurse_index:
            continue
        d = entry.start
        while d <= entry.end:
            day_idx = (d - week_start).days
            if 0 <= day_idx < NUM_DAYS:
                pinned.add((nurse_index[entry.nurse_name], day_idx))
            d += datetime.timedelta(days=1)

    # Force all working states to 0; H1 then forces REST = 1 automatically.
    working = (ShiftState.AM, ShiftState.PM, ShiftState.FULL)
    for n_idx, day_idx in pinned:
        for state in working:
            model.add(shift_vars[n_idx][day_idx][state] == 0)


def add_h3(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    nurses: list[Nurse],
) -> None:
    """H3: at least 1 RN present in every block, every day (spec H3).

    ENs cannot administer certain drugs; an RN must be on the floor at all times.
    The SRN's 4-7 shift is excluded from coverage — she is not in shift_vars.
    """
    rn_indices = [i for i, n in enumerate(nurses) if n.rank == Rank.RN]

    for d in range(NUM_DAYS):
        model.add(
            sum(
                shift_vars[n][d][s]
                for n in rn_indices
                for s in (ShiftState.AM, ShiftState.FULL)
            )
            >= 1
        )
        model.add(
            sum(
                shift_vars[n][d][s]
                for n in rn_indices
                for s in (ShiftState.PM, ShiftState.FULL)
            )
            >= 1
        )


def add_h4(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    nurses: list[Nurse],
    config: FacilityConfig,
) -> None:
    """H4: at least config.coverage_floor staff per block, every day."""
    num_nurses = len(nurses)
    for d in range(NUM_DAYS):
        model.add(
            sum(
                shift_vars[n][d][s]
                for n in range(num_nurses)
                for s in (ShiftState.AM, ShiftState.FULL)
            )
            >= config.coverage_floor
        )
        model.add(
            sum(
                shift_vars[n][d][s]
                for n in range(num_nurses)
                for s in (ShiftState.PM, ShiftState.FULL)
            )
            >= config.coverage_floor
        )


def add_h5(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    nurses: list[Nurse],
    config: FacilityConfig,
) -> None:
    """H5: paid hours <= config.weekly_hours_cap per nurse per week."""
    for n in range(len(nurses)):
        model.add(
            sum(
                s.paid_hours * shift_vars[n][d][s]
                for d in range(NUM_DAYS)
                for s in (ShiftState.AM, ShiftState.PM, ShiftState.FULL)
            )
            <= config.weekly_hours_cap
        )


def add_h6() -> None:
    """H6: 12h rest between shifts — non-binding in day-shift-only scheduling.

    Latest shift end is 19:00, earliest next start is 07:00 = exactly 12h gap.
    This constraint bites only in v2 (night shifts). Listed for completeness (spec H6).
    """


def add_h7(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    nurses: list[Nurse],
    carry_over: dict[str, int],
    config: FacilityConfig,
) -> None:
    """H7: no more than config.max_consecutive_days consecutive working days.

    Checked across the week seam via carry_over (spec H7). The augmented sequence
    is [1]*streak + [week_day_0 .. week_day_6]. Every window of length
    max_consecutive_days+1 must sum to <= max_consecutive_days (at least one rest).
    """
    max_consec = config.max_consecutive_days
    window = max_consec + 1  # a window of this length must contain at least one rest

    for n_idx, nurse in enumerate(nurses):
        streak = carry_over.get(nurse.name, 0)

        # is_working[d] = 1 iff the nurse is on a working shift on day d
        is_working = [
            sum(
                shift_vars[n_idx][d][s]
                for s in (ShiftState.AM, ShiftState.PM, ShiftState.FULL)
            )
            for d in range(NUM_DAYS)
        ]

        # Walk every window of length `window` that overlaps with the current week
        total_len = streak + NUM_DAYS
        for start in range(total_len - window + 1):
            end = start + window

            # Carry-over days in this window are all fixed "working" (= 1 each)
            fixed = max(0, min(streak, end) - max(0, start))

            # Week-day indices that fall inside this window
            week_start_pos = max(0, start - streak)
            week_end_pos = min(NUM_DAYS, end - streak)

            if week_end_pos <= week_start_pos:
                continue  # window lies entirely in carry-over — trivially satisfied

            week_terms = [is_working[d] for d in range(week_start_pos, week_end_pos)]
            model.add(sum(week_terms) <= max_consec - fixed)
