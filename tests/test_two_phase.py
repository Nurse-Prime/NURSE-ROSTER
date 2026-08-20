"""Tests for the two-phase solve: quality must not depend on the time limit.

Originally (pre-2026-07-14) this file proved the S1+S2 lexicographic tier held
under starvation, guarding against the 2026-07-06 production incident (hours
ranging 17-51 when the coverage+count layer was left unoptimised by a slow
host's time limit). S2 is hard law now (H10, promoted from soft 2026-07-14) —
it can never decay regardless of the time limit, because CP-SAT cannot return
ANY roster that violates a hard constraint, starved or not; that guarantee no
longer needs a dedicated test, it's structural.

What phase A now proves under starvation is the NEW top tier introduced by
the same ruling: the fewest possible RN adjacent-full pairs (spec H9
amendment). These tests starve the solver on purpose and assert that this
quality still comes out right — the same decay-proofing principle, one layer
up.
"""

from ortools.sat.python import cp_model

from engine.model import (
    DayOffRequest,
    InfeasibleResult,
    Nurse,
    Rank,
    RosterOutput,
    ShiftState,
)
from engine.solver import _quality_note, solve_week
from tests.conftest import TEST_WEEK_START, make_input

# Deliberately starved settings: one worker ≈ the production host's single
# shared vCPU; a few seconds of single-core search reproduced the live decay
# on the pre-H10 single-phase solver. Phase A proves the pair-count minimum
# in ~0.1s on one worker, so this budget is tight for polish yet generous for
# the guarantee.
_STARVED_SECONDS = 3.0
_ONE_WORKER = 1


def _two_rn_team() -> list[Nurse]:
    """2 RN + 4 EN: the smallest ward where H10 forces an RN pair (spec H9
    amendment) — matches tests/test_forced_pairs.py's construction."""
    return [Nurse("RN_1", Rank.RN), Nurse("RN_2", Rank.RN)] + [
        Nurse(f"EN_{i}", Rank.EN) for i in range(1, 5)
    ]


def _pairs(schedule: list[ShiftState]) -> int:
    """In-week back-to-back 7-7 count — the quantity phase A must prove minimal."""
    return sum(
        schedule[d] is ShiftState.FULL and schedule[d + 1] is ShiftState.FULL
        for d in range(6)
    )


def test_starved_solver_still_returns_fair_counts() -> None:
    """H10 counts never decay at the time limit: every nurse gets exactly the
    standard week her workable days allow, no matter how starved the search.

    This is no longer phase-A's doing — H10 is a hard constraint, so CP-SAT
    cannot return a roster that violates it at any time limit. Pinned here
    explicitly rather than left to be true by coincidence of other tests.
    """
    result = solve_week(
        make_input(_two_rn_team()),
        time_limit_s=_STARVED_SECONDS,
        num_workers=_ONE_WORKER,
    )
    assert isinstance(result, RosterOutput)
    off_standard = {n: h for n, h in result.weekly_hours.items() if h != 40}
    assert off_standard == {}, f"nonstandard weeks under starvation: {off_standard}"


def test_starved_solver_still_finds_the_minimum_rn_pair_count() -> None:
    """Phase A's RN-pair minimum no longer depends on the time limit.

    The 2-RN ward needs at least one forced adjacent-full pair (spec H9
    amendment) — a starved search must still PROVE that minimum, the same
    decay-proofing the old S1+S2 phase A gave weekly counts.
    """
    result = solve_week(
        make_input(_two_rn_team()),
        time_limit_s=_STARVED_SECONDS,
        num_workers=_ONE_WORKER,
    )
    assert isinstance(result, RosterOutput)
    rn_pairs = _pairs(result.grid["RN_1"]) + _pairs(result.grid["RN_2"])
    assert rn_pairs >= 1, "forced by construction on a 2-RN ward"
    assert sum("back-to-back" in w for w in result.warnings) == rn_pairs


def test_starved_solver_still_reports_infeasibility() -> None:
    """Starvation must never turn a provably impossible week into a timeout.

    All 3 RNs pinned off (D(r)) the same day makes that day's H3 requirement
    (an RN in every block) unsatisfiable — a CP-SAT-level infeasibility, not
    a pre-solve one: aggregate RN presence across the week is ample (21 of
    the 14 blocks the precheck's necessary-condition arithmetic needs), so
    precheck_week (design §6) lets this reach the solver. An all-EN team
    (the original construction) is no longer usable here: it is now always
    refused outright by the precheck's team-size check before CP-SAT ever
    runs, so it would no longer exercise phase A's own infeasibility-status
    handling under a starved budget — which is what this test is for.
    """
    nurses = [Nurse(f"RN_{i}", Rank.RN) for i in (1, 2, 3)] + [
        Nurse(f"EN_{i}", Rank.EN) for i in range(1, 5)
    ]
    requests = [
        DayOffRequest(nurse_name=f"RN_{i}", date=TEST_WEEK_START) for i in (1, 2, 3)
    ]
    result = solve_week(
        make_input(nurses, requests=requests),
        time_limit_s=_STARVED_SECONDS,
        num_workers=_ONE_WORKER,
    )
    assert isinstance(result, InfeasibleResult)
    assert result.failing_constraint == "H3"


# ---------------------------------------------------------------------------
# The solve-quality note — transparency about a cut-short search (spec §7).
# Replaces the old objective-gap warning, whose "meaningful gap" heuristic
# fired even on healthy solves (the bound stays loose long after the solution
# is optimal) — phase statuses are the sharp signal the two-phase design buys.
# ---------------------------------------------------------------------------


def test_quality_note_silent_when_counts_are_proven() -> None:
    """Phase A OPTIMAL is the normal case — no note, even if phase B only
    reached FEASIBLE (full-objective optimality is rarely *proven* in time;
    that gap is polish, and reporting it every week would cry wolf)."""
    assert _quality_note(cp_model.OPTIMAL, cp_model.OPTIMAL) is None
    assert _quality_note(cp_model.OPTIMAL, cp_model.FEASIBLE) is None


def test_quality_note_flags_unproven_counts() -> None:
    """Phase A stopping at FEASIBLE means the pair-count tier itself is
    best-effort — a costlier arrangement than the true minimum may have been
    kept, even though H10's weekly counts themselves never decay."""
    note = _quality_note(cp_model.FEASIBLE, cp_model.FEASIBLE)
    assert note is not None
    assert "legal" in note  # reassures the nurse the roster still holds


def test_quality_note_flags_unpolished_arrangement() -> None:
    """Phase B UNKNOWN means the returned roster is phase A's — unpolished."""
    note = _quality_note(cp_model.OPTIMAL, cp_model.UNKNOWN)
    assert note is not None
    assert "legal" in note


def test_quality_note_is_none_on_a_healthy_solve() -> None:
    """A comfortable week on a fast machine carries no note at all."""
    result = solve_week(make_input(_two_rn_team()))
    assert isinstance(result, RosterOutput)
    assert result.quality_note is None


# ---------------------------------------------------------------------------
# Solve statistics + the gap-aware note (2026-07-16 production finding): a
# phase B stopped at FEASIBLE on the slow host returned a roster measured 28%
# above the proven-reachable optimum — Sunday-rotation repeats and dropped
# weekend-offs, invisible because FEASIBLE was treated as "polish, not
# substance". The stats make every solve measurable; the note speaks up when
# the proven gap says the miss was substance after all.
# ---------------------------------------------------------------------------


def test_solve_stats_reported_on_success() -> None:
    """Every successful solve carries phase statuses, objective, proven bound,
    and wall time — the numbers that turn "is production decaying?" from a
    screenshot argument into a log query (checklist §8)."""
    result = solve_week(make_input(_two_rn_team()))
    assert isinstance(result, RosterOutput)
    stats = result.solve_stats
    assert stats is not None
    assert stats.phase_a_status == "OPTIMAL"
    assert stats.phase_b_status in ("OPTIMAL", "FEASIBLE")
    assert stats.wall_time_s > 0
    assert stats.objective is not None
    assert stats.best_bound is not None
    assert 0 <= stats.best_bound <= stats.objective


def test_quality_note_silent_on_a_small_phase_b_gap() -> None:
    """FEASIBLE with a nearly-closed gap is the healthy fast-host case: the
    roster is (near-)optimal and only the proof is missing. Stay silent —
    noting every FEASIBLE week would cry wolf, the old heuristic's failure."""
    note = _quality_note(
        cp_model.OPTIMAL, cp_model.FEASIBLE, objective=1000, best_bound=950
    )
    assert note is None


def test_quality_note_flags_a_wide_phase_b_gap() -> None:
    """The measured production case (2026-07-16): objective 1936 returned
    while 1395 was proven reachable. That miss was rotation fairness, not
    cosmetics — the nurse must hear about it."""
    note = _quality_note(
        cp_model.OPTIMAL, cp_model.FEASIBLE, objective=1936, best_bound=1395
    )
    assert note is not None
    assert "legal" in note  # reassures the nurse the roster still holds


def test_quality_note_silent_on_a_perfect_week() -> None:
    """Objective 0 leaves nothing to improve — FEASIBLE-not-OPTIMAL is noise."""
    note = _quality_note(cp_model.OPTIMAL, cp_model.FEASIBLE, objective=0, best_bound=0)
    assert note is None
