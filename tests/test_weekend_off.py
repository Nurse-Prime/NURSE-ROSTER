"""Tests for S17 — weekend-off rotation (spec §4 S17, added 2026-07-07).

A "weekend off" is four consecutive days off spanning the week seam: the
standard two rest days on Fri+Sat of week N continued by the standard two on
Sun+Mon of week N+1. No extra rest is granted and S2 is untouched — the rule
only places rest days that were already owed, then rotates whose turn it is
using the stored weeks (the S16 pattern).

Engine-side tests only; the service derivation of the two seam inputs from
stored weeks has its own tests in tests/test_service.py. Solves run
single-worker so CP-SAT is deterministic (fixed default seed).
"""

from engine.model import Nurse, Rank, RosterOutput
from engine.solver import solve_week
from engine.validation import InvalidRosterInput
from tests.conftest import make_input

# One worker = deterministic search; 10s is ample for these ward sizes.
_TIME_LIMIT_S = 10.0
_ONE_WORKER = 1


def _team(rns: int, ens: int) -> list[Nurse]:
    """A team of the given RN/EN mix, no SRN — sized per test.

    S17 only places rest days that were already owed, so these tests need a
    ward roomy enough that granting a weekend off costs the balance rules
    nothing; the size is passed in rather than fixed so a test can also show
    the rule bending gracefully on a tight week.
    """
    return [Nurse(f"RN_{i}", Rank.RN) for i in range(1, rns + 1)] + [
        Nurse(f"EN_{i}", Rank.EN) for i in range(1, ens + 1)
    ]


def test_completion_gives_sun_mon_off_after_a_teed_up_week() -> None:
    """S17(ii): a due nurse who ended last week resting Fri+Sat gets Sun+Mon off.

    EN_1 carries the teed-up half of a weekend-off block into this week; with
    zero history everyone is due, and the ward is roomy (10 nurses, target 4),
    so completing her block costs the balance rules nothing. Her Sun+Mon off
    closes a 4-day block — while her week stays the standard 2F/3H/2R.
    """
    result = solve_week(
        make_input(_team(3, 7), prev_weekend_rest={"EN_1": True}),
        time_limit_s=_TIME_LIMIT_S,
        num_workers=_ONE_WORKER,
    )
    assert isinstance(result, RosterOutput)
    assert not result.grid["EN_1"][0].is_working, "EN_1 should rest Sunday"
    assert not result.grid["EN_1"][1].is_working, "EN_1 should rest Monday"


def test_tee_up_steers_a_due_nurse_to_rest_fri_sat() -> None:
    """S17(i): each week, some nurse whose turn it is ends the week Fri+Sat off.

    Everyone but EN_6 and EN_7 already received a weekend off in the lookback,
    so those two are due. Without S17 the solver has no reason to favour them
    with the Fri+Sat ending; with it, at least one of them gets teed up.
    """
    history = {f"RN_{i}": 1 for i in range(1, 4)} | {f"EN_{i}": 1 for i in range(1, 6)}
    result = solve_week(
        make_input(_team(3, 7), weekend_off_history=history),
        time_limit_s=_TIME_LIMIT_S,
        num_workers=_ONE_WORKER,
    )
    assert isinstance(result, RosterOutput)
    teed = [
        name
        for name in ("EN_6", "EN_7")
        if not result.grid[name][5].is_working and not result.grid[name][6].is_working
    ]
    assert teed, "no due nurse ends the week resting Fri+Sat"


def test_tee_up_scales_with_team_size() -> None:
    """S17(i) fix (design 2026-09-09-rotation-fairness-design.md §4): teeing
    up is a per-nurse sum now, not a single shared OR flag — a large team
    where everyone is due (cold-start history) should see MORE than one
    nurse rotated onto Fri+Sat rest, not always exactly one.
    """
    team = _team(5, 15)  # 20 nurses, cold start: weekend_off_history empty
    result = solve_week(
        make_input(team),
        time_limit_s=_TIME_LIMIT_S,
        num_workers=_ONE_WORKER,
    )
    assert isinstance(result, RosterOutput)
    teed = [
        n.name
        for n in team
        if not result.grid[n.name][5].is_working
        and not result.grid[n.name][6].is_working
    ]
    assert len(teed) > 1, f"expected more than one nurse teed up, got {teed}"


def test_completion_collapses_gracefully_when_sunday_needs_her() -> None:
    """S17 is soft: coverage wins and the week still solves (spec S17 collapse).

    Eight floor nurses (2 RN + 6 EN), not the original five: under hard H10
    (2026-07-14) a 5-nurse team supplies only 35 of the 42 block-presences a
    floor-3 week needs — infeasible on team size alone. EN_3..EN_6 are pinned
    off BOTH Sunday and Saturday: two non-adjacent single-day pins leave each
    5 workable days, so H10 owes 2F+3H with zero engine rest and the pins
    never cascade onto Monday (pinning Sunday alone would — H8 glues the
    engine's second rest day to the pinned Sunday, starving Monday too).
    Sunday then has 4 available (2 RN + EN_1 + EN_2) against 6 needed
    presence-slots; with 2 RNs, H3 pins their combined 14 weekly presence-
    slots to the 14 blocks exactly (zero overlap), so the RNs contribute
    exactly 2 of Sunday's 6 — EN_1 and EN_2 must both work 7-7. EN_1's
    teed-up block therefore cannot be completed; the engine must staff Sunday
    with her rather than refuse or short the floor, and her turn simply
    stands for a later week.
    """

    import datetime

    from engine.model import DayOffRequest
    from tests.conftest import TEST_WEEK_START

    nurses = _team(2, 6)
    saturday = TEST_WEEK_START + datetime.timedelta(days=6)
    requests = [
        DayOffRequest(nurse_name=f"EN_{i}", date=day)
        for i in range(3, 7)
        for day in (TEST_WEEK_START, saturday)
    ]
    result = solve_week(
        make_input(nurses, requests=requests, prev_weekend_rest={"EN_1": True}),
        time_limit_s=_TIME_LIMIT_S,
        num_workers=_ONE_WORKER,
    )
    assert isinstance(result, RosterOutput)
    assert result.grid["EN_1"][0].is_working, "coverage must win over S17"


def test_unknown_names_in_weekend_inputs_are_rejected() -> None:
    """Both S17 seam inputs validate nurse names like every other seam input."""
    import pytest

    with pytest.raises(InvalidRosterInput, match="Ghost"):
        solve_week(make_input(_team(2, 3), prev_weekend_rest={"Ghost": True}))
    with pytest.raises(InvalidRosterInput, match="Ghost"):
        solve_week(make_input(_team(2, 3), weekend_off_history={"Ghost": 2}))
