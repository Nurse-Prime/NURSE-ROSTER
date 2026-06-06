"""Soft constraints as penalty terms in the CP-SAT objective (spec §4–§5).

S4 is a no-op in v1 — all requests are hard D(r) pins enforced by H2, and there is
no separate soft-preference input type in the current data model.

Priority order (spec §5, strongest first):

    coverage (S1) ≫ weekly count 2F/3H/2R (S2) ≫ AM/PM balance (S10 + S11)
    ≫ rests-together (S5) + fulls-apart (S6)
    ≫ Am-after-rest (S7) + Pm-before-rest (S8) + Am-separator (S9) > fairness (S3)

Weights are tuned to preserve this ordering. S2 sits ABOVE the arrangement rules on
purpose: the engine must never improve an arrangement by distorting a nurse's weekly
count (e.g. 1 full + 4 half), which would be unfair. Count and arrangement almost never
truly conflict, so the engine delivers both; only a coverage shortfall bends a count.

AM/PM balance (S10 + S11) ranks above the other arrangement rules — it must override
the structural morning-bias of S7/S9 — but stays below S2: it only chooses Am vs Pm
among the half-days the count already fixes, so it never distorts the 2F/3H/2R total.
"""

from ortools.sat.python import cp_model

from engine.config import FacilityConfig
from engine.constraints import ShiftVars
from engine.model import NUM_DAYS, ShiftState

# LIMITATION (review #11): this is a single weighted sum, not a true lexicographic
# objective. The weights below are calibrated so the spec's "≫" priority holds at
# real Aranos scale (~18 nurses) — each tier dominates the realistic magnitude of
# the tiers beneath it. Because penalty mass grows with pool size, a much larger
# team could in principle let many small lower-tier penalties outweigh one
# higher-tier unit and invert the priority. A hierarchical solve (optimise tier 1,
# fix it, then tier 2, …) would make "≫" exact; that is a deferred milestone (see
# docs/review-findings.md). The ordering is validated on the Aranos golden week.

# Penalty weights — strongest first (see module docstring / spec §5).
_W_S1: int = 1000  # per staff deficit below coverage_target, per block per day
_W_S2: int = 200  # per unit deviation from the 2F/3H/2R weekly count, per nurse
_W_S10_GAP: int = 100  # per unit of morning/afternoon staff gap, per day
_W_S10_DIR: int = 50  # extra per unit the afternoon exceeds the morning, per day
_W_S11: int = 100  # per unit of a nurse's Am/Pm half-day imbalance beyond one
_W_S5: int = 60  # per rest-block beyond the first (rest days should sit together)
_W_S6: int = 60  # per adjacent pair of full shifts (fulls should be separated)
_W_S7: int = 10  # per worked day after rest that is not Am
_W_S8: int = 10  # per worked day before rest that is not Pm
_W_S9: int = 10  # per half-shift between two fulls that is Pm rather than Am
_W_S3: int = 2  # per day spread between max and min working days across nurses

# S2 ideal weekly count per nurse (spec §4 S2): 2 full + 3 half + 2 rest = 7 days.
_TARGET_FULL: int = 2
_TARGET_HALF: int = 3
_TARGET_REST: int = 2


def add_objective(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    num_nurses: int,
    config: FacilityConfig,
) -> None:
    """Add every soft-constraint penalty term and call model.minimize() (spec §4–§5)."""
    terms: list[cp_model.LinearExprT] = []

    terms += _s1_coverage_deficit(model, shift_vars, num_nurses, config)
    terms += _s2_pattern_deviation(model, shift_vars, num_nurses)
    terms += _s10_block_balance(model, shift_vars, num_nurses)
    terms += _s11_nurse_am_pm_spread(model, shift_vars, num_nurses)
    terms += _s5_rest_days_together(model, shift_vars, num_nurses)
    terms += _s6_fulls_separated(model, shift_vars, num_nurses)
    terms += _s7_am_after_rest(model, shift_vars, num_nurses)
    terms += _s8_pm_before_rest(model, shift_vars, num_nurses)
    terms += _s9_separator_is_am(model, shift_vars, num_nurses)
    terms += _s3_fairness_spread(model, shift_vars, num_nurses)
    # S4: no-op in v1 — all requests are hard H2 pins; no soft preference list yet.

    if terms:
        model.minimize(cp_model.LinearExpr.sum(terms))


def _s1_coverage_deficit(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    num_nurses: int,
    config: FacilityConfig,
) -> list[cp_model.LinearExprT]:
    """S1: penalise each unit of staff count below coverage_target per block per day."""
    terms: list[cp_model.LinearExprT] = []
    max_deficit = config.coverage_target  # upper bound: target staff, zero present

    block_states = [
        ("m", (ShiftState.AM, ShiftState.FULL)),
        ("a", (ShiftState.PM, ShiftState.FULL)),
    ]

    for d in range(NUM_DAYS):
        for label, states in block_states:
            staff_sum = cp_model.LinearExpr.sum(
                [shift_vars[n][d][s] for n in range(num_nurses) for s in states]
            )
            deficit = model.new_int_var(0, max_deficit, f"s1_def_d{d}_{label}")
            # Minimisation drives deficit to max(0, target - staff_sum). See spec S1.
            model.add(deficit >= config.coverage_target - staff_sum)
            terms.append(_W_S1 * deficit)

    return terms


def _s2_pattern_deviation(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    num_nurses: int,
) -> list[cp_model.LinearExprT]:
    """S2: penalise deviation from the 2-full / 3-half / 2-rest weekly count."""
    terms: list[cp_model.LinearExprT] = []

    for n in range(num_nurses):
        full_sum = cp_model.LinearExpr.sum(
            [shift_vars[n][d][ShiftState.FULL] for d in range(NUM_DAYS)]
        )
        half_sum = cp_model.LinearExpr.sum(
            [
                shift_vars[n][d][s]
                for d in range(NUM_DAYS)
                for s in (ShiftState.AM, ShiftState.PM)
            ]
        )
        rest_sum = cp_model.LinearExpr.sum(
            [shift_vars[n][d][ShiftState.REST] for d in range(NUM_DAYS)]
        )

        for expr, target, label in (
            (full_sum, _TARGET_FULL, "full"),
            (half_sum, _TARGET_HALF, "half"),
            (rest_sum, _TARGET_REST, "rest"),
        ):
            diff = model.new_int_var(-NUM_DAYS, NUM_DAYS, f"s2_diff_n{n}_{label}")
            abs_diff = model.new_int_var(0, NUM_DAYS, f"s2_abs_n{n}_{label}")
            model.add(diff == expr - target)
            model.add_abs_equality(abs_diff, diff)
            terms.append(_W_S2 * abs_diff)

    return terms


def _s10_block_balance(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    num_nurses: int,
) -> list[cp_model.LinearExprT]:
    """S10: balance morning vs afternoon staff each day (spec S10).

    Penalise the gap between the two blocks so they carry similar numbers, plus an
    extra penalty whenever the afternoon outnumbers the morning — mornings are
    busier, so a day may lean morning-heavy but never afternoon-heavy. Full shifts
    sit in both blocks and cancel out, so the gap is really the Am-vs-Pm half-day
    split: this never touches a nurse's weekly count (S2).
    """
    terms: list[cp_model.LinearExprT] = []

    for d in range(NUM_DAYS):
        morning = cp_model.LinearExpr.sum(
            [
                shift_vars[n][d][s]
                for n in range(num_nurses)
                for s in (ShiftState.AM, ShiftState.FULL)
            ]
        )
        afternoon = cp_model.LinearExpr.sum(
            [
                shift_vars[n][d][s]
                for n in range(num_nurses)
                for s in (ShiftState.PM, ShiftState.FULL)
            ]
        )

        diff = model.new_int_var(-num_nurses, num_nurses, f"s10_diff_d{d}")
        gap = model.new_int_var(0, num_nurses, f"s10_gap_d{d}")
        model.add(diff == morning - afternoon)
        model.add_abs_equality(gap, diff)
        terms.append(_W_S10_GAP * gap)

        # afternoon-excess = max(0, afternoon - morning); minimisation drives it there.
        aft_excess = model.new_int_var(0, num_nurses, f"s10_aft_d{d}")
        model.add(aft_excess >= afternoon - morning)
        terms.append(_W_S10_DIR * aft_excess)

    return terms


def _s11_nurse_am_pm_spread(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    num_nurses: int,
) -> list[cp_model.LinearExprT]:
    """S11: spread each nurse's half-days across morning and afternoon (spec S11).

    Penalise an Am/Pm half-day imbalance beyond one, so a 2:1 split (the best
    possible with three half-days) is free but an all-Am or all-Pm week is not.
    Counters the morning-bias of S7/S9.
    """
    terms: list[cp_model.LinearExprT] = []

    for n in range(num_nurses):
        am_sum = cp_model.LinearExpr.sum(
            [shift_vars[n][d][ShiftState.AM] for d in range(NUM_DAYS)]
        )
        pm_sum = cp_model.LinearExpr.sum(
            [shift_vars[n][d][ShiftState.PM] for d in range(NUM_DAYS)]
        )

        diff = model.new_int_var(-NUM_DAYS, NUM_DAYS, f"s11_diff_n{n}")
        imbalance = model.new_int_var(0, NUM_DAYS, f"s11_imb_n{n}")
        model.add(diff == am_sum - pm_sum)
        model.add_abs_equality(imbalance, diff)

        # One half-day of difference (a 2:1 split) is free; penalise beyond that.
        excess = model.new_int_var(0, NUM_DAYS, f"s11_excess_n{n}")
        model.add(excess >= imbalance - 1)
        terms.append(_W_S11 * excess)

    return terms


def _s5_rest_days_together(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    num_nurses: int,
) -> list[cp_model.LinearExprT]:
    """S5: penalise rest days split into more than one block (spec S5).

    A nurse's days off should sit together. A rest day whose previous day was worked
    starts a new block; penalise each block beyond the first. Strong, but below S2 —
    never worth distorting the weekly count to cluster rests.
    """
    terms: list[cp_model.LinearExprT] = []

    for n in range(num_nurses):
        # starts[d] = 1 when day d is a rest that begins a new block of rest days.
        starts: list[cp_model.LinearExprT] = [shift_vars[n][0][ShiftState.REST]]
        for d in range(1, NUM_DAYS):
            rest_d = shift_vars[n][d][ShiftState.REST]
            rest_prev = shift_vars[n][d - 1][ShiftState.REST]
            start = model.new_bool_var(f"s5_start_n{n}_d{d}")
            model.add(start >= rest_d - rest_prev)
            starts.append(start)

        extra = model.new_int_var(0, NUM_DAYS, f"s5_extra_n{n}")
        # Minimisation drives extra to max(0, number_of_rest_blocks - 1).
        model.add(extra >= cp_model.LinearExpr.sum(starts) - 1)
        terms.append(_W_S5 * extra)

    return terms


def _s6_fulls_separated(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    num_nurses: int,
) -> list[cp_model.LinearExprT]:
    """S6: penalise full shifts on adjacent days (spec S6).

    Two back-to-back 11h days are tiring; a half (or rest) should separate them.
    """
    terms: list[cp_model.LinearExprT] = []

    for n in range(num_nurses):
        for d in range(NUM_DAYS - 1):
            both = model.new_bool_var(f"s6_n{n}_d{d}")
            # both = 1 when day d and day d+1 are both full shifts.
            model.add(
                both
                >= shift_vars[n][d][ShiftState.FULL]
                + shift_vars[n][d + 1][ShiftState.FULL]
                - 1
            )
            terms.append(_W_S6 * both)

    return terms


def _s7_am_after_rest(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    num_nurses: int,
) -> list[cp_model.LinearExprT]:
    """S7: prefer an Am shift on the first worked day after a rest day (spec S7)."""
    terms: list[cp_model.LinearExprT] = []

    for n in range(num_nurses):
        for d in range(1, NUM_DAYS):
            bad = model.new_bool_var(f"s7_n{n}_d{d}")
            # Penalise working Pm or Full on the day after a rest day (Am is free).
            model.add(
                bad
                >= shift_vars[n][d - 1][ShiftState.REST]
                + shift_vars[n][d][ShiftState.PM]
                + shift_vars[n][d][ShiftState.FULL]
                - 1
            )
            terms.append(_W_S7 * bad)

    return terms


def _s8_pm_before_rest(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    num_nurses: int,
) -> list[cp_model.LinearExprT]:
    """S8: prefer a Pm shift on the last worked day before a rest day (spec S8)."""
    terms: list[cp_model.LinearExprT] = []

    for n in range(num_nurses):
        for d in range(NUM_DAYS - 1):
            bad = model.new_bool_var(f"s8_n{n}_d{d}")
            # Penalise working Am or Full on the day before a rest day (Pm is free).
            model.add(
                bad
                >= shift_vars[n][d + 1][ShiftState.REST]
                + shift_vars[n][d][ShiftState.AM]
                + shift_vars[n][d][ShiftState.FULL]
                - 1
            )
            terms.append(_W_S8 * bad)

    return terms


def _s9_separator_is_am(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    num_nurses: int,
) -> list[cp_model.LinearExprT]:
    """S9: when a half shift separates two full shifts, prefer it be Am (spec S9)."""
    terms: list[cp_model.LinearExprT] = []

    for n in range(num_nurses):
        for d in range(1, NUM_DAYS - 1):
            bad = model.new_bool_var(f"s9_n{n}_d{d}")
            # Penalise full, Pm, full — the separating half is a Pm (Am is free).
            model.add(
                bad
                >= shift_vars[n][d - 1][ShiftState.FULL]
                + shift_vars[n][d][ShiftState.PM]
                + shift_vars[n][d + 1][ShiftState.FULL]
                - 2
            )
            terms.append(_W_S9 * bad)

    return terms


def _s3_fairness_spread(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    num_nurses: int,
) -> list[cp_model.LinearExprT]:
    """S3: penalise workload spread (max - min working days) across nurses."""
    if num_nurses < 2:
        return []  # nothing to balance with a single decision-variable nurse

    # Create a concrete IntVar for each nurse's working-day count so that
    # add_max_equality / add_min_equality receive plain IntVars (not LinearExprs).
    wd_vars: list[cp_model.IntVar] = []
    for n in range(num_nurses):
        wd = model.new_int_var(0, NUM_DAYS, f"s3_wd_n{n}")
        model.add(
            wd
            == cp_model.LinearExpr.sum(
                [
                    shift_vars[n][d][s]
                    for d in range(NUM_DAYS)
                    for s in (ShiftState.AM, ShiftState.PM, ShiftState.FULL)
                ]
            )
        )
        wd_vars.append(wd)

    max_days = model.new_int_var(0, NUM_DAYS, "s3_max_days")
    min_days = model.new_int_var(0, NUM_DAYS, "s3_min_days")
    spread = model.new_int_var(0, NUM_DAYS, "s3_spread")

    model.add_max_equality(max_days, wd_vars)
    model.add_min_equality(min_days, wd_vars)
    model.add(spread == max_days - min_days)

    return [_W_S3 * spread]
