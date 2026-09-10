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

from ortools.sat.python import cp_model

from engine import objective
from engine.constraints import SCHED_STATES
from engine.model import NUM_DAYS, Nurse, Rank, RosterOutput, ShiftState
from engine.solver import solve_week
from engine.validation import InvalidRosterInput
from engine.warnings import _warn_overdue_weekend_off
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


def test_s17_tee_up_is_per_nurse_sum_not_single_flag() -> None:
    """S17(i) structural proof (design 2026-09-09-rotation-fairness-design.md §4):
    tee-up mechanism is a per-nurse sum, not a single shared OR flag.

    This test directly inspects the objective function terms returned by
    _s17_weekend_off to prove the structural fix, independent of what a
    solver's overall optimization produces.

    Key insight: with prev_weekend_rest={} (empty), facet (ii) completion
    contributes zero terms — so every term in the returned list comes from
    facet (i) alone. This isolates the tee-up mechanism for direct testing.

    OLD (pre-fix) mechanism: single shared tee_miss flag → len(terms) == 1
    regardless of how many nurses are due.

    NEW mechanism: per-nurse tee_miss_n{i} for each due nurse → len(terms) ==
    num_due_nurses, directly proving the per-nurse-sum structure.
    """
    team = _team(3, 4)  # 7 nurses
    # Everyone at 0 history (cold start) → all 7 are "due" (tied at fewest)
    weekend_off_history: dict[str, int] = {}  # Empty: all tied at zero
    prev_weekend_rest: dict[str, bool] = {}  # Empty: facet (ii) → zero terms

    model = cp_model.CpModel()
    # Construct minimal shift_vars: [nurse_idx][day_idx][ShiftState] = BoolVar
    shift_vars = [
        [
            {
                state: model.new_bool_var(f"x_n{n}_d{d}_{state.value}")
                for state in SCHED_STATES
            }
            for d in range(NUM_DAYS)
        ]
        for n in range(len(team))
    ]

    # Call _s17_weekend_off directly; it returns only the objective terms it constructs
    terms = objective._s17_weekend_off(
        model,
        shift_vars,
        team,
        prev_weekend_rest,
        weekend_off_history,
    )

    # NEW mechanism (per-nurse): 7 due nurses → 7 independent penalty terms
    # OLD mechanism (single flag): would produce exactly 1 term regardless
    assert len(terms) == len(team), (
        f"S17 tee-up should construct one penalty term per due nurse. "
        f"Expected {len(team)} terms (all nurses due at cold start), "
        f"got {len(terms)}. This proves the mechanism is per-nurse-sum, "
        f"not a single shared flag."
    )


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


def test_completion_survives_aggregate_tee_up_pressure() -> None:
    """S17(ii) beats S17(i) however many nurses are due (spec S17, 2026-09-09).

    The single-fixture completion test above uses a 10-nurse ward. This one
    pins the ordering where it is actually under strain: 20 nurses at cold
    start, so all 20 are due and facet (i) puts 20 independent tee-up terms
    (EN_12 gets one of her own — nothing excludes the completing nurse)
    against EN_12's one completion term — an aggregate that dwarfs it several
    times over. "Completion outweighs tee-up" must not be a weight ratio that
    a bigger team can overrun, so EN_12 still closes her block, and the ward
    still tees up several fresh ones alongside it.

    Regression guard: the per-nurse tee-up sum (2026-09-09) made the S17
    completion facet decay under the time limit — a 60-point term is below the
    noise floor of a phase B that never closes its optimality gap. The fix is
    structural (phase A breaks its tie toward closed blocks; see
    engine/solver.py), which is why this holds at 20 nurses and not only at 10.
    """
    team = _team(4, 16)
    result = solve_week(
        make_input(team, prev_weekend_rest={"EN_12": True}),
        time_limit_s=_TIME_LIMIT_S,
        num_workers=_ONE_WORKER,
    )
    assert isinstance(result, RosterOutput)
    assert not result.grid["EN_12"][0].is_working, "EN_12 should rest Sunday"
    assert not result.grid["EN_12"][1].is_working, "EN_12 should rest Monday"

    # And the tee-up facet is still doing its job alongside the completion.
    teed = [
        n.name
        for n in team
        if not result.grid[n.name][5].is_working
        and not result.grid[n.name][6].is_working
    ]
    assert len(teed) > 1, f"tee-up should still scale on a 20-nurse ward, got {teed}"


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
    up is a per-nurse sum now, not a single shared OR flag.

    The old mechanism was a single OR flag satisfied by ANY ONE due nurse,
    paying zero marginal penalty for additional tee-ups. The new mechanism
    is per-nurse, so the solver has independent incentive to tee up each due
    nurse where constraints allow. This test discriminates the two by using
    a mid-sized team where multiple due nurses can feasibly rest Fri+Sat,
    and verifying that the solver tees up more than one (new behavior) rather
    than stopping at one (old behavior).
    """
    # A 10-nurse team (3 RN + 7 EN) where everyone is due (cold start).
    # This size is tight enough that H4 (floor 3) limits total presence,
    # but roomy enough for multiple nurses to feasibly get Fri+Sat off.
    # With the old single OR flag, once one nurse is placed Fri+Sat the
    # penalty is paid and there's zero marginal incentive for a second.
    # With the new per-nurse mechanism, each due nurse who doesn't rest
    # Fri+Sat incurs a penalty, so the solver tries to place more.
    team = _team(3, 7)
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

    # In a 10-nurse cold-start team, the new per-nurse mechanism should
    # place 2+ due nurses on Fri+Sat where the old single-flag code would
    # place only 1.
    assert len(teed) > 1, (
        f"S17 per-nurse tee-up should place >1 due nurse on Fri+Sat, "
        f"got {len(teed)}: {teed}"
    )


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


def test_overdue_weekend_off_warning_names_the_nurse() -> None:
    """A nurse past this team's own weekend-off cadence is flagged by name
    (design 2026-09-09-rotation-fairness-design.md §4)."""
    result = solve_week(
        make_input(
            _team(3, 7),
            weekend_off_cycle_weeks=3,
            weeks_since_weekend_off={"EN_5": 6},
        ),
        time_limit_s=_TIME_LIMIT_S,
        num_workers=_ONE_WORKER,
    )
    assert isinstance(result, RosterOutput)
    assert any(
        "EN_5" in w and "hasn't had a weekend off" in w for w in result.warnings
    ), result.warnings


def test_no_overdue_weekend_off_warning_below_the_margin() -> None:
    """A nurse only slightly behind cadence is not flagged."""
    result = solve_week(
        make_input(
            _team(3, 7),
            weekend_off_cycle_weeks=4,
            weeks_since_weekend_off={"EN_5": 4},
        ),
        time_limit_s=_TIME_LIMIT_S,
        num_workers=_ONE_WORKER,
    )
    assert isinstance(result, RosterOutput)
    assert not any("hasn't had a weekend off" in w for w in result.warnings)


def test_overdue_weekend_off_warning_names_the_open_block_when_teed_up() -> None:
    """A nurse who is both overdue AND resting Fri+Sat this week gets the
    open-block wording, not the flat "hasn't had one in N weeks" phrasing —
    naming her as simply overdue while she's mid-block reads as
    contradictory to the in-charge (design 2026-09-09-rotation-fairness-
    design.md §4, follow-up ruling). Calls the warning function directly
    with a synthetic grid rather than through solve_week: whether a nurse
    ends up teed up this week is a solver arrangement decision, and this
    behaviour depends only on the wording logic, not on CP-SAT's choices.
    """
    grid = {"EN_5": [ShiftState.PM] * 5 + [ShiftState.REST, ShiftState.REST]}
    warnings: list[str] = []
    _warn_overdue_weekend_off(
        warnings, grid, "", cycle_weeks=3, weeks_since={"EN_5": 6}
    )
    assert any(
        "EN_5" in w and "due her weekend off" in w and "Fri+Sat" in w for w in warnings
    ), warnings
    assert not any("hasn't had a weekend off" in w for w in warnings), warnings


def test_overdue_weekend_off_warning_keeps_flat_wording_when_not_teed_up() -> None:
    """A nurse who is overdue but NOT resting Fri+Sat this week keeps the
    original flat wording — the open-block phrasing only applies to the
    nurse it actually describes."""
    grid = {"EN_5": [ShiftState.PM] * 7}
    warnings: list[str] = []
    _warn_overdue_weekend_off(
        warnings, grid, "", cycle_weeks=3, weeks_since={"EN_5": 6}
    )
    assert any(
        "EN_5" in w and "hasn't had a weekend off in 6 weeks" in w for w in warnings
    ), warnings
    assert not any("due her weekend off" in w for w in warnings), warnings


def test_unknown_names_in_weekend_inputs_are_rejected() -> None:
    """Both S17 seam inputs validate nurse names like every other seam input."""
    import pytest

    with pytest.raises(InvalidRosterInput, match="Ghost"):
        solve_week(make_input(_team(2, 3), prev_weekend_rest={"Ghost": True}))
    with pytest.raises(InvalidRosterInput, match="Ghost"):
        solve_week(make_input(_team(2, 3), weekend_off_history={"Ghost": 2}))


def test_unknown_names_in_overdue_weekend_inputs_are_rejected() -> None:
    """The overdue-rotation inputs validate names like every other seam input.

    They reach the engine as facts derived from stored weeks, so a name that
    no longer matches the team is a real bug (a rename that missed a path) —
    it must surface, not be silently ignored into a warning that never fires.
    """
    import pytest

    with pytest.raises(InvalidRosterInput, match="Ghost"):
        solve_week(make_input(_team(2, 3), weeks_since_weekend_off={"Ghost": 3}))


def test_nonsensical_weekend_off_cycle_is_rejected() -> None:
    """A cycle length below 1 week is meaningless — caught as malformed input,
    not silently used as a warning threshold."""
    import pytest

    with pytest.raises(InvalidRosterInput, match="weekend_off_cycle_weeks"):
        solve_week(make_input(_team(2, 3), weekend_off_cycle_weeks=0))
    with pytest.raises(InvalidRosterInput, match="weekend_off_cycle_weeks"):
        solve_week(make_input(_team(2, 3), weekend_off_cycle_weeks=-2))
