"""Tests for app.last_off: the one formula that turns a last-off date into a count."""

from datetime import date

from app.last_off import LastOff, is_current, seam_before, streak_on
from engine import STATUTORY_LIMITS

SAT_5 = date(2026, 12, 5)


def test_a_date_counts_days_up_to_the_seam():
    assert streak_on(LastOff(SAT_5, date(2026, 12, 2)), SAT_5) == 3  # Wed → 3


def test_saturday_and_new_here_are_zero():
    assert streak_on(LastOff(SAT_5, SAT_5), SAT_5) == 0


def test_longer_ago_is_the_legal_cap():
    assert (
        streak_on(LastOff(SAT_5, None), SAT_5) == STATUTORY_LIMITS.max_consecutive_days
    )


def test_a_stale_answer_only_ever_counts_higher():
    # Answered for Sat 5 Dec, read for Sat 12 Dec: Wed 2 Dec is 10 days back → capped.
    assert streak_on(LastOff(SAT_5, date(2026, 12, 2)), date(2026, 12, 12)) == 6


def test_an_answer_about_a_later_saturday_counts_as_the_cap():
    # Planned week moved back (a week deleted): Sat 5 Dec says nothing about Sat 28 Nov.
    assert (
        streak_on(LastOff(SAT_5, SAT_5), date(2026, 11, 28))
        == STATUTORY_LIMITS.max_consecutive_days
    )


def test_current_only_for_the_same_seam():
    assert is_current(LastOff(SAT_5, None), SAT_5)
    assert not is_current(LastOff(SAT_5, None), date(2026, 12, 12))
    assert not is_current(None, SAT_5)


def test_seam_before_is_the_saturday_before_the_week():
    assert seam_before(date(2026, 12, 6)) == SAT_5
