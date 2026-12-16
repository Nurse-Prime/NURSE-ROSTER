"""Pure data types for the nurse-roster engine.

No solver logic lives here, and nothing imports OR-Tools, so the vocabulary
stays usable anywhere.
"""

import datetime
from dataclasses import dataclass, field
from enum import Enum

from engine.config import STATUTORY_LIMITS, LegalLimits

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# One roster week runs Sunday (index 0) … Saturday (index 6). Defined once here
# and imported by every module that walks the week.
NUM_DAYS: int = 7


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------


class Rank(Enum):
    """Nurse classification that determines scheduling rules."""

    SRN = "SRN"  # Senior Registered Nurse — pre-set 4-7 schedule, not a solver variable
    RN = "RN"  # Registered Nurse — satisfies the RN-floor requirement (H3)
    EN = "EN"  # Enrolled Nurse — cannot satisfy H3 alone


class LeaveType(Enum):
    """The kinds of formal leave a nurse can be booked off for.

    All five make a day equally unavailable (H2). The distinction is kept
    because the in-charge accounts for them separately on the paper register
    and reads it back off the grid; no v1 rule branches on it.
    """

    ANNUAL = "annual"
    VACATION = "vacation"
    SICK = "sick"
    COMPASSIONATE = "compassionate"
    WORKSHOP = "workshop"


class ShiftState(Enum):
    """All possible states for a (nurse, day) decision slot.

    The properties encode the scheduling facts constraints need, so every
    rule reads them from one place.
    """

    AM = "Am"  # 07:00–13:00, morning half-day
    PM = "Pm"  # 13:00–19:00, afternoon half-day
    FULL = "7-7"  # 07:00–19:00, full day (12h total, 11h paid after unpaid lunch)
    FOUR_SEVEN = (
        "4-7"  # SRN only, 07:00–16:00 office hours; outside floor count (spec §2)
    )
    REST = "D"  # rest day chosen by the engine
    REST_REQUESTED = "D(r)"  # rest day pinned by nurse request — hard constraint (H2)
    LEAVE = "Leave"  # formal leave — hard constraint (H2)

    @property
    def paid_hours(self) -> int:
        """Hours credited toward the weekly cap (H5)."""
        _table: dict["ShiftState", int] = {
            ShiftState.AM: 6,
            ShiftState.PM: 6,
            ShiftState.FULL: 11,
        }
        return _table.get(self, 0)

    @property
    def counts_morning(self) -> bool:
        """True if this state contributes a body to the morning coverage block."""
        return self in (ShiftState.AM, ShiftState.FULL)

    @property
    def counts_afternoon(self) -> bool:
        """True if this state contributes a body to the afternoon coverage block."""
        return self in (ShiftState.PM, ShiftState.FULL)

    @property
    def is_working(self) -> bool:
        """True if the nurse is on duty — used for consecutive-day counting (H7)."""
        return self in (
            ShiftState.AM,
            ShiftState.PM,
            ShiftState.FULL,
            ShiftState.FOUR_SEVEN,
        )


# ---------------------------------------------------------------------------
# Input types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Nurse:
    """One member of the team, as the engine needs to know her.

    Three fields on purpose: the roster collects nothing else about a person
    (checklist §6). ``rank`` is the only field a hard rule reads (H3, and the
    SRN's pre-set 4-7, spec §1). ``is_midwife`` is carried but unused in v1
    (spec §9). ``name`` keys the grid and the history inside the engine; the
    application maps it from the nurse's row (decision 020).
    """

    name: str
    rank: Rank
    is_midwife: bool = True  # default true per spec §1 inputs table


@dataclass(frozen=True)
class DayOffRequest:
    """A D(r) pin — the engine cannot place any shift on this date (H2)."""

    nurse_name: str
    date: datetime.date


@dataclass(frozen=True)
class LeaveEntry:
    """Formal leave — unavailable for the whole range, tracked separately from D(r)."""

    nurse_name: str
    start: datetime.date
    end: datetime.date  # inclusive
    leave_type: LeaveType


@dataclass(frozen=True)
class DoublePayHistory:
    """One nurse's double-pay record, the S16 rotation input (spec §1, S16).

    Over the caller's lookback window. Never entered by hand: derived from
    stored weeks; an absent name has no record and sits at the team average.
    """

    hours: int  # paid hours worked on Sundays and public holidays
    weeks: int  # stored weeks she appears in


@dataclass(frozen=True)
class WeekHistory:
    """What the stored weeks contribute to one week's solve (spec §1, decision 019).

    Derived by the application layer, never entered by hand, except the
    carry-over streak answered at onboarding (spec §10). The defaults are the
    cold-start state; an absent name means zero / unknown / not teed.
    """

    # Trailing consecutive-work days as of the previous Saturday (0–6).
    carry_over: dict[str, int] = field(default_factory=dict)
    # True per nurse when the previous Saturday was a 7-7 (H9 seam input).
    prev_saturday_full: dict[str, bool] = field(default_factory=dict)
    # Per-nurse double-pay record (S16, decision 042).
    double_pay_history: dict[str, DoublePayHistory] = field(default_factory=dict)
    # True per nurse when the previous week ended Fri+Sat off — the teed-up
    # half of an S17 weekend-off block.
    prev_weekend_rest: dict[str, bool] = field(default_factory=dict)
    # Completed weekend-offs per nurse in the lookback window (S17).
    weekend_off_history: dict[str, int] = field(default_factory=dict)
    # Self-calibrated overdue-rotation facts (the S16/S17 overdue warnings).
    # None/empty: no basis yet to judge "overdue".
    sunday_cycle_weeks: int | None = None
    weeks_since_full_sunday: dict[str, int] = field(default_factory=dict)
    weekend_off_cycle_weeks: int | None = None
    weeks_since_weekend_off: dict[str, int] = field(default_factory=dict)
    # True when no stored week precedes this one: the unit's first roster
    # (H7 handover exemption, decision 040).
    handover: bool = False


@dataclass
class RosterInput:
    """Everything the solver needs to generate one week's roster.

    ``week_start`` must be a Sunday; the week runs Sun–Sat. ``history`` is
    what the stored weeks contribute, defaulting to cold start. ``limits`` is
    the fixed legal envelope and defaults to STATUTORY_LIMITS; there is no
    per-facility coverage setting (decision 026).
    """

    week_start: datetime.date
    nurses: list[Nurse]
    requests: list[DayOffRequest]
    leave: list[LeaveEntry]
    limits: LegalLimits = STATUTORY_LIMITS
    history: WeekHistory = field(default_factory=WeekHistory)
    # Standing short-staffed declaration (decision 027): relaxes H3/H4 into
    # minimised, warned shortfalls. Never on by default; the facility opts in
    # once, in settings, after reading the indirect-supervision condition.
    allow_short_staffed: bool = False
    # Day indexes (0 = Sunday … 6) of the week's public holidays. Staffed like
    # any day; paid double, so premium days for S15/S16 (decision 042).
    holidays: frozenset[int] = frozenset()


# ---------------------------------------------------------------------------
# Output types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SolveStats:
    """How the two-phase search ran: facts about the run, not the roster (spec §7).

    Statuses are CP-SAT status names. ``objective`` is phase B's score and
    ``best_bound`` its proven lower bound; their gap is how far the returned
    roster provably might sit from the best arrangement. Both are None when
    phase B produced no solution of its own. Transient like ``quality_note``:
    never persisted, since a stored week's durable facts are all derivable
    from the grid (decision 028).
    """

    phase_a_status: str
    phase_b_status: str
    wall_time_s: float
    objective: int | None
    best_bound: int | None


@dataclass(frozen=True)
class BlockCoverage:
    """Coverage summary for one half-day block (morning or afternoon)."""

    staff_count: int
    rn_present: bool  # at least one RN on this block — the H3 guarantee
    at_floor: bool  # True when staff_count equals limits.coverage_floor — a warning
    # True when staff_count < floor: possible only under the declaration (decision 027)
    below_floor: bool = False


@dataclass
class RosterOutput:
    """The solver's successful result for one week.

    grid[nurse_name] is 7 ShiftStates, index 0 = Sunday … 6 = Saturday.
    ending_streak and ending_saturday_full become next week's history,
    closing the H7 and H9 seams automatically (spec §10).
    """

    week_start: datetime.date
    grid: dict[str, list[ShiftState]]
    weekly_hours: dict[str, int]
    ending_streak: dict[str, int]
    coverage: list[tuple[BlockCoverage, BlockCoverage]]
    warnings: list[str]
    # About the solve run, not the roster: set only when the search was cut
    # short in a way that matters. Not derivable from the grid, so shown once
    # at generation time and never persisted (spec §7, decision 028).
    quality_note: str | None = None
    # How the search ran. Transient for the same reason; the web layer logs it
    # so production search health is queryable after the fact (checklist §8).
    solve_stats: SolveStats | None = None

    @property
    def ending_saturday_full(self) -> dict[str, bool]:
        """True per nurse when Saturday is a 7-7: next week's H9 seam input.

        Derived from the grid rather than stored, so it can never disagree
        with it.
        """
        return {
            name: states[-1] == ShiftState.FULL for name, states in self.grid.items()
        }


# The machine-readable refusal vocabulary (decision 028). The web layer
# translates these keys (EN/AF); the engine's own ``reason`` stays the English
# fallback, so the two layers can never disagree about which refusal happened.
REASON_KEYS: frozenset[str] = frozenset(
    {
        "team_too_small",  # precheck: fewer than 2 x floor nurses
        "too_few_rns",  # precheck: fewer than 2 RNs on the floor
        "rn_supply_short",  # precheck: RN block-supply < 14 after leave
        "supply_short",  # precheck: total block-supply < floor x 14
        "no_rn_on_team",  # declared precheck: zero RNs — refused even declared
        "supply_short_declared",  # declared precheck: supply < 14 (1/block)
        "no_rn_on_day",  # scan: a day where no RN can work (pins/leave)
        "no_rn_on_day_carry",  # scan: ... because of carry-over streaks
        "floor_short_on_day",  # scan: a day below the staffing floor
        "floor_short_on_day_carry",  # scan: ... because of carry-over streaks
        "solo_collision",  # one nurse's own rules collide (probe)
        "generic",  # honest team-level fallback
    }
)


@dataclass(frozen=True)
class InfeasibleResult:
    """Returned when no roster can satisfy all hard constraints.

    The engine never silently emits a broken roster; it returns this instead.
    ``reason`` is plain language for the nurse-in-charge; ``reason_key`` and
    ``reason_params`` are the same refusal as machine-readable facts, so the
    web layer can re-render it in the reader's language (decision 028).
    """

    reason: str
    failing_constraint: str  # e.g. "H3", "H4" — references the spec directly
    failing_day: datetime.date | None  # first day where the constraint fails, if known
    reason_key: str = "generic"  # one of REASON_KEYS — the web layer's i18n handle
    reason_params: dict[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Reject a refusal whose key the web layer could not translate.

        A typo'd key would fall through to the English fallback, a quiet
        failure for an Afrikaans reader; tests/test_i18n.py checks both sides.
        """
        if self.reason_key not in REASON_KEYS:
            raise ValueError(f"Unknown reason_key: {self.reason_key!r}")
