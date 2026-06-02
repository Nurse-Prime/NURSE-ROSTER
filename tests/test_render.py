"""Smoke tests for the text renderer (M7).

Formatting is presentation, not a correctness rule, so these assert the renderer
produces non-empty, plausible output for both result types — not an exact layout.
"""

import datetime

from engine.model import InfeasibleResult, RosterInput
from engine.render import render_roster
from engine.solver import solve_week


def test_render_roster_output_is_readable(valid_input: RosterInput) -> None:
    text = render_roster(solve_week(valid_input))
    assert isinstance(text, str)
    assert text.strip() != ""
    assert "Coverage" in text
    assert "RN_1" in text  # a nurse from the base pool shows up in the grid


def test_render_infeasible_explains_the_failure() -> None:
    result = InfeasibleResult(
        reason="No RN can work on Sunday.",
        failing_constraint="H3",
        failing_day=datetime.date(2026, 5, 31),
    )
    text = render_roster(result)
    assert text.strip() != ""
    assert "H3" in text
    assert "cannot be staffed" in text
