"""Tests for the two-phase solve: S1+S2 quality must not depend on the time limit.

Observed live 2026-07-06: on the production host's single shared vCPU the
solver hit its time limit with the weekly-count layer (S2) still unoptimised —
hours ranged 17–51 on a week whose healthy solve gives every nurse the
standard 40h. Every hard rule held; the fairness layer silently decayed (the
same mechanism that forced H8/H9 hard on 2026-07-04, one layer down).

The fix (spec §5): phase A optimises coverage + weekly counts (S1+S2) alone —
small enough to prove optimal in well under a second even on one core — and
that value is locked in as a hard bound while phase B polishes the rest. These
tests starve the solver on purpose and assert the counts still come out right.
"""

from ortools.sat.python import cp_model

from engine.model import InfeasibleResult, Nurse, Rank, RosterOutput
from engine.solver import _quality_note, solve_week
from tests.conftest import make_input
from tests.test_spread import july5_input

# Deliberately starved settings: one worker ≈ the production host's single
# shared vCPU; 3s of single-core search reproduced the live decay (17–51h)
# on the single-phase solver. Phase A proves counts optimal in ~0.1s on one
# worker, so this budget is tight for polish yet generous for the guarantee.
_STARVED_SECONDS = 3.0
_ONE_WORKER = 1


def test_starved_solver_still_returns_fair_counts() -> None:
    """S2 no longer decays at the time limit: every nurse gets a standard week.

    The July-5 week can give all 17 nurses exactly 2 full + 3 half = 40h (the
    healthy solve proves it), so any other hours value here means the count
    layer was left unoptimised — the exact live failure.
    """
    result = solve_week(
        july5_input(), time_limit_s=_STARVED_SECONDS, num_workers=_ONE_WORKER
    )
    assert isinstance(result, RosterOutput)
    off_standard = {n: h for n, h in result.weekly_hours.items() if h != 40}
    assert off_standard == {}, f"nonstandard weeks under starvation: {off_standard}"


def test_starved_solver_still_reports_infeasibility() -> None:
    """Starvation must never turn a provably impossible week into a timeout.

    An all-EN team can never satisfy H3 (an RN in every block); phase A must
    still surface the infeasibility diagnosis, not a SolverTimedOut.
    """
    nurses = [Nurse(f"EN_{i}", Rank.EN) for i in range(1, 6)]
    result = solve_week(
        make_input(nurses), time_limit_s=_STARVED_SECONDS, num_workers=_ONE_WORKER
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
    """Phase A stopping at FEASIBLE means the counts tier itself is best-effort."""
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
    nurses = [Nurse("RN_1", Rank.RN), Nurse("RN_2", Rank.RN)] + [
        Nurse(f"EN_{i}", Rank.EN) for i in range(1, 5)
    ]
    result = solve_week(make_input(nurses))
    assert isinstance(result, RosterOutput)
    assert result.quality_note is None
