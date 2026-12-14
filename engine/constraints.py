"""Hard constraint implementations (H1–H10) for the CP-SAT model.

One function per constraint, mutating the model in place. H3, H4, H8 and H9
return the indicator variables of their exemptions for the solver's phase A
(spec §5). Constraint ids reference the engine spec §3, the rule source.
"""

import datetime

from ortools.sat.python import cp_model

from engine.config import LegalLimits
from engine.model import NUM_DAYS, DayOffRequest, LeaveEntry, Nurse, Rank, ShiftState
from engine.pins import pinned_cells

# The four states the solver chooses among for each (nurse, day).
# REST_REQUESTED and LEAVE are not decisions — they are enforced by H2 (forcing REST),
# then translated back in the output extraction step.
SCHED_STATES: tuple[ShiftState, ...] = (
    ShiftState.AM,
    ShiftState.PM,
    ShiftState.FULL,
    ShiftState.REST,
)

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
    pins = pinned_cells(requests, leave, nurses, week_start)

    # Force all working states to 0 on every pinned cell; H1 then forces REST = 1.
    working = (ShiftState.AM, ShiftState.PM, ShiftState.FULL)
    for name, day_idx in pins.all:
        n_idx = nurse_index[name]
        for state in working:
            model.add(shift_vars[n_idx][day_idx][state] == 0)


def add_h3(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    nurses: list[Nurse],
    *,
    allow_short: bool = False,
) -> list[cp_model.IntVar]:
    """H3: at least one RN per block; relaxed only by the standing declaration.

    Relaxed (decision 027): each block gets an ``rn_less`` indicator that must
    be 1 when no RN covers it; the solver minimises and locks the count
    (spec §5), so an RN-less block exists only when forced. Warnings read the
    grid, never these vars. Returns the indicators, empty when hard.
    """
    rn_indices = [i for i, n in enumerate(nurses) if n.rank == Rank.RN]
    rn_less: list[cp_model.IntVar] = []
    for d in range(NUM_DAYS):
        for states in (
            (ShiftState.AM, ShiftState.FULL),
            (ShiftState.PM, ShiftState.FULL),
        ):
            presence = sum(shift_vars[n][d][s] for n in rn_indices for s in states)
            if allow_short:
                slack = model.new_bool_var(f"rn_less_d{d}_{states[0].value}")
                model.add(presence + slack >= 1)
                rn_less.append(slack)
            else:
                model.add(presence >= 1)
    return rn_less


def add_h4(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    nurses: list[Nurse],
    limits: LegalLimits,
    *,
    allow_short: bool = False,
) -> list[cp_model.IntVar]:
    """H4: >= coverage_floor staff per block, relaxed only by the declaration.

    Relaxed (decision 027): a per-block shortfall in [0, floor-1], minimised
    and locked by the solver. The remnant of one staff per block never bends
    (F2): a ward open 07:00–19:00 is never scheduled empty. Returns the
    shortfalls, empty when hard.
    """
    num_nurses = len(nurses)
    shortfalls: list[cp_model.IntVar] = []
    for d in range(NUM_DAYS):
        for states in (
            (ShiftState.AM, ShiftState.FULL),
            (ShiftState.PM, ShiftState.FULL),
        ):
            presence = sum(
                shift_vars[n][d][s] for n in range(num_nurses) for s in states
            )
            if allow_short:
                slack = model.new_int_var(
                    0, limits.coverage_floor - 1, f"short_d{d}_{states[0].value}"
                )
                model.add(presence + slack >= limits.coverage_floor)
                model.add(presence >= 1)  # F2: the absolute floor
                shortfalls.append(slack)
            else:
                model.add(presence >= limits.coverage_floor)
    return shortfalls


def add_h5(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    nurses: list[Nurse],
    limits: LegalLimits,
) -> None:
    """H5: paid hours <= limits.weekly_hours_cap per nurse per week."""
    for n in range(len(nurses)):
        model.add(
            sum(
                s.paid_hours * shift_vars[n][d][s]
                for d in range(NUM_DAYS)
                for s in (ShiftState.AM, ShiftState.PM, ShiftState.FULL)
            )
            <= limits.weekly_hours_cap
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
    limits: LegalLimits,
    *,
    handover: bool = False,
) -> list[cp_model.IntVar]:
    """H7: no more than limits.max_consecutive_days consecutive working days.

    Checked across the week seam via carry_over (spec H7). The augmented sequence
    is [1]*streak + [week_day_0 .. week_day_6]. Every window of length
    max_consecutive_days+1 must sum to <= max_consecutive_days (at least one rest).

    On a handover week (a unit's first roster, decision 040) the seam windows
    are dropped and each worked day of the carried-in run beyond the limit gets
    an "inherited-overrun" indicator, returned for the solver to minimise;
    windows wholly inside the week stay hard. Otherwise returns ``[]``.
    """
    max_consec = limits.max_consecutive_days
    window = max_consec + 1  # a window of this length must contain at least one rest
    overruns: list[cp_model.IntVar] = []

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
            if handover and fixed > 0:
                continue  # a seam window: the overrun indicators below count it

            week_terms = [is_working[d] for d in range(week_start_pos, week_end_pos)]
            model.add(sum(week_terms) <= max_consec - fixed)

        # Handover (decision 040): a carried-in run may continue, counted and
        # minimised; in-week windows stay hard.
        if handover and streak > 0:
            for d in range(NUM_DAYS):
                if streak + d + 1 <= max_consec:
                    continue
                lead = model.new_bool_var(f"overrun_n{n_idx}_d{d}")
                for k in range(d + 1):
                    model.add(lead <= is_working[k])
                model.add(lead >= sum(is_working[: d + 1]) - d)
                overruns.append(lead)

    return overruns


def add_h8(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    nurses: list[Nurse],
    requests: list[DayOffRequest],
    leave: list[LeaveEntry],
    week_start: datetime.date,
) -> list[cp_model.IntVar]:
    """H8: each nurse's off days form one consecutive block; split only when forced.

    Every off day is the REST state in the model (H2 forces it on pinned
    cells), so the rule caps the number of REST-blocks at the number her own
    pins already form, or one: the engine never opens a split, hers stand.
    Forced-split exemption (decision 027): a per-nurse split variable widens
    the cap; phase A minimises total splits above RN pairs and locks the
    optimum, so an extra off-block exists only when no legal arrangement
    avoids it. One rest day still gives the legal 36 continuous hours (H7).
    """
    pins = pinned_cells(requests, leave, nurses, week_start)

    split_vars: list[cp_model.IntVar] = []
    for n_idx, nurse in enumerate(nurses):
        # Number of blocks the nurse's own pinned days form (a compile-time
        # constant): count pinned days whose previous day is not pinned.
        pinned_days = {d for (name, d) in pins.all if name == nurse.name}
        pin_blocks = sum(1 for d in pinned_days if d - 1 not in pinned_days)
        allowance = max(1, pin_blocks)

        # starts[d] = 1 when day d is a rest that begins a new block. Only a
        # lower bound is needed: a real transition forces the bool to 1, and a
        # spurious 1 could only ever tighten the cap; minimization and the
        # phase-B bound drive spurious 1s to 0 (same trick as H9's pairs).
        starts: list[cp_model.LinearExprT] = [shift_vars[n_idx][0][ShiftState.REST]]
        for d in range(1, NUM_DAYS):
            start = model.new_bool_var(f"h8_start_n{n_idx}_d{d}")
            model.add(
                start
                >= shift_vars[n_idx][d][ShiftState.REST]
                - shift_vars[n_idx][d - 1][ShiftState.REST]
            )
            starts.append(start)

        split = model.new_int_var(0, NUM_DAYS, f"h8_split_n{n_idx}")
        model.add(cp_model.LinearExpr.sum(starts) <= allowance + split)
        split_vars.append(split)
    return split_vars


def add_h9(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    nurses: list[Nurse],
    prev_saturday_full: dict[str, bool],
) -> list[cp_model.IntVar]:
    """H9: no 7-7 on adjacent days; absolute for ENs, minimised for RNs.

    Adjacency is our comfort rule, not law (19:00 to 07:00 is the 12h H6
    rest). Under hard H10 a 2-RN ward has no legal week without RN pairs, so
    RN pairs are indicators phase A minimises and locks (decision 026); every
    realised pair is warned. A stored Saturday full followed by a Sunday full
    is the seam pair. Returns the RN pair variables.
    """
    pair_vars: list[cp_model.IntVar] = []
    for n_idx, nurse in enumerate(nurses):
        if nurse.rank is not Rank.RN:
            if prev_saturday_full.get(nurse.name, False):
                model.add(shift_vars[n_idx][0][ShiftState.FULL] == 0)
            for d in range(NUM_DAYS - 1):
                model.add(
                    shift_vars[n_idx][d][ShiftState.FULL]
                    + shift_vars[n_idx][d + 1][ShiftState.FULL]
                    <= 1
                )
            continue
        if prev_saturday_full.get(nurse.name, False):
            # Sunday full after a stored Saturday full IS the seam pair.
            pair_vars.append(shift_vars[n_idx][0][ShiftState.FULL])
        for d in range(NUM_DAYS - 1):
            pair = model.new_bool_var(f"h9_pair_n{n_idx}_d{d}")
            # Lower bound only (same trick as H8's block-starts): minimization
            # and the phase-B bound drive spurious 1s to 0.
            model.add(
                pair
                >= shift_vars[n_idx][d][ShiftState.FULL]
                + shift_vars[n_idx][d + 1][ShiftState.FULL]
                - 1
            )
            pair_vars.append(pair)
    return pair_vars


# H10 exact weekly counts by workable days: (fulls, halves). Derived from
# 11f + 6h <= 40 and f + h <= min(workable, 5) at maximum presence (spec H10).
H10_COUNTS_BY_WORKABLE_DAYS: dict[int, tuple[int, int]] = {
    0: (0, 0),
    1: (1, 0),
    2: (1, 1),
    3: (2, 1),
    4: (2, 2),
    5: (2, 3),
    6: (2, 3),
    7: (2, 3),
}


def legal_workdays(pinned_days: set[int], streak: int, max_consecutive: int) -> int:
    """The most days a nurse can work this week without breaking H7.

    Her pinned days are off; the run she carried in counts at the seam, read
    strictly even on a handover week (decision 041). Seven days, so every
    arrangement is checked outright.
    """
    free = [d for d in range(NUM_DAYS) if d not in pinned_days]
    best = 0
    for mask in range(1 << len(free)):
        worked = {free[i] for i in range(len(free)) if mask >> i & 1}
        if len(worked) > best and _within_limit(worked, streak, max_consecutive):
            best = len(worked)
    return best


def _within_limit(worked: set[int], streak: int, max_consecutive: int) -> bool:
    """True when no run, counting the carried-in one, exceeds the limit."""
    run = streak
    for d in range(NUM_DAYS):
        run = run + 1 if d in worked else 0
        if run > max_consecutive:
            return False
    return True


def workable_days(pinned_days: set[int], streak: int, limits: LegalLimits) -> int:
    """The row of the H10 table a nurse's week uses (spec H10, decision 041).

    7 minus her pins, or fewer when those pins and her carried-in run leave
    fewer days she can legally work: the 6-day limit shortens a week the way a
    requested day off does.
    """
    return min(
        NUM_DAYS - len(pinned_days),
        legal_workdays(pinned_days, streak, limits.max_consecutive_days),
    )


def add_h10(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    nurses: list[Nurse],
    requests: list[DayOffRequest],
    leave: list[LeaveEntry],
    week_start: datetime.date,
    carry_over: dict[str, int],
    limits: LegalLimits,
) -> None:
    """H10: each nurse works exactly the standard week her workable days allow.

    2F + 3H (40h) on a free week, pro-rated by the table above when pins,
    leave, or the 6-day limit on her carried-in run shorten it. Hard because
    extra hours at an MoHSS facility are unpaid (decision 026): the engine
    never trades a standard count against coverage,
    and understaffing is refused instead (capacity precheck, solver diagnosis).
    """
    pins = pinned_cells(requests, leave, nurses, week_start)
    for n_idx, nurse in enumerate(nurses):
        pinned_days = {d for (name, d) in pins.all if name == nurse.name}
        workable = workable_days(pinned_days, carry_over.get(nurse.name, 0), limits)
        fulls, halves = H10_COUNTS_BY_WORKABLE_DAYS[workable]
        model.add(
            sum(shift_vars[n_idx][d][ShiftState.FULL] for d in range(NUM_DAYS)) == fulls
        )
        model.add(
            sum(
                shift_vars[n_idx][d][s]
                for d in range(NUM_DAYS)
                for s in (ShiftState.AM, ShiftState.PM)
            )
            == halves
        )
