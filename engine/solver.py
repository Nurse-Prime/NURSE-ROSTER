"""Orchestrator: builds the CP-SAT model, applies constraints, and runs the solver.

solve_week() is the only public entry point. It returns either a RosterOutput
(a provably legal roster) or an InfeasibleResult (never a silently broken roster).
"""

import datetime
import os
from dataclasses import dataclass

from ortools.sat.python import cp_model
from ortools.sat.python.cp_model_helper import CpSolverStatus

from engine import objective
from engine.capacity import precheck_week
from engine.config import LegalLimits
from engine.constraints import (
    SCHED_STATES,
    ShiftVars,
    add_h1,
    add_h2,
    add_h3,
    add_h4,
    add_h5,
    add_h6,
    add_h7,
    add_h8,
    add_h9,
    add_h10,
)
from engine.model import (
    NUM_DAYS,
    DayOffRequest,
    InfeasibleResult,
    LeaveEntry,
    Nurse,
    Rank,
    RosterInput,
    RosterOutput,
    ShiftState,
    SolveStats,
)
from engine.pins import pinned_cells
from engine.validation import validate_input
from engine.warnings import coverage_summary, generate_warnings

_SOLVER_TIME_LIMIT_SECONDS = 30.0

# Each phase-A tier's share of the whole budget (decision 021). The pairs tier
# measured ~0.1s single-worker at real ward size, so half is generous
# headroom; the split tier proves 0 almost instantly on any week staffable
# without splits, and the two declared tiers behave the same — their quarter
# slices exist only so a pathological model can never eat the later tiers'
# time. The ledger (:class:`_Budget`) caps every slice by what is still left,
# so the declared tiers' shares (1.25 of the limit, summed) can no longer
# overrun the contract the way the hand-written sequence did.
_SPLITS_FRACTION = 0.25
_PAIRS_FRACTION = 0.5
_DECLARED_TIER_FRACTION = 0.25

# Phase B always gets at least this much, so a phase A that somehow ate the
# whole budget still leaves the warm start a chance to be accepted.
_PHASE_B_MIN_SECONDS = 1.0

# Set by the test suite only: budgets become CP-SAT deterministic time on a
# fixed worker count, so a test gets the same search on any machine (see
# docs/decisions/014-tests-solve-on-deterministic-time.md).
_DETERMINISTIC_ENV = "ROSTER_SOLVER_DETERMINISTIC"
_DETERMINISTIC_WORKERS = 8


class SolverTimedOut(RuntimeError):
    """Raised when the solver hits its time limit with no roster and no proof of none.

    A timeout is NOT a proof of infeasibility — the week may be solvable. Keeping it
    distinct from InfeasibleResult means the engine never tells a nurse a week is
    impossible when it merely ran out of time (the core trust guarantee).
    """


def solve_week(
    roster_input: RosterInput,
    *,
    time_limit_s: float = _SOLVER_TIME_LIMIT_SECONDS,
    num_workers: int | None = None,
) -> RosterOutput | InfeasibleResult:
    """Generate a legal weekly roster, or report why the week cannot be staffed.

    Returns RosterOutput if a valid roster exists, InfeasibleResult otherwise.
    Never returns a roster that violates any hard constraint.

    ``time_limit_s`` bounds total solve wall-clock; ``num_workers`` caps CP-SAT's
    parallelism (None = library default). Real callers use the defaults — the
    overrides exist so tests can starve the solver and prove quality holds.
    """
    validate_input(roster_input)

    # Refuse a provably-impossible week before CP-SAT ever runs (design §6) —
    # necessary-condition arithmetic that's cheap, instant, and gives the
    # in-charge an escalation-ready message instead of a wasted solve.
    refusal = precheck_week(
        roster_input.nurses,
        roster_input.limits.coverage_floor,
        roster_input.week_start,
        roster_input.requests,
        roster_input.leave,
        allow_short_staffed=roster_input.allow_short_staffed,
    )
    if refusal is not None:
        return refusal

    # Separate the SRN (pre-set schedule, not a decision variable) from floor nurses
    srn = next((n for n in roster_input.nurses if n.rank == Rank.SRN), None)
    nurses = [n for n in roster_input.nurses if n.rank != Rank.SRN]

    model = cp_model.CpModel()
    shift_vars = _make_vars(model, nurses)

    add_h1(model, shift_vars, len(nurses))
    add_h2(
        model,
        shift_vars,
        nurses,
        roster_input.requests,
        roster_input.leave,
        roster_input.week_start,
    )
    rn_less = add_h3(
        model, shift_vars, nurses, allow_short=roster_input.allow_short_staffed
    )
    shortfalls = add_h4(
        model,
        shift_vars,
        nurses,
        roster_input.limits,
        allow_short=roster_input.allow_short_staffed,
    )
    add_h5(model, shift_vars, nurses, roster_input.limits)
    add_h6()
    add_h7(
        model, shift_vars, nurses, roster_input.history.carry_over, roster_input.limits
    )
    splits = add_h8(
        model,
        shift_vars,
        nurses,
        roster_input.requests,
        roster_input.leave,
        roster_input.week_start,
    )
    rn_pairs = add_h9(
        model, shift_vars, nurses, roster_input.history.prev_saturday_full
    )
    add_h10(
        model,
        shift_vars,
        nurses,
        roster_input.requests,
        roster_input.leave,
        roster_input.week_start,
    )

    # Two-phase lexicographic solve (spec §5): phase A minimises the
    # structural exemptions alone — forced rest splits above forced RN
    # adjacent-full pairs (design 2026-07-17, F1) — phase B locks both in and
    # polishes the arrangement. Structural, not weighted, so "only when
    # forced" holds no matter when a slow host stops the search — the same
    # decay-proofing that hardened H8/H9 and split S1+S2 before it.
    #
    # The S17(ii) completion indicators are built first so phase A can tie-break on
    # them and phase B can weight the very same expressions (regression fix
    # 2026-09-09, design 2026-09-09-rotation-fairness-design.md §4). Empty on
    # any week where no due nurse is teed up — most weeks — so the tie-break
    # below then adds nothing at all.
    completion_misses = objective.s17_completion_misses(
        model,
        shift_vars,
        nurses,
        roster_input.history.prev_weekend_rest,
        roster_input.history.weekend_off_history,
    )
    arrangement = objective.arrangement_terms(
        model,
        shift_vars,
        nurses,
        roster_input.history.sunday_history,
        roster_input.history.prev_weekend_rest,
        roster_input.history.weekend_off_history,
        completion_misses,
    )
    splits_expr = cp_model.LinearExpr.sum(splits)
    pairs_expr = cp_model.LinearExpr.sum(rn_pairs)
    rn_less_expr = cp_model.LinearExpr.sum(rn_less)
    shortfall_expr = cp_model.LinearExpr.sum(shortfalls)

    # --- Phase A: the structural tiers, in lexicographic order (spec §5;
    # design 2026-07-17; rulings D2/D3). Each is minimised alone, proven as
    # far as its budget slice allows, and locked as a hard bound before the
    # next begins. A declared facility carries two extra tiers in front;
    # an undeclared one gets exactly the two comfort tiers, same slices and
    # same objectives as before the tiers became data, so its search
    # trajectory is unchanged.
    tiers = _tiers_for(
        roster_input.allow_short_staffed,
        rn_less_expr,
        shortfall_expr,
        splits_expr,
        pairs_expr,
        completion_misses,
    )
    budget = _Budget(time_limit_s)
    locked = _lock_tiers(model, tiers, budget, num_workers)
    if locked is None:
        return _diagnose_infeasibility(
            nurses,
            roster_input.requests,
            roster_input.leave,
            roster_input.history.carry_over,
            roster_input.history.prev_saturday_full,
            roster_input.limits,
            roster_input.week_start,
            allow_short_staffed=roster_input.allow_short_staffed,
        )
    solver_a = locked.last_solver

    # --- Phase B: full objective, with every tier's count locked so each can
    # improve but never regress, warm-started from the last tier's roster so
    # the first incumbent already has the fewest possible of each. Stopping
    # early costs polish only.
    for n_idx in range(len(nurses)):
        for d in range(NUM_DAYS):
            for var in shift_vars[n_idx][d].values():
                model.add_hint(var, solver_a.value(var))
    model.minimize(
        rn_less_expr * objective.FORCED_RN_LESS_WEIGHT
        + shortfall_expr * objective.FORCED_SHORT_WEIGHT
        + splits_expr * objective.FORCED_SPLIT_WEIGHT
        + pairs_expr * objective.FORCED_PAIR_WEIGHT
        + cp_model.LinearExpr.sum(arrangement)
    )
    solver_b = _make_solver(budget.final_slice(), num_workers)
    status_b = solver_b.solve(model)

    # The quality note treats a cut-short structural proof the same whichever
    # tier it happened in — the stats keep the pairs tier's true status for
    # the log line.
    note_status_a = locked.folded_status
    wall_time = locked.wall_time + solver_b.wall_time
    status_a = locked.statuses[-1]

    if status_b in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        stats = SolveStats(
            phase_a_status=solver_a.status_name(status_a),
            phase_b_status=solver_b.status_name(status_b),
            wall_time_s=wall_time,
            objective=round(solver_b.objective_value),
            best_bound=round(solver_b.best_objective_bound),
        )
        return _extract_solution(
            solver_b,
            shift_vars,
            nurses,
            srn,
            roster_input,
            note_status_a,
            status_b,
            stats,
        )

    if status_b == cp_model.UNKNOWN:
        # Phase B ran out of time before even accepting its warm start — fall
        # back to phase A's roster: provably legal, every tier's count at its
        # locked minimum, arrangement unpolished. Never discard a legal
        # roster for lack of polish. Phase B produced no solution, so it has
        # no objective/bound.
        stats = SolveStats(
            phase_a_status=solver_a.status_name(status_a),
            phase_b_status=solver_b.status_name(status_b),
            wall_time_s=wall_time,
            objective=None,
            best_bound=None,
        )
        return _extract_solution(
            solver_a,
            shift_vars,
            nurses,
            srn,
            roster_input,
            note_status_a,
            status_b,
            stats,
        )

    # Phase A's own roster satisfies every phase-B constraint by construction,
    # so INFEASIBLE (or anything else) here is a model-building bug, never user error.
    raise RuntimeError(
        f"Phase B returned an impossible status: {solver_b.status_name(status_b)}"
    )


# ---------------------------------------------------------------------------
# Phase A as data: the tiers, the budget ledger, and the one loop (decision 021)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Tier:
    """One structural count to prove minimal and lock before the next tier.

    ``expr`` is the count (a sum of indicator variables). ``fraction`` is the
    tier's share of the whole budget. ``tie_break`` is an optional list of
    indicators the tier prefers low *among* count-minimal rosters: the
    objective becomes ``expr * (len + 1) + sum(tie_break)``, which keeps the
    count strictly dominant (one more of the count costs more than every
    tie-break term together), so the lock still reads the count itself off
    the solution rather than the objective value.
    """

    name: str
    expr: cp_model.LinearExpr
    fraction: float
    tie_break: tuple[cp_model.IntVar, ...] = ()

    def objective(self) -> cp_model.LinearExpr:
        if not self.tie_break:
            return self.expr
        return self.expr * (len(self.tie_break) + 1) + cp_model.LinearExpr.sum(
            list(self.tie_break)
        )


def _tiers_for(
    declared: bool,
    rn_less_expr: cp_model.LinearExpr,
    shortfall_expr: cp_model.LinearExpr,
    splits_expr: cp_model.LinearExpr,
    pairs_expr: cp_model.LinearExpr,
    completion_misses: list[cp_model.IntVar],
) -> list[_Tier]:
    """The phase-A tiers for this facility, top tier first (spec §5).

    Declared facilities (rulings D2/D3): RN-less blocks (H3), then staff
    shortfall (H4) — the safety tier outranks the comfort tier. Everyone: rest
    splits (H8) above RN adjacent-full pairs (H9) — rest is closer to the law's
    spirit, so no pair saving may buy a split (ruling 2026-07-17).

    The pairs tier carries the S17(ii) completion tie-break (regression fix
    2026-09-09, design 2026-09-09-rotation-fairness-design.md §4): pair-minimal
    rosters are plentiful — the optimum is 0 pairs on almost every week — and
    which one is handed to phase B as its warm start was arbitrary. That let
    the completion facet, a 60-point term, decay under the time limit: phase B
    never closes its optimality gap on a real ward, so a term that small is
    below the noise floor and "completion outweighs tee-up" (spec S17) held
    only by luck. Breaking the tie toward closing teed-up weekend-off blocks
    makes the warm start already carry them, and phase B then keeps them
    unless the full objective genuinely pays to break one. No tier is
    inverted: phase B's weights are untouched, so S13/S14 still outrank S17
    and the rule still collapses gracefully. The tie-break vanishes (no vars,
    same objective, same trajectory) on the ordinary week where no due nurse
    is teed up.
    """
    tiers: list[_Tier] = []
    if declared:
        tiers.append(_Tier("rn_less", rn_less_expr, _DECLARED_TIER_FRACTION))
        tiers.append(_Tier("shortfall", shortfall_expr, _DECLARED_TIER_FRACTION))
    tiers.append(_Tier("splits", splits_expr, _SPLITS_FRACTION))
    tiers.append(_Tier("pairs", pairs_expr, _PAIRS_FRACTION, tuple(completion_misses)))
    return tiers


class _Budget:
    """A ledger over one solve's deadline (decision 021).

    Each tier asks for its ``fraction`` of the whole and gets at most what is
    still left after the phase-B reserve; phase B then gets whatever remains,
    never less than the reserve. Spent time is measured in the units
    :func:`_make_solver` limits by (``_spent``), so deterministic mode keeps
    working. An undeclared facility's two tiers (0.25 + 0.5) can never reach
    the cap, so its slices are exactly the fixed fractions they always were;
    only a declared facility's overflow (1.25 of the limit before the reserve)
    is actually trimmed.
    """

    def __init__(self, total: float, reserve: float = _PHASE_B_MIN_SECONDS) -> None:
        self.total = total
        self.reserve = reserve
        self.spent = 0.0

    @property
    def remaining(self) -> float:
        return max(self.total - self.spent, 0.0)

    def slice_for(self, fraction: float) -> float:
        """A tier's slice: its share, capped so the reserve stays untouched."""
        return max(min(fraction * self.total, self.remaining - self.reserve), 0.0)

    def final_slice(self) -> float:
        """Phase B's slice: everything left, and never less than the reserve."""
        return max(self.remaining, self.reserve)

    def charge(self, solver: cp_model.CpSolver) -> None:
        self.spent += _spent(solver)


@dataclass(frozen=True)
class _LockedTiers:
    """What :func:`_lock_tiers` hands phase B: the last tier's solver (the
    warm start and the fallback roster), every tier's status in order, and
    the wall clock the tiers used."""

    last_solver: cp_model.CpSolver
    statuses: tuple[CpSolverStatus, ...]
    wall_time: float

    @property
    def folded_status(self) -> CpSolverStatus:
        """OPTIMAL only when every tier's minimum was proven — the quality
        note treats a cut-short proof the same whichever tier it was in."""
        if all(status == cp_model.OPTIMAL for status in self.statuses):
            return cp_model.OPTIMAL
        return cp_model.FEASIBLE


def _lock_tiers(
    model: cp_model.CpModel,
    tiers: list[_Tier],
    budget: _Budget,
    num_workers: int | None,
) -> _LockedTiers | None:
    """Minimise each tier alone, in order, locking its count as a hard bound.

    Returns ``None`` when the first tier proves the week INFEASIBLE, so the
    caller can diagnose why: once any tier has produced a roster, every later
    tier has an incumbent satisfying its bounds, so INFEASIBLE there is a
    model-building bug and raises. UNKNOWN on any tier is a timeout, never a
    proof of infeasibility — raises :class:`SolverTimedOut`, so the engine
    never tells a nurse a week is impossible when it merely ran out of time.
    FEASIBLE locks the incumbent (phase B may still reduce it, and the quality
    note says the proof was cut short).
    """
    statuses: list[CpSolverStatus] = []
    wall_time = 0.0
    last_solver: cp_model.CpSolver | None = None
    for position, tier in enumerate(tiers):
        model.minimize(tier.objective())
        solver = _make_solver(budget.slice_for(tier.fraction), num_workers)
        status = solver.solve(model)

        if status == cp_model.INFEASIBLE:
            if position == 0:
                return None
            raise RuntimeError(
                f"tier {tier.name!r} returned INFEASIBLE although the tier before "
                "it produced a roster satisfying every bound"
            )
        if status == cp_model.UNKNOWN:
            raise SolverTimedOut(
                f"No roster found within {budget.total:.0f}s, and the week "
                "was not proven impossible — it may be solvable. Try again or "
                "simplify."
            )
        if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            # MODEL_INVALID etc. is a bug in how we built the model, not a user error.
            raise RuntimeError(
                f"Solver returned an unexpected status: {solver.status_name(status)}"
            )
        # Read the count off the solution, not the objective value: with a
        # tie-break the objective is no longer the count. The ledger is charged
        # only here: a solve that ended in INFEASIBLE or UNKNOWN never reaches
        # phase B, so its timings are never needed (and a stubbed solve in the
        # timeout test has no response to read them from).
        model.add(tier.expr <= round(solver.value(tier.expr)))
        budget.charge(solver)
        wall_time += solver.wall_time
        statuses.append(status)
        last_solver = solver
    assert last_solver is not None  # tiers is never empty (_tiers_for)
    return _LockedTiers(last_solver, tuple(statuses), wall_time)


def _make_solver(time_limit_s: float, num_workers: int | None) -> cp_model.CpSolver:
    """A CP-SAT solver with the run's wall-clock and parallelism bounds applied.

    CP-SAT runs workers in parallel (fast), so the exact roster is not guaranteed
    identical run-to-run — but every roster it returns is provably legal, and the
    soft rules drive it to the same *quality* (see tests/test_golden_aranos).

    Under ``ROSTER_SOLVER_DETERMINISTIC`` (tests only) the budget is CP-SAT
    deterministic time on a fixed, interleaved worker count instead, so the
    same budget gives the same roster on any machine.
    """
    solver = cp_model.CpSolver()
    if _deterministic():
        workers = num_workers or _DETERMINISTIC_WORKERS
        solver.parameters.max_deterministic_time = time_limit_s
        solver.parameters.num_workers = workers
        solver.parameters.interleave_search = workers > 1
        return solver
    solver.parameters.max_time_in_seconds = time_limit_s
    if num_workers is not None:
        solver.parameters.num_workers = num_workers
    return solver


def _deterministic() -> bool:
    return os.environ.get(_DETERMINISTIC_ENV) == "1"


def _spent(solver: cp_model.CpSolver) -> float:
    """Budget a finished solve used, in the units ``_make_solver`` limited it by."""
    if _deterministic():
        return float(solver.response_proto.deterministic_time)
    return float(solver.wall_time)


# ---------------------------------------------------------------------------
# Infeasibility diagnosis
# ---------------------------------------------------------------------------


def _diagnose_infeasibility(
    nurses: list[Nurse],
    requests: list[DayOffRequest],
    leave: list[LeaveEntry],
    carry_over: dict[str, int],
    prev_saturday_full: dict[str, bool],
    limits: LegalLimits,
    week_start: datetime.date,
    *,
    allow_short_staffed: bool = False,
) -> InfeasibleResult:
    """Identify WHY a week CP-SAT proved infeasible, as sharply as possible.

    CP-SAT only reports "no solution". Three layers, sharpest certainty first:
    a per-day scan for a date where coverage or RN presence is provably
    impossible; then a per-nurse probe for a nurse whose own rules collide
    (see _solo_collision_refusal); then the honest generic fallback.

    ``allow_short_staffed`` mirrors the declared facility's relaxed H3/H4
    (rulings D2/D3): the RN and floor scans below are certainties only under
    the HARD rule, so a declared facility skips them and falls through to the
    F2 remnant check (>= 1 staff) and the personal-rule probes.
    """
    pinned = pinned_cells(requests, leave, nurses, week_start).all

    for d in range(NUM_DAYS):
        date = week_start + datetime.timedelta(days=d)

        carry_blocked = {
            n.name
            for n in nurses
            if (n.name, d) not in pinned
            and _carry_forces_rest(n.name, d, carry_over, limits)
        }
        available = [
            n
            for n in nurses
            if (n.name, d) not in pinned and n.name not in carry_blocked
        ]
        available_rns = [n for n in available if n.rank == Rank.RN]

        if allow_short_staffed:
            # H3/H4 aren't hard for a declared facility — only a day with NO
            # available staff at all is a per-day certainty (F2 remnant).
            if not available:
                return _floor_refusal(date, 0, 1, sorted(carry_blocked))
            continue

        if len(available_rns) == 0:
            blocked_rns = sorted(
                n.name for n in nurses if n.rank == Rank.RN and n.name in carry_blocked
            )
            return _no_rn_refusal(date, blocked_rns)

        if len(available) < limits.coverage_floor:
            return _floor_refusal(
                date, len(available), limits.coverage_floor, sorted(carry_blocked)
            )

    solo = _solo_collision_refusal(
        nurses, requests, leave, carry_over, prev_saturday_full, limits, week_start
    )
    if solo is not None:
        return solo

    # Whatever remains is a genuine team-level arrangement collision the
    # layers above cannot pin down — stay honest rather than guess a culprit.
    return _generic_refusal()


def _no_rn_refusal(date: datetime.date, blocked_rns: list[str]) -> InfeasibleResult:
    """A day no Registered Nurse can work — named plainly, tired RNs first.

    No spec codes in the prose (first-external-user finding, 2026-07-16):
    ``failing_constraint`` carries the machine code; the sentence speaks the
    in-charge's language and says what to do next.
    """
    day = date.strftime("%A %d %b %Y")
    if blocked_rns:
        names = ", ".join(blocked_rns)
        return InfeasibleResult(
            reason=(
                f"No Registered Nurse can work on {day}: {names} came into "
                "this week having already worked 6 days in a row, and the "
                "law (at most 6 days in a row — everyone is owed 36 unbroken "
                "hours of rest each week) forces them to rest first. If "
                "those last-week duty numbers are wrong, correct them on the "
                "team page; if they are right, this day needs a Registered "
                "Nurse from elsewhere."
            ),
            failing_constraint="H3",
            failing_day=date,
            reason_key="no_rn_on_day_carry",
            reason_params={"nurses": blocked_rns},
        )
    return InfeasibleResult(
        reason=(
            f"No Registered Nurse can work on {day}, and every shift needs "
            "at least one by law. Check Registered Nurses' leave and "
            "requested days off for this day."
        ),
        failing_constraint="H3",
        failing_day=date,
        reason_key="no_rn_on_day",
        reason_params={},
    )


def _floor_refusal(
    date: datetime.date, available: int, floor: int, blocked: list[str]
) -> InfeasibleResult:
    """A day below the legal staffing floor — tired nurses named when they
    are what empties it."""
    day = date.strftime("%A %d %b %Y")
    if blocked:
        names = ", ".join(blocked)
        return InfeasibleResult(
            reason=(
                f"Only {available} nurse(s) can work on {day}, but every "
                f"shift legally needs at least {floor}: {names} came into "
                "this week having already worked 6 days in a row and must "
                "legally rest first. If those last-week duty numbers are "
                "wrong, correct them on the team page."
            ),
            failing_constraint="H4",
            failing_day=date,
            reason_key="floor_short_on_day_carry",
            reason_params={"available": available, "floor": floor, "nurses": blocked},
        )
    return InfeasibleResult(
        reason=(
            f"Only {available} nurse(s) can work on {day}, but every shift "
            f"legally needs at least {floor}. Check leave and requested "
            "days off for this day."
        ),
        failing_constraint="H4",
        failing_day=date,
        reason_key="floor_short_on_day",
        reason_params={"available": available, "floor": floor},
    )


def _generic_refusal() -> InfeasibleResult:
    """The honest team-level fallback, in the in-charge's language.

    Never blames the hours cap: since hard H10 (spec, 2026-07-14) every week
    is exactly the standard 40h, so the 60h cap cannot be what failed — the
    old fallback's "likely H5" line was stale the day H10 shipped.
    """
    return InfeasibleResult(
        reason=(
            "No legal arrangement exists for this week, even though the "
            "team's numbers add up. This usually means several nurses' "
            "last-week duty runs, requested days off, and leave collide "
            "with the rest rules (at most 6 days in a row; rest days "
            "together; no back-to-back full days). Check the last-week "
            "duty numbers on the team page, move a requested day off, or "
            "escalate to borrow staff."
        ),
        failing_constraint="unknown",
        failing_day=None,
        reason_key="generic",
        reason_params={},
    )


# One relaxation probe per personal rule that can join a solo collision: zero
# the H7 carry-over seam, or skip H9 (fulls apart). H8 left this list with the
# forced-split exemption (design 2026-07-17): splits are available whenever
# forced, so rests-together can no longer make a nurse's week unsatisfiable.
_SOLO_RELAXATIONS = ("H7", "H9")

# A 1-nurse model solves in milliseconds; bound each probe anyway so the
# diagnosis path can never hang (production checklist §7) — and bound the
# whole diagnosis too (decision 021): a large ward runs up to three probes per
# nurse, and only the total keeps the refusal inside the generate request's
# time. The probes are conservative, so running out of budget just means a
# less specific reason, never a wrong one.
_SOLO_PROBE_SECONDS = 2.0
_SOLO_DIAGNOSIS_SECONDS = 10.0


def _solo_collision_refusal(
    nurses: list[Nurse],
    requests: list[DayOffRequest],
    leave: list[LeaveEntry],
    carry_over: dict[str, int],
    prev_saturday_full: dict[str, bool],
    limits: LegalLimits,
    week_start: datetime.date,
) -> InfeasibleResult | None:
    """Name the nurse(s) whose own week admits no legal arrangement at all.

    A nurse's personal rules — pins (H2), hours cap (H5), carry-over streak
    (H7), fulls-apart (H9), the standard count (H10) — do not involve her
    teammates (rests-together left this list with the forced-split exemption,
    design 2026-07-17), so if they alone are unsatisfiable the whole
    week is infeasible no matter how the team is arranged, and the refusal can
    say exactly who and why (the sharpest cold-start edge: a hand-typed
    carry-over streak colliding with a request, standard-week follow-up #1).
    Each rule keeps its single implementation: the probe reuses the solver's
    own constraint builders on a one-nurse model, then relaxes one rule at a
    time to name the collision. Diagnosis only — the week is already proven
    infeasible, so a probe can sharpen the reason but never create a refusal.
    """
    budget = _Budget(_SOLO_DIAGNOSIS_SECONDS, reserve=0.0)
    stuck: list[tuple[Nurse, list[str]]] = []
    for nurse in nurses:
        if budget.remaining <= 0.0:
            break  # out of time: the nurses left unprobed are not named
        if _solo_feasible(
            nurse,
            requests,
            leave,
            carry_over,
            prev_saturday_full,
            limits,
            week_start,
            budget=budget,
        ):
            continue
        involved = [
            rule
            for rule in _SOLO_RELAXATIONS
            if _solo_feasible(
                nurse,
                requests,
                leave,
                carry_over,
                prev_saturday_full,
                limits,
                week_start,
                drop=rule,
                budget=budget,
            )
        ]
        stuck.append((nurse, involved))
    if not stuck:
        return None

    first_nurse, involved = stuck[0]
    reason = _solo_collision_reason(
        first_nurse, involved, requests, leave, carry_over, week_start
    )
    if len(stuck) > 1:
        others = ", ".join(nurse.name for nurse, _ in stuck[1:])
        reason += f" The same problem blocks: {others}."
    return InfeasibleResult(
        # "H10" when no single relaxation frees her: the fixed weekly count is
        # what makes a nurse's week rigid enough to be unsatisfiable at all.
        failing_constraint="+".join(involved) if involved else "H10",
        failing_day=None,
        reason=reason,
        # The story is composed clause-by-clause above, so the web layer shows
        # this reason as-is (English) rather than re-rendering from params.
        reason_key="solo_collision",
        reason_params={
            "nurse": first_nurse.name,
            "others": [nurse.name for nurse, _ in stuck[1:]],
        },
    )


def _solo_feasible(
    nurse: Nurse,
    requests: list[DayOffRequest],
    leave: list[LeaveEntry],
    carry_over: dict[str, int],
    prev_saturday_full: dict[str, bool],
    limits: LegalLimits,
    week_start: datetime.date,
    drop: str | None = None,
    budget: _Budget | None = None,
) -> bool:
    """Can this nurse's own week be arranged at all, teammates aside?

    A one-nurse model built from the same constraint builders the real solve
    uses; coverage (H3/H4) is excluded because it needs the team. ``drop``
    relaxes one rule ("H7" zeroes the carry-over seam, "H9" skips the builder)
    so a collision can be attributed. H8 is built with its split vars free
    (this probe is feasibility-only), exactly matching the full model's
    forced-split semantics — a nurse whose week works only WITH a split is
    arrangeable, not stuck. Conservative: only a proven INFEASIBLE counts as
    False — the trust guarantee never rests on a probe. ``budget`` is the
    diagnosis-wide ledger: a probe never takes more than what is left of it.
    """
    model = cp_model.CpModel()
    shift_vars = _make_vars(model, [nurse])
    add_h1(model, shift_vars, 1)
    add_h2(model, shift_vars, [nurse], requests, leave, week_start)
    add_h5(model, shift_vars, [nurse], limits)
    add_h7(model, shift_vars, [nurse], {} if drop == "H7" else carry_over, limits)
    add_h8(model, shift_vars, [nurse], requests, leave, week_start)
    if drop != "H9":
        # For an RN this permits adjacent-full pairs, exactly as the full
        # model's H9 exemption does; for an EN the ban stays absolute.
        add_h9(model, shift_vars, [nurse], prev_saturday_full)
    add_h10(model, shift_vars, [nurse], requests, leave, week_start)
    limit = _SOLO_PROBE_SECONDS
    if budget is not None:
        limit = min(limit, budget.remaining)
    solver = _make_solver(limit, 1)
    status = solver.solve(model)
    if budget is not None:
        budget.charge(solver)
    return status != cp_model.INFEASIBLE


def _solo_collision_reason(
    nurse: Nurse,
    involved: list[str],
    requests: list[DayOffRequest],
    leave: list[LeaveEntry],
    carry_over: dict[str, int],
    week_start: datetime.date,
) -> str:
    """Compose the plain-language story of one nurse's collision.

    Facts first (the inputs the in-charge can act on: the streak, the pinned
    dates), then the rule the arrangement breaks, then what to do — phrased
    for the person who will fix the week, not for a developer.
    """
    facts: list[str] = []
    streak = carry_over.get(nurse.name, 0)
    if "H7" in involved and streak:
        facts.append(
            f"her {streak}-day work streak carried in from last week forces "
            "rest at the start of the week"
        )
    # pinned_cells filters to the nurses given, so this is her pins only.
    pinned_dates = sorted(
        day for _, day in pinned_cells(requests, leave, [nurse], week_start).all
    )
    if pinned_dates:
        dates = ", ".join(
            (week_start + datetime.timedelta(days=d)).strftime("%A %d %b")
            for d in pinned_dates
        )
        facts.append(f"her fixed day(s) off ({dates}) cannot be moved")

    mechanisms: list[str] = []
    if "H9" in involved:
        mechanisms.append(
            "her full days would have to fall back-to-back, which is not allowed"
        )

    story = (
        "; ".join(facts + mechanisms)
        if (facts or mechanisms)
        else (
            "her fixed days off, weekly shift counts, and rest rules leave no "
            "legal arrangement"
        )
    )
    advice = (
        "If the carry-over streak is wrong, correct it; otherwise move a "
        "requested day off next to her rest, or escalate."
        if streak
        else "Review her requested days off and leave for this week, or escalate."
    )
    return (
        f"{nurse.name} cannot be scheduled legally this week, no matter how "
        f"the rest of the team is arranged: {story}. {advice}"
    )


def _carry_forces_rest(
    nurse_name: str,
    day_idx: int,
    carry_over: dict[str, int],
    limits: LegalLimits,
) -> bool:
    """True when carry-over provably forces this nurse to rest on day_idx.

    One provable claim only: day 0 when streak >= 6 — a full streak entering
    the week cannot legally work Sunday (spec H7, pure law). The short-lived
    day-1 "Monday trap" claim (PR #59) was rolled back with the H8
    forced-split exemption (design 2026-07-17): resting Sunday ALONE now
    resets a streak, so a 5-day streak no longer pins Monday — those weeks
    generate with a split warning instead of refusing.
    """
    streak = carry_over.get(nurse_name, 0)
    return day_idx == 0 and streak >= limits.max_consecutive_days


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _make_vars(model: cp_model.CpModel, nurses: list[Nurse]) -> ShiftVars:
    """Create a BoolVar for every (nurse, day, schedulable_state) combination."""
    return [
        [
            {
                state: model.new_bool_var(f"x_n{n}_d{d}_{state.value}")
                for state in SCHED_STATES
            }
            for d in range(NUM_DAYS)
        ]
        for n in range(len(nurses))
    ]


def _trailing_work_streak(schedule: list[ShiftState], incoming: int) -> int:
    """Consecutive working days ending on the week's last day (Saturday).

    Starts from the incoming carry-over streak and resets on any rest, so a streak
    that spans the week seam is carried through. This is the value that becomes next
    week's carry_over (spec §10 / H7).
    """
    streak = incoming
    for state in schedule:
        streak = streak + 1 if state.is_working else 0
    return streak


# A phase-B FEASIBLE whose PROVEN gap exceeds this fraction gets a note. The
# 2026-07-16 production finding measured a ≥29% proven gap on the live host
# that cost rotation fairness (repeated Sunday 7-7s, dropped weekend-offs) —
# substance, not polish. Below the threshold, FEASIBLE usually just means
# "optimal but unproven" (CP-SAT's bound stays loose long after the incumbent
# is best; healthy 30s solves at real ward size measured 4–10%), and noting
# every such week would cry wolf — the old gap heuristic's failure.
_QUALITY_GAP_THRESHOLD = 0.15


def _quality_note(
    status_a: CpSolverStatus,
    status_b: CpSolverStatus,
    *,
    objective: int | None = None,
    best_bound: int | None = None,
) -> str | None:
    """A transient note when the search was cut short in a way that matters.

    The phase statuses are the sharp signal the phased design buys. A
    structural tier reported OPTIMAL means that count is *proven* best;
    ``status_a`` arrives here already folded across every tier
    (:attr:`_LockedTiers.folded_status`). A phase B that stopped at FEASIBLE
    is silent only while its proven gap (objective vs ``best_bound``) stays
    small — a wide gap is
    measured lost fairness, not missing proof, and is said out loud
    (2026-07-16 finding; threshold above). Every roster this note rides on is
    already legal — H10 is hard, so weekly counts can never decay regardless
    of what this note says (spec H10).
    """
    if status_a == cp_model.FEASIBLE:
        return (
            "The solver ran out of time proving the fewest possible split "
            "rest days and back-to-back full days. The roster is legal and "
            "every hard rule holds; generating again may improve it."
        )
    if status_b == cp_model.UNKNOWN:
        return (
            "The solver ran out of time arranging this week's shifts. The "
            "roster is legal, every hard rule holds, and back-to-back full "
            "days are already at their minimum; generating again may improve "
            "the arrangement."
        )
    if (
        status_b == cp_model.FEASIBLE
        and objective is not None
        and best_bound is not None
        and objective > 0
        and (objective - best_bound) / objective > _QUALITY_GAP_THRESHOLD
    ):
        return (
            "The solver ran out of time polishing this week's arrangement. "
            "The roster is legal and every hard rule holds, but the fairness "
            "rotations (Sunday duty, weekends off) may be less even than "
            "possible — generating again may improve them."
        )
    return None


def _extract_solution(
    solver: cp_model.CpSolver,
    shift_vars: ShiftVars,
    nurses: list[Nurse],
    srn: Nurse | None,
    roster_input: RosterInput,
    status_a: CpSolverStatus,
    status_b: CpSolverStatus,
    stats: SolveStats,
) -> RosterOutput:
    """Build a RosterOutput from the solved CP-SAT model."""
    week_start = roster_input.week_start

    pins = pinned_cells(roster_input.requests, roster_input.leave, nurses, week_start)
    requested_days, leave_days = pins.requested, pins.on_leave

    grid: dict[str, list[ShiftState]] = {}
    weekly_hours: dict[str, int] = {}

    # Decision-variable nurses (non-SRN)
    for n_idx, nurse in enumerate(nurses):
        schedule: list[ShiftState] = []
        hours = 0
        for d in range(NUM_DAYS):
            assigned = ShiftState.REST
            for state in SCHED_STATES:
                if solver.value(shift_vars[n_idx][d][state]) == 1:
                    assigned = state
                    break
            # Map engine-chosen REST back to the correct display state
            if assigned == ShiftState.REST:
                if (nurse.name, d) in requested_days:
                    assigned = ShiftState.REST_REQUESTED
                elif (nurse.name, d) in leave_days:
                    assigned = ShiftState.LEAVE
            schedule.append(assigned)
            hours += assigned.paid_hours
        grid[nurse.name] = schedule
        weekly_hours[nurse.name] = hours

    # SRN: fixed 4-7 Mon–Fri, REST on Sun and Sat (not a decision, not in coverage).
    # Her own pins still override the fixed schedule — H2 ("no shift on a D(r)/leave
    # date") applies to every nurse, so a day she requested off or is on leave shows
    # as that, never as 4-7. (She is outside coverage, so this affects only her row.)
    if srn is not None:
        srn_pins = pinned_cells(
            roster_input.requests, roster_input.leave, [srn], week_start
        )
        srn_schedule: list[ShiftState] = []
        for d in range(NUM_DAYS):
            if (srn.name, d) in srn_pins.requested:
                srn_schedule.append(ShiftState.REST_REQUESTED)
            elif (srn.name, d) in srn_pins.on_leave:
                srn_schedule.append(ShiftState.LEAVE)
            elif 1 <= d <= 5:
                srn_schedule.append(ShiftState.FOUR_SEVEN)
            else:
                srn_schedule.append(ShiftState.REST)
        grid[srn.name] = srn_schedule
        weekly_hours[srn.name] = 0  # SRN hours not tracked against clinical caps

    # Each nurse's trailing consecutive-work streak as of Saturday becomes next
    # week's incoming carry_over, closing the week seam automatically (spec §10).
    ending_streak = {
        name: _trailing_work_streak(
            schedule, roster_input.history.carry_over.get(name, 0)
        )
        for name, schedule in grid.items()
    }

    # Coverage summary per day — shared with the web's view-time recompute.
    rn_names = {n.name for n in nurses if n.rank == Rank.RN}
    srn_name = srn.name if srn is not None else ""
    coverage = coverage_summary(
        grid, rn_names, srn_name, roster_input.limits.coverage_floor
    )

    warnings = generate_warnings(
        grid,
        weekly_hours,
        coverage,
        srn_name,
        rn_names,
        history=roster_input.history,
    )

    return RosterOutput(
        week_start=week_start,
        grid=grid,
        weekly_hours=weekly_hours,
        ending_streak=ending_streak,
        coverage=coverage,
        warnings=warnings,
        quality_note=_quality_note(
            status_a,
            status_b,
            objective=stats.objective,
            best_bound=stats.best_bound,
        ),
        solve_stats=stats,
    )
