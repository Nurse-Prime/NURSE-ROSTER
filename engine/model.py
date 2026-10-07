"""Pure data types for the nurse-roster engine.

No solver logic lives here — this module only describes shapes (what things ARE).
It has zero imports from OR-Tools so the vocabulary stays usable anywhere.
"""

import datetime
from dataclasses import dataclass, field
from enum import Enum

from engine.config import STATUTORY_LIMITS, LegalLimits

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# One roster week runs Sunday (index 0) … Saturday (index 6). A fixed structural
# fact of the domain, so it lives with the data vocabulary and is imported by
# every module that walks the week (constraints, objective, solver, pins) — one
# definition, never repeated.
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

    All five make a day equally unavailable — the engine treats them
    identically when pinning cells (H2). The distinction is kept because the
    in-charge accounts for them separately on the paper register, and it is
    what the grid shows her when she reads a rest day back. No scheduling rule
    branches on the type in v1.
    """

    ANNUAL = "annual"
    VACATION = "vacation"
    SICK = "sick"
    COMPASSIONATE = "compassionate"
    WORKSHOP = "workshop"


class ShiftState(Enum):
    """All possible states for a (nurse, day) decision slot.

    Properties on each member encode the scheduling facts that constraints need,
    so every rule reads from one place rather than repeating lookup tables.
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

    Deliberately three fields: the roster only ever asks "who is she, what may
    she legally do, and is she a midwife" — so nothing else about a real person
    is collected or stored (checklist §6 T1, "collect only the data you
    actually need"). ``name`` is the identity everywhere: it keys the grid, the
    carry-over streaks, and the week seam across stored weeks, which is why
    renaming a nurse migrates her name through past rosters rather than
    creating a new person (see ``app.store.rename_nurse``).

    ``rank`` is the only field any hard rule reads — it decides who satisfies
    the RN floor (H3) and who is exempt from the decision variables at all
    (the SRN's 4-7 is pre-set, spec §1). ``is_midwife`` is carried but unused
    by v1's rules: the maternity midwife floor is parked until maternity is
    big enough to roster on its own (spec §9).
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
class SundayHistory:
    """One nurse's recent Sunday record — the S16 rotation input (spec §1).

    Counts are over the caller's lookback window (the service reads the last 4
    stored weeks). Never entered by hand: derived from stored weeks, absent =
    zero history (cold start rotates freely).
    """

    fulls: int  # Sundays worked as 7-7 in the window
    halves: int  # Sundays worked as Am or Pm in the window


@dataclass(frozen=True)
class WeekHistory:
    """What the stored weeks contribute to one week's solve (spec §1).

    Every field is derived from earlier stored rosters by the application
    layer — never entered by hand, except the carry-over streak a nurse the
    tool has never rostered answers at onboarding (spec §10). The defaults are
    the documented cold-start state: nothing known, every rotation free.

    The first two fields shape the roster itself (H7 across the seam, H9's
    Saturday-to-Sunday pair); the next three steer the objective (S16, S17);
    the last four feed only the two overdue-rotation warnings, never the
    search. An absent name means zero / unknown / not teed, throughout.
    """

    # Trailing consecutive-work days as of the previous Saturday (0–6).
    carry_over: dict[str, int] = field(default_factory=dict)
    # True per nurse when the previous Saturday was a 7-7 (H9 seam input).
    prev_saturday_full: dict[str, bool] = field(default_factory=dict)
    # Per-nurse recent Sunday record (S16).
    sunday_history: dict[str, SundayHistory] = field(default_factory=dict)
    # True per nurse when the previous week ended Fri+Sat off — the teed-up
    # half of an S17 weekend-off block.
    prev_weekend_rest: dict[str, bool] = field(default_factory=dict)
    # Completed weekend-offs per nurse in the lookback window (S17).
    weekend_off_history: dict[str, int] = field(default_factory=dict)
    # Self-calibrated overdue-rotation facts (design 2026-09-09-rotation-
    # fairness-design.md §3-§4). None/empty: no basis yet to judge "overdue".
    sunday_cycle_weeks: int | None = None
    weeks_since_full_sunday: dict[str, int] = field(default_factory=dict)
    weekend_off_cycle_weeks: int | None = None
    weeks_since_weekend_off: dict[str, int] = field(default_factory=dict)


@dataclass
class RosterInput:
    """Everything the solver needs to generate one week's roster.

    week_start must be a Sunday; the week runs Sun–Sat (spec §scope).
    ``history`` is what the stored weeks contribute (:class:`WeekHistory`);
    its default is the cold-start state.

    limits holds the fixed legal envelope (including the staffing floor,
    H4) and defaults to STATUTORY_LIMITS — real callers never override it,
    so the law applies automatically (see engine.config.LegalLimits). There
    is no per-facility "config" left: the 2026-07-14 standard-week ruling
    removed the configurable coverage target, and the floor is now fixed
    law rather than a per-facility setting.
    """

    week_start: datetime.date
    nurses: list[Nurse]
    requests: list[DayOffRequest]
    leave: list[LeaveEntry]
    limits: LegalLimits = STATUTORY_LIMITS
    history: WeekHistory = field(default_factory=WeekHistory)
    # Standing short-staffed declaration (rulings D2/D3, 2026-07-17): relaxes
    # H3/H4 into phase-A-minimized warned shortfalls. NEVER defaults on — the
    # facility opts in once, in settings, after reading the indirect-
    # supervision condition (2026-07-18 ruling).
    allow_short_staffed: bool = False


# ---------------------------------------------------------------------------
# Output types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SolveStats:
    """How the two-phase search actually ran — facts about the solve run,
    not the roster (spec §7; added 2026-07-16 after measured production decay).

    Statuses are CP-SAT status names ("OPTIMAL", "FEASIBLE", "UNKNOWN").
    ``objective`` is phase B's returned score and ``best_bound`` its proven
    lower bound — equal once optimality is proven; their gap is how far the
    returned roster *provably* might sit from the best arrangement. Both are
    None when phase B produced no solution of its own (the phase-A fallback).
    Transient like ``quality_note``: never persisted, because a stored week's
    durable facts are all derivable from the grid — these describe one run.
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
    # True when staff_count < floor (rulings D2/D3, 2026-07-17) — short-staffed fact
    below_floor: bool = False


@dataclass
class RosterOutput:
    """The solver's successful result for one week.

    grid[nurse_name] is a list of 7 ShiftStates, index 0 = Sunday … 6 = Saturday.
    coverage[day_index] is a (morning, afternoon) pair of BlockCoverage.
    ending_streak[nurse_name] is the count of consecutive working days as of
    Saturday — it becomes next week's incoming carry_over, closing the week seam
    automatically (spec §10).
    ending_saturday_full (property) is True per nurse when this week's Saturday
    is a 7-7 — it becomes next week's prev_saturday_full, closing the H9 seam
    the same way ending_streak closes H7's.
    """

    week_start: datetime.date
    grid: dict[str, list[ShiftState]]
    weekly_hours: dict[str, int]
    ending_streak: dict[str, int]
    coverage: list[tuple[BlockCoverage, BlockCoverage]]
    warnings: list[str]
    # About the solve RUN, not the roster: set only when the search was cut
    # short in a way that matters (counts unproven, or arrangement unpolished).
    # Unlike warnings it is not derivable from the grid, so it is shown once
    # at generation time and never persisted (spec §7).
    quality_note: str | None = None
    # How the search ran (phase statuses, objective vs proven bound, wall time).
    # Transient for the same reason as quality_note; the web layer logs it so
    # production search health is queryable after the fact (checklist §8).
    solve_stats: SolveStats | None = None

    @property
    def ending_saturday_full(self) -> dict[str, bool]:
        """True per nurse when Saturday is a 7-7 — next week's H9 seam input.

        Derived from the grid rather than stored, so it can never disagree
        with it.
        """
        return {
            name: states[-1] == ShiftState.FULL for name, states in self.grid.items()
        }


# The machine-readable refusal vocabulary. The web layer translates these keys
# (EN/AF); the engine's own ``reason`` stays the English fallback, so the two
# layers can never disagree about *which* refusal happened, only phrase it.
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

    The engine never silently emits a broken roster — it returns this instead.
    reason is a plain-language message suitable for showing to the nurse-in-charge.
    reason_key/reason_params are the same refusal as machine-readable facts, so
    the web layer can re-render it in the reader's language (reason stays the
    English fallback).
    """

    reason: str
    failing_constraint: str  # e.g. "H3", "H4" — references the spec directly
    failing_day: datetime.date | None  # first day where the constraint fails, if known
    reason_key: str = "generic"  # one of REASON_KEYS — the web layer's i18n handle
    reason_params: dict[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Reject a refusal whose key the web layer could not translate.

        A typo'd key would silently fall through to the English fallback and
        an Afrikaans reader would get an untranslated refusal — a quiet
        failure. Failing loudly at construction keeps the engine's vocabulary
        and the i18n catalog in step (both are checked by tests/test_i18n.py).
        """
        if self.reason_key not in REASON_KEYS:
            raise ValueError(f"Unknown reason_key: {self.reason_key!r}")
