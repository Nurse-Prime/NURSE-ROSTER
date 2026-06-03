"""Input-validation tests (M10): bad input is rejected with a clear message."""

import datetime

import pytest

from engine.config import FacilityConfig, LegalLimits
from engine.model import DayOffRequest, LeaveEntry, LeaveType, Nurse, Rank, RosterInput
from engine.solver import solve_week
from engine.validation import InvalidRosterInput, validate_input
from tests.conftest import TEST_WEEK_START, make_input


def test_valid_input_passes(valid_input: RosterInput) -> None:
    validate_input(valid_input)  # must not raise


def test_empty_pool_is_rejected() -> None:
    with pytest.raises(InvalidRosterInput, match="empty"):
        validate_input(make_input([]))


def test_duplicate_names_are_rejected(base_nurses: list[Nurse]) -> None:
    dupe = [*base_nurses, Nurse(name="RN_1", rank=Rank.RN)]
    with pytest.raises(InvalidRosterInput, match="Duplicate"):
        validate_input(make_input(dupe))


def test_more_than_one_srn_is_rejected(base_nurses: list[Nurse]) -> None:
    two_srns = [*base_nurses, Nurse(name="SRN_2", rank=Rank.SRN)]
    with pytest.raises(InvalidRosterInput, match="SRN"):
        validate_input(make_input(two_srns))


def test_week_start_must_be_sunday(base_nurses: list[Nurse]) -> None:
    monday = TEST_WEEK_START + datetime.timedelta(days=1)
    with pytest.raises(InvalidRosterInput, match="Sunday"):
        validate_input(make_input(base_nurses, week_start=monday))


def test_unknown_nurse_in_request_is_rejected(base_nurses: list[Nurse]) -> None:
    req = [DayOffRequest(nurse_name="Ghost", date=TEST_WEEK_START)]
    with pytest.raises(InvalidRosterInput, match="unknown nurse 'Ghost'"):
        validate_input(make_input(base_nurses, requests=req))


def test_unknown_nurse_in_leave_is_rejected(base_nurses: list[Nurse]) -> None:
    leave = [LeaveEntry("Ghost", TEST_WEEK_START, TEST_WEEK_START, LeaveType.SICK)]
    with pytest.raises(InvalidRosterInput, match="unknown nurse 'Ghost'"):
        validate_input(make_input(base_nurses, leave=leave))


def test_leave_ending_before_it_starts_is_rejected(base_nurses: list[Nurse]) -> None:
    leave = [
        LeaveEntry(
            "RN_1",
            TEST_WEEK_START + datetime.timedelta(days=3),
            TEST_WEEK_START,
            LeaveType.ANNUAL,
        )
    ]
    with pytest.raises(InvalidRosterInput, match="before it starts"):
        validate_input(make_input(base_nurses, leave=leave))


def test_unknown_nurse_in_carry_over_is_rejected(base_nurses: list[Nurse]) -> None:
    with pytest.raises(InvalidRosterInput, match="unknown nurse 'Ghost'"):
        validate_input(make_input(base_nurses, carry_over={"Ghost": 2}))


def test_carry_over_out_of_range_is_rejected(base_nurses: list[Nurse]) -> None:
    with pytest.raises(InvalidRosterInput, match="between 0 and"):
        validate_input(make_input(base_nurses, carry_over={"RN_1": 9}))


def test_config_target_below_floor_is_rejected(base_nurses: list[Nurse]) -> None:
    cfg = FacilityConfig(coverage_target=2, coverage_floor=3)
    with pytest.raises(InvalidRosterInput, match="below coverage_floor"):
        validate_input(make_input(base_nurses, config=cfg))


def test_nonsensical_weekly_hours_cap_is_rejected(base_nurses: list[Nurse]) -> None:
    limits = LegalLimits(weekly_hours_cap=0)
    with pytest.raises(InvalidRosterInput, match="weekly_hours_cap must be at least 1"):
        validate_input(make_input(base_nurses, limits=limits))


def test_max_consecutive_days_out_of_range_is_rejected(
    base_nurses: list[Nurse],
) -> None:
    limits = LegalLimits(max_consecutive_days=8)
    with pytest.raises(
        InvalidRosterInput, match="max_consecutive_days must be between"
    ):
        validate_input(make_input(base_nurses, limits=limits))


def test_all_problems_are_reported_together(base_nurses: list[Nurse]) -> None:
    """Validation collects every problem, not just the first."""
    monday = TEST_WEEK_START + datetime.timedelta(days=1)
    bad = make_input(
        base_nurses,
        week_start=monday,
        requests=[DayOffRequest(nurse_name="Ghost", date=monday)],
    )
    with pytest.raises(InvalidRosterInput) as exc:
        validate_input(bad)
    assert len(exc.value.problems) >= 2


def test_solve_week_rejects_invalid_input(base_nurses: list[Nurse]) -> None:
    """solve_week validates before solving."""
    with pytest.raises(InvalidRosterInput):
        solve_week(make_input(base_nurses, carry_over={"Ghost": 1}))
