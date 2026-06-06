"""Tests for web.display — the shift→appearance mapping and the hours label.

Pure presentation helpers, so these are fast unit tests with no database. The
hours-label cases pin down the SRN fix: a 4-7-only week reads as "office", not a
misleading "0" (build-plan: SRN role varies by facility).
"""

from engine import ShiftState
from web.display import cell_style, legend, roster_rows


def test_cell_style_covers_every_shift_state() -> None:
    # Every ShiftState must have a style — a missing one should raise, not blank.
    for state in ShiftState:
        style = cell_style(state)
        assert style.css_class and style.label_key and style.title_key


def test_legend_lists_every_style() -> None:
    assert len(legend()) == len(list(ShiftState))


def test_worked_nurse_shows_paid_hours() -> None:
    schedule = [ShiftState.FULL, ShiftState.AM] + [ShiftState.REST] * 5
    rows = roster_rows({"RN1": schedule}, {"RN1": 17})
    assert rows[0].hours_label == "17"


def test_office_srn_shows_office_not_zero() -> None:
    # A 4-7-only week credits 0 paid hours; show "office", not a misleading "0".
    schedule = [ShiftState.REST] + [ShiftState.FOUR_SEVEN] * 5 + [ShiftState.REST]
    rows = roster_rows({"SRN1": schedule}, {"SRN1": 0})
    assert rows[0].hours_label == "office"


def test_fully_idle_week_shows_zero() -> None:
    rows = roster_rows({"X": [ShiftState.LEAVE] * 7}, {"X": 0})
    assert rows[0].hours_label == "0"
