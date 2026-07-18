"""Hard constraint implementations (H1–H10) for the CP-SAT model.

One function per constraint. Each mutates the model in place and returns None,
except add_h9 which returns its RN adjacent-full pair indicator vars for the
solver's phase-A objective (spec H9 amendment, 2026-07-14).
Constraint IDs reference docs/nurse-roster-engine-v1-spec_2.md §3 — the rule source.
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
    """H3: >= 1 RN per block — hard, unless the facility's standing
    short-staffed declaration relaxes it (ruling D2, 2026-07-17).

    Relaxed: each block gets an rn_less indicator that MUST be 1 when no RN
    covers the block (sum + indicator >= 1); the solver tiers minimise and
    lock the count (spec §5), so an RN-less block exists only when forced.
    Warnings read the grid, never these vars.  Returns the indicators
    (empty when hard) for the solver's structural tier.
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
    """H4: >= coverage_floor staff per block — hard, unless declared
    short-staffed (ruling D3).  Relaxed: per-block shortfall in
    [0, floor-1], minimised and locked by the solver tier; the absolute
    remnant >= 1 staff per block NEVER bends (flag F2 — a ward open
    07:00-19:00 is never scheduled empty). Returns shortfalls ([] when hard).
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
) -> None:
    """H7: no more than limits.max_consecutive_days consecutive working days.

    Checked across the week seam via carry_over (spec H7). The augmented sequence
    is [1]*streak + [week_day_0 .. week_day_6]. Every window of length
    max_consecutive_days+1 must sum to <= max_consecutive_days (at least one rest).
    """
    max_consec = limits.max_consecutive_days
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


def add_h8(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    nurses: list[Nurse],
    requests: list[DayOffRequest],
    leave: list[LeaveEntry],
    week_start: datetime.date,
) -> list[cp_model.IntVar]:
    """H8: each nurse's off days form one consecutive block — split only when forced.

    In the model every off day IS the REST state (H2 forces REST on D(r)/leave
    cells; the requested/leave distinction is re-applied at extraction), so the
    rule is a cap on the number of REST-blocks. The cap honours the nurse's own
    pins: the engine may never create MORE off-blocks than her D(r)+leave days
    already form (her split request stands; the engine adds no new split). With
    no pins the cap is one block.

    Forced-split exemption (design 2026-07-17, ruling D1): each nurse carries a
    split IntVar that widens her cap, and the solver's phase A minimizes total
    splits lexicographically above RN adjacent-full pairs, locking the optimum
    as a phase-B bound — so an extra off-block exists only when the week has no
    legal arrangement without it, no matter when a slow host stops the search
    (the same decay-proofing as H9's forced-pairs exemption). One rest day
    still gives the legal 36 continuous hours (spec H7): a split bends our
    comfort rule, never the Labour Act.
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
    """H9: no 7-7 on adjacent days — absolute for ENs, minimized for RNs.

    The adjacency ban is our comfort rule, not the Labour Act (19:00 -> 07:00
    is exactly the 12h legal rest). Under hard H10 a 2-RN ward has no legal
    week without RN pairs: covering the other RN's consecutive rest days takes
    two adjacent fulls. Ruling 2026-07-14 (spec H9 amendment): EN pairs stay
    hard-banned; RN pairs become indicator variables that phase A minimizes to
    their forced minimum — provably 0 whenever RN supply has slack — and every
    realized pair is warned on the roster. The seam case (stored previous
    Saturday full, this Sunday full) counts as a pair the same way. Returns
    the RN pair vars for the solver's phase A objective.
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


# H10 exact weekly counts by workable days (spec H10, promoted from soft S2 on
# 2026-07-14). Derived from 11f + 6h <= 40 and f + h <= min(workable, 5) at
# maximum presence — the same table engine/capacity.py used as advice before
# the promotion. (fulls, halves) per workable-day count.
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


def add_h10(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    nurses: list[Nurse],
    requests: list[DayOffRequest],
    leave: list[LeaveEntry],
    week_start: datetime.date,
) -> None:
    """H10: each nurse works exactly the standard week her workable days allow.

    2F + 3H (40h) on a free week, pro-rated by the table above when D(r) pins
    or leave shorten it. Hard on purpose: extra hours at an MoHSS facility are
    unpaid, so the engine may never trade anyone's standard count against
    coverage (spec H10; design doc 2026-07-14). Understaffing surfaces as an
    honest refusal instead (engine/capacity.py precheck + solver diagnosis).
    """
    pins = pinned_cells(requests, leave, nurses, week_start)
    for n_idx, nurse in enumerate(nurses):
        pinned_days = {d for (name, d) in pins.all if name == nurse.name}
        fulls, halves = H10_COUNTS_BY_WORKABLE_DAYS[NUM_DAYS - len(pinned_days)]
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
