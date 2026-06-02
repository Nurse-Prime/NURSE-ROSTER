"""Soft constraints S1–S4 as penalty terms in the CP-SAT objective.

S4 is a no-op in v1 — all requests are hard D(r) pins enforced by H2, and there
is no separate soft-preference input type in the current data model.

Priority order from spec §5: S1 (understaffing) ≫ S2 (pattern) > S3 (fairness).
Weights are tuned to preserve this ordering even at worst-case penalty values.
"""

from ortools.sat.python import cp_model

from engine.config import FacilityConfig
from engine.constraints import ShiftVars
from engine.model import NUM_DAYS, ShiftState

# Penalty weights — express spec §5 priority: understaffing ≫ pattern > fairness.
# Max S1 ≈ 1 400, max S2 ≈ 500, max S3 ≈ 35; ordering is preserved.
_W_S1: int = 100  # per staff deficit below coverage_target, per block per day
_W_S2: int = 10  # per unit deviation from the ideal pattern, per nurse per week
_W_S3: int = 5  # per day spread between max and min working days across nurses

# S2 ideal weekly pattern per nurse (spec §4 S2): 2 full + 3 half + 2 rest = 7 days
_TARGET_FULL: int = 2
_TARGET_HALF: int = 3
_TARGET_REST: int = 2


def add_objective(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    num_nurses: int,
    config: FacilityConfig,
) -> None:
    """Add S1–S4 penalty terms and call model.minimize(). See spec §4–§5."""
    terms: list[cp_model.LinearExprT] = []

    terms += _s1_coverage_deficit(model, shift_vars, num_nurses, config)
    terms += _s2_pattern_deviation(model, shift_vars, num_nurses)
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
    """S2: penalise deviation from the 2-full / 3-half / 2-rest weekly pattern."""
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
