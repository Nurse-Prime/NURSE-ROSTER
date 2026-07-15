from dataclasses import dataclass


@dataclass(frozen=True)
class LegalLimits:
    """The statutory envelope — fixed law, identical for every facility.

    The defaults *are* the law; real callers never set these (the engine fills
    :data:`STATUTORY_LIMITS` by default). Tests may construct tighter limits to
    exercise H5/H7, or a lower ``coverage_floor`` to exercise a small-team edge
    case — the documented test-only override path (see ``RosterInput(limits=...)``).
    """

    # Labour Act 11 of 2007, emergency-healthcare provisions
    weekly_hours_cap: int = 60  # max paid hours per nurse per week (H5)
    max_consecutive_days: int = 6  # 36h rest rule reduces to this in day-shift (H7)

    # Staffing floor: >= 3 staff per block, every day (H4). Fixed law since the
    # 2026-07-14 standard-week ruling — there is no configurable demand left;
    # a team that cannot sustain 3 is refused, never worked harder (spec H4).
    coverage_floor: int = 3


# The single source of truth for the legal envelope. Every real roster uses this;
# it lives in code, with no input, column, or flag that can relax it.
STATUTORY_LIMITS = LegalLimits()
