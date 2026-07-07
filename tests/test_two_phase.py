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

from engine.model import InfeasibleResult, Nurse, Rank, RosterOutput
from engine.solver import solve_week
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
