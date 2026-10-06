"""The solver doubles in tests/fakes.py are themselves under test.

They stand in for the engine across the web and service suites (decision 016),
so a silent change in their shape would move every assertion written against
them. These tests pin what the doubles promise: the engine's front door is
kept, the recording is replayed for the seeded team, the template honours pins
and the standard-week counts, and the derived facts come out consistent.
"""

import datetime
import json

import pytest

from engine import (
    InfeasibleResult,
    InvalidRosterInput,
    Nurse,
    Rank,
    RosterInput,
    RosterOutput,
    ShiftState,
)
from engine.constraints import H10_COUNTS_BY_WORKABLE_DAYS
from engine.model import DayOffRequest, LeaveEntry, LeaveType
from tests import fakes
from tests.conftest import TEST_WEEK_START, make_input
from tests.seed import SEED_TEAM, SEED_WEEK

_DAY = datetime.timedelta(days=1)
_WEEK = datetime.timedelta(days=7)

_SEED_NURSES = sorted(
    (Nurse(name=name, rank=Rank(rank)) for name, rank in SEED_TEAM),
    key=lambda n: n.name,
)


def test_replay_returns_the_recorded_grid_for_the_seed_team() -> None:
    recording = json.loads(fakes.FIXTURE.read_text())
    result = fakes.replay_solver(make_input(_SEED_NURSES, week_start=SEED_WEEK))
    assert isinstance(result, RosterOutput)
    assert {n: [s.value for s in st] for n, st in result.grid.items()} == recording[
        "grid"
    ]
    assert result.weekly_hours["RN1"] == 40  # the real engine's standard week
    assert result.weekly_hours["SRN1"] == 0  # 4-7 is outside the floor count


def test_replay_adjusts_the_week_and_carries_the_streak() -> None:
    later = SEED_WEEK + _WEEK
    result = fakes.replay_solver(
        make_input(_SEED_NURSES, week_start=later, carry_over={"RN1": 3})
    )
    assert isinstance(result, RosterOutput)
    assert result.week_start == later
    # The engine's rule: the carried streak grows through worked days and
    # resets on any rest, so the week's own tail decides the ending.
    expected = 3
    for state in result.grid["RN1"]:
        expected = expected + 1 if state.is_working else 0
    assert result.ending_streak["RN1"] == expected


def test_pins_fall_through_to_the_template_and_are_honoured() -> None:
    monday = TEST_WEEK_START + _DAY
    result = fakes.replay_solver(
        make_input(
            _SEED_NURSES,
            requests=[DayOffRequest("RN1", monday)],
            leave=[LeaveEntry("EN1", TEST_WEEK_START, TEST_WEEK_START, LeaveType.SICK)],
        )
    )
    assert isinstance(result, RosterOutput)
    assert result.grid["RN1"][1] is ShiftState.REST_REQUESTED
    assert result.grid["EN1"][0] is ShiftState.LEAVE
    # H10 for six workable days is still the standard 2 full + 3 half.
    fulls = sum(s is ShiftState.FULL for s in result.grid["RN1"])
    halves = sum(s in (ShiftState.AM, ShiftState.PM) for s in result.grid["RN1"])
    assert (fulls, halves) == H10_COUNTS_BY_WORKABLE_DAYS[6]


def test_template_gives_every_floor_nurse_the_standard_counts() -> None:
    team = [Nurse("SRN", Rank.SRN)] + [Nurse(f"N{i}", Rank.RN) for i in range(6)]
    result = fakes.template_solver(make_input(team))
    assert isinstance(result, RosterOutput)
    for nurse in team[1:]:
        states = result.grid[nurse.name]
        assert sum(s is ShiftState.FULL for s in states) == 2
        assert sum(s in (ShiftState.AM, ShiftState.PM) for s in states) == 3
        assert sum(s is ShiftState.REST for s in states) == 2
        assert result.weekly_hours[nurse.name] == 40
    assert result.grid["SRN"][1:6] == [ShiftState.FOUR_SEVEN] * 5
    assert len(result.coverage) == 7


def test_template_is_deterministic() -> None:
    team = [Nurse(f"RN{i}", Rank.RN) for i in range(2)] + [
        Nurse(f"EN{i}", Rank.EN) for i in range(5)
    ]
    first = fakes.template_solver(make_input(team))
    second = fakes.template_solver(make_input(team))
    assert isinstance(first, RosterOutput) and isinstance(second, RosterOutput)
    assert first.grid == second.grid


def test_doubles_keep_the_engines_front_door() -> None:
    """A too-small team is refused by the real precheck, with its real reason
    key; a malformed input raises the real validation error."""
    tiny = fakes.replay_solver(make_input([Nurse("A", Rank.RN)]))
    assert isinstance(tiny, InfeasibleResult)
    assert tiny.reason_key == "team_too_small"
    with pytest.raises(InvalidRosterInput):
        fakes.template_solver(
            make_input(_SEED_NURSES, week_start=TEST_WEEK_START.replace(day=1))
        )


def test_refusing_returning_and_timing_out() -> None:
    refusal = InfeasibleResult(reason="no", failing_constraint="H3", failing_day=None)
    assert fakes.refusing(refusal)(make_input(_SEED_NURSES)) is refusal

    canned = fakes.template_solver(make_input(_SEED_NURSES))
    assert isinstance(canned, RosterOutput)
    later = SEED_WEEK + _WEEK
    replayed = fakes.returning(canned)(make_input(_SEED_NURSES, week_start=later))
    assert isinstance(replayed, RosterOutput)
    assert replayed.week_start == later and replayed.grid == canned.grid

    with pytest.raises(Exception, match="ran out"):
        fakes.timing_out("ran out of time")(make_input(_SEED_NURSES))


def test_seed_team_matches_the_recording() -> None:
    """The recording was made for the team conftest seeds — nothing else."""
    recording = json.loads(fakes.FIXTURE.read_text())
    assert fakes.team_key(_SEED_NURSES) == recording["team"]
    assert recording["week_start"] == SEED_WEEK.isoformat()


def test_make_input_still_builds_a_roster_input() -> None:
    assert isinstance(make_input(_SEED_NURSES), RosterInput)
