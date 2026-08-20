"""Tests for RosterOutput warning generation (spec §7).

Warnings are advisory — they surface information the nurse-in-charge needs to
act on (floor staffing, overtime, Sunday duty, fairness) but do not invalidate
the roster.
"""

import datetime

from engine.model import (
    DayOffRequest,
    LeaveEntry,
    LeaveType,
    Nurse,
    Rank,
    RosterInput,
    RosterOutput,
    ShiftState,
)
from engine.solver import _trailing_work_streak, solve_week
from tests.conftest import TEST_WEEK_START, make_input


def test_warnings_field_is_always_present(valid_input: RosterInput) -> None:
    """RosterOutput.warnings must exist and be a list on every successful solve."""
    result = solve_week(valid_input)
    assert isinstance(result, RosterOutput)
    assert isinstance(result.warnings, list)


def test_each_warning_is_a_non_empty_string(valid_input: RosterInput) -> None:
    """Every entry in warnings must be a non-empty string."""
    result = solve_week(valid_input)
    assert isinstance(result, RosterOutput)
    for w in result.warnings:
        assert isinstance(w, str)
        assert w.strip() != ""


def test_floor_block_generates_coverage_warning(base_nurses: list[Nurse]) -> None:
    """3 nurses on Sunday (floor=3) → both blocks at floor → warnings fire.

    base_nurses is 7 floor nurses (3 RN + 4 EN, conftest); pinning 4 of them
    off BOTH Sunday and Saturday leaves exactly 3 available on Sunday = the
    legal minimum. The double pin matters under hard H10 + H8: two
    non-adjacent single-day pins leave 5 workable days (2F+3H, zero engine
    rest), so the pins don't cascade onto Monday — a Sunday-only pin would
    glue each nurse's second rest day to it and starve Monday into forcing
    an illegal EN adjacent-full pair.
    """
    weekend_off = ["RN_2", "EN_1", "EN_2", "EN_3"]
    saturday = TEST_WEEK_START + datetime.timedelta(days=6)
    requests = [
        DayOffRequest(nurse_name=name, date=day)
        for name in weekend_off
        for day in (TEST_WEEK_START, saturday)
    ]
    result = solve_week(make_input(base_nurses, requests=requests))
    assert isinstance(result, RosterOutput)
    floor_warnings = [w for w in result.warnings if "legal minimum" in w]
    assert len(floor_warnings) >= 1
    assert any("Sun" in w for w in floor_warnings)


def test_coverage_warning_invariant(valid_input: RosterInput) -> None:
    """Every at-floor block must have a matching warning entry.

    The old floor-vs-target gate is gone with S1 (2026-07-14): a block at the
    legal minimum (spec H4) always warns — the wording is "at the legal
    minimum", never "below target" (there is no target anymore).
    """
    result = solve_week(valid_input)
    assert isinstance(result, RosterOutput)
    day_names = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")
    for d, (morning, afternoon) in enumerate(result.coverage):
        if morning.at_floor:
            assert any(
                day_names[d] in w and "legal minimum" in w for w in result.warnings
            ), f"{day_names[d]} morning at floor but no coverage warning"
        if afternoon.at_floor:
            assert any(
                day_names[d] in w and "legal minimum" in w for w in result.warnings
            ), f"{day_names[d]} afternoon at floor but no coverage warning"


def test_ot_warning_invariant(valid_input: RosterInput) -> None:
    """Any nurse exceeding 40h standard must appear in an OT warning."""
    result = solve_week(valid_input)
    assert isinstance(result, RosterOutput)
    srn_names = {n.name for n in valid_input.nurses if n.rank == Rank.SRN}
    for name, hours in result.weekly_hours.items():
        if name not in srn_names and hours > 40:
            assert any(
                name in w for w in result.warnings
            ), f"{name} worked {hours}h but no OT warning found"


def test_sunday_duty_warning_is_present(valid_input: RosterInput) -> None:
    """Floor=3 guarantees ≥3 nurses work Sunday — Sunday duty line must appear."""
    result = solve_week(valid_input)
    assert isinstance(result, RosterOutput)
    sunday_warnings = [w for w in result.warnings if "Sunday duty" in w]
    assert len(sunday_warnings) == 1


def test_nonstandard_week_warning_invariant(valid_input: RosterInput) -> None:
    """Every worked week off the 2F/3H standard is flagged; standard ones are not.

    H10 is hard now (spec H10, 2026-07-14): a deviation can only ever be
    *forced* by pins or leave shortening a nurse's workable days — never
    solver laziness or a coverage shortfall — so the flag tells the in-charge
    something real about her week (spec §7). Zero-work weeks are skipped: an
    all-leave nurse's row already says why.
    """
    result = solve_week(valid_input)
    assert isinstance(result, RosterOutput)
    srn_names = {n.name for n in valid_input.nurses if n.rank == Rank.SRN}
    for name, schedule in result.grid.items():
        if name in srn_names:
            continue
        fulls = sum(s == ShiftState.FULL for s in schedule)
        halves = sum(s in (ShiftState.AM, ShiftState.PM) for s in schedule)
        flagged = any(
            name in w and "shortened by requested days off or leave" in w
            for w in result.warnings
        )
        if (fulls, halves) == (2, 3) or fulls + halves == 0:
            assert not flagged, f"{name} has a standard week but was flagged"
        else:
            assert flagged, f"{name}: {fulls}F+{halves}H week not flagged"


def test_nonstandard_week_warning_fires_when_pins_force_it(
    base_nurses: list[Nurse],
) -> None:
    """EN_1 pinned off Sun–Tue has at most 4 working days — H10 owes her 2F+2H.

    Her workable days drop to 4, and spec H10's table pro-rates that to
    2 full + 2 half (34h) — never the free week's 2F+3H — so EN_1 must appear
    in a nonstandard-week warning.
    """
    requests = [
        DayOffRequest(nurse_name="EN_1", date=TEST_WEEK_START + datetime.timedelta(d))
        for d in range(3)
    ]
    result = solve_week(make_input(base_nurses, requests=requests))
    assert isinstance(result, RosterOutput)
    assert any(
        "EN_1" in w and "shortened by requested days off or leave" in w
        for w in result.warnings
    )


def test_fairness_warning_fires_for_leave_heavy_nurse(
    base_nurses: list[Nurse],
) -> None:
    """Nurse on leave for 5 of 7 days has far fewer working days → fairness flag.

    base_nurses already carries 3 RNs (conftest), so RN_1's leave still leaves
    RN_2 and RN_3 to hold H3 without needing an adjacent-full pair.
    """
    # RN_1 on leave Tue–Sat → at most 2 working days vs ~5 for the rest of the team.
    leave = [
        LeaveEntry(
            nurse_name="RN_1",
            start=TEST_WEEK_START + datetime.timedelta(days=2),
            end=TEST_WEEK_START + datetime.timedelta(days=6),
            leave_type=LeaveType.ANNUAL,
        )
    ]
    result = solve_week(make_input(base_nurses, leave=leave))
    assert isinstance(result, RosterOutput)
    fairness_warnings = [w for w in result.warnings if "RN_1" in w and "below" in w]
    assert len(fairness_warnings) >= 1


# ---------------------------------------------------------------------------
# Ending carry-over (M6 / spec §10)
# ---------------------------------------------------------------------------


def test_trailing_work_streak_resets_on_rest() -> None:
    """A rest day zeroes the running streak, no matter the incoming value."""
    schedule = [ShiftState.FULL, ShiftState.REST, ShiftState.AM, ShiftState.PM]
    # Incoming streak of 5 is wiped by the REST, then AM + PM rebuild it to 2.
    assert _trailing_work_streak(schedule, 5) == 2


def test_trailing_work_streak_carries_across_seam_when_no_rest() -> None:
    """With no rest in the week, the incoming streak continues through it."""
    assert _trailing_work_streak([ShiftState.FULL, ShiftState.AM], 3) == 5


def test_trailing_work_streak_is_zero_when_week_ends_on_rest() -> None:
    """Ending the week on a rest day means the trailing streak is zero."""
    assert _trailing_work_streak([ShiftState.FULL, ShiftState.REST], 4) == 0


def test_ending_streak_present_for_every_nurse(valid_input: RosterInput) -> None:
    """RosterOutput.ending_streak covers exactly the nurses in the grid."""
    result = solve_week(valid_input)
    assert isinstance(result, RosterOutput)
    assert set(result.ending_streak) == set(result.grid)


def test_ending_streak_zero_for_srn(valid_input: RosterInput) -> None:
    """The SRN rests Saturday (fixed 4-7 Mon–Fri), so her ending streak is 0."""
    result = solve_week(valid_input)
    assert isinstance(result, RosterOutput)
    srn = next(n for n in valid_input.nurses if n.rank == Rank.SRN)
    assert result.ending_streak[srn.name] == 0


def test_ending_streak_zero_when_resting_saturday(base_nurses: list[Nurse]) -> None:
    """A nurse pinned off on Saturday ends the week on a rest → streak 0."""
    saturday = TEST_WEEK_START + datetime.timedelta(days=6)
    roster_input = make_input(
        base_nurses, requests=[DayOffRequest(nurse_name="EN_1", date=saturday)]
    )
    result = solve_week(roster_input)
    assert isinstance(result, RosterOutput)
    assert result.grid["EN_1"][6].is_working is False
    assert result.ending_streak["EN_1"] == 0


# ---------------------------------------------------------------------------
# Forced-split warnings (design 2026-07-17, ruling D1): every engine-created
# rest split is a named, durable fact — derivable from the grid alone, so the
# web's view-time recompute shows it with no extra inputs.
# ---------------------------------------------------------------------------


def test_forced_split_rest_is_warned_by_name() -> None:
    """The tired-RNs week solves via a forced split; the split nurse must be
    named, with the reassurance that a single rest day is still legal."""
    team = [Nurse(f"RN_{i}", Rank.RN) for i in range(1, 4)] + [
        Nurse(f"EN_{i}", Rank.EN) for i in range(1, 8)
    ]
    result = solve_week(make_input(team, carry_over={"RN_1": 5, "RN_2": 5, "RN_3": 6}))
    assert isinstance(result, RosterOutput)
    split_warnings = [w for w in result.warnings if "split" in w]
    assert split_warnings, f"no split warning in: {result.warnings}"
    # The warned name belongs to a nurse whose grid really is split.
    warned_nurse = split_warnings[0].split(":")[0]
    schedule = result.grid[warned_nurse]
    off = [s in (ShiftState.REST, ShiftState.REST_REQUESTED) for s in schedule]
    blocks = sum(1 for d, o in enumerate(off) if o and (d == 0 or not off[d - 1]))
    assert blocks > 1
    assert "36" in split_warnings[0]  # the legal reassurance is part of the fact


def test_a_nurses_own_split_request_is_not_warned(valid_input: RosterInput) -> None:
    """Split D(r) pins are the nurse's own choice (H2 wins) — never warned."""
    sunday = TEST_WEEK_START
    wednesday = TEST_WEEK_START + datetime.timedelta(days=3)
    result = solve_week(
        make_input(
            valid_input.nurses,
            requests=[
                DayOffRequest(nurse_name="EN_1", date=sunday),
                DayOffRequest(nurse_name="EN_1", date=wednesday),
            ],
        )
    )
    assert isinstance(result, RosterOutput)
    assert not any("split" in w for w in result.warnings), result.warnings


def test_unforced_week_has_no_split_warning(valid_input: RosterInput) -> None:
    """A comfortable week must cost nothing for H8's forced-split exemption.

    The exemption is only allowed to fire when a week is otherwise infeasible.
    A healthy week that came back with a split warning would mean phase A had
    stopped proving the minimum and started handing out splits the solver
    could have avoided.
    """
    result = solve_week(valid_input)
    assert isinstance(result, RosterOutput)
    assert not any("split" in w for w in result.warnings), result.warnings
