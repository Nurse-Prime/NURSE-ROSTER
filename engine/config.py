"""The legal envelope: Namibian Labour Act limits, in one place.

Every rule that needs a legal number reads :data:`STATUTORY_LIMITS` rather than
repeating a literal (checklist §1: configuration is data). Nothing here is a
facility setting; the only thing a facility may declare is short-staffed mode,
which relaxes our own safety floors H3/H4 (decision 027) and never the law.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class LegalLimits:
    """The statutory envelope, identical for every facility.

    The defaults are the law and real callers never set them. Tests construct
    tighter limits to exercise H5/H7, or a lower ``coverage_floor`` for a
    small-team edge case (``RosterInput(limits=...)``).
    """

    # Labour Act 11 of 2007, emergency-healthcare provisions
    weekly_hours_cap: int = 60  # max paid hours per nurse per week (H5)
    max_consecutive_days: int = 6  # 36h rest rule reduces to this in day-shift (H7)

    # Staffing floor per block, every day (H4). Fixed law, not configuration
    # (decision 026): a team that cannot sustain it is refused, never worked harder.
    coverage_floor: int = 3


# The single source of truth for the legal envelope; no input or flag can relax it.
STATUTORY_LIMITS = LegalLimits()
