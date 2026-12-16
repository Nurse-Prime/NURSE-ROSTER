"""Warning generation for RosterOutput (spec §7).

generate_warnings() is the single entry point. It derives all advisory messages
from the solved grid, hours, and coverage data — no solver logic here.
"""

from engine.config import STATUTORY_LIMITS
from engine.constraints import workable_days
from engine.double_pay import (
    SUNDAY,
    behind_hours,
    premium_credit_hours,
    premium_days,
    surplus_hours,
)
from engine.model import NUM_DAYS, BlockCoverage, ShiftState, WeekHistory

# H10 standard week: 2 full (22h) + 3 half (18h) = 40h (spec H10).
_STANDARD_HOURS: int = 40
_STANDARD_FULLS: int = 2
_STANDARD_HALVES: int = 3

# Working-day gap (from team average) that triggers a fairness flag.
_FAIRNESS_THRESHOLD: float = 2.0

# How far past a team's own derived cadence a nurse must be before she is
# flagged overdue (the S16/S17 overdue warnings). A proposed default: adjust if
# it fires too eagerly or too rarely against real stored data.
OVERDUE_MARGIN: float = 1.5

_WEEKDAYS: tuple[str, ...] = (
    "Sunday",
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
)

_DAY_NAMES: tuple[str, ...] = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")
_BLOCK_NAMES: tuple[str, str] = ("morning", "afternoon")


def coverage_summary(
    grid: dict[str, list[ShiftState]],
    rn_names: set[str],
    srn_name: str,
    floor: int,
) -> list[tuple[BlockCoverage, BlockCoverage]]:
    """Per-day (morning, afternoon) staff counts + RN presence from a grid (spec §7).

    The one place coverage is computed: the solver at generate time and the
    web from a stored grid at view time, so it is never persisted. The SRN
    sits outside the floor count (spec §1); a name no longer in ``rn_names``
    still counts as staff, just not toward RN presence.
    """
    coverage: list[tuple[BlockCoverage, BlockCoverage]] = []
    for d in range(NUM_DAYS):
        morning_count = 0
        morning_rn = False
        afternoon_count = 0
        afternoon_rn = False

        for name, schedule in grid.items():
            if name == srn_name:
                continue  # SRN excluded from floor count
            state = schedule[d]
            if state.counts_morning:
                morning_count += 1
                if name in rn_names:
                    morning_rn = True
            if state.counts_afternoon:
                afternoon_count += 1
                if name in rn_names:
                    afternoon_rn = True

        coverage.append(
            (
                BlockCoverage(
                    staff_count=morning_count,
                    rn_present=morning_rn,
                    at_floor=morning_count == floor,
                    below_floor=morning_count < floor,
                ),
                BlockCoverage(
                    staff_count=afternoon_count,
                    rn_present=afternoon_rn,
                    at_floor=afternoon_count == floor,
                    below_floor=afternoon_count < floor,
                ),
            )
        )
    return coverage


def generate_warnings(
    grid: dict[str, list[ShiftState]],
    weekly_hours: dict[str, int],
    coverage: list[tuple[BlockCoverage, BlockCoverage]],
    srn_name: str,
    rn_names: set[str],
    *,
    history: WeekHistory | None = None,
    holidays: frozenset[int] = frozenset(),
) -> list[str]:
    """Produce human-readable advisory messages from a solved roster (spec §7).

    ``rn_names`` is required, not defaulted: a silently empty set would
    suppress the H9 pair warnings without saying so. ``history`` is what the
    stored weeks contribute (spec §1): its H9 seam flag is needed to warn a
    Saturday-to-Sunday pair, and its cadence facts drive the two
    overdue-rotation warnings (S16/S17). Absent, the cold-start state applies
    and neither kind can fire.
    """
    history = history or WeekHistory()
    warnings: list[str] = []
    if history.handover:
        _warn_inherited_overrun(
            warnings,
            grid,
            srn_name,
            history.carry_over,
            STATUTORY_LIMITS.max_consecutive_days,
        )
    _warn_rn_less_blocks(warnings, coverage)
    _warn_short_blocks(warnings, coverage)
    _warn_floor_blocks(warnings, coverage)
    _warn_split_rest(warnings, grid, srn_name)
    _warn_full_pairs(warnings, grid, rn_names, history.prev_saturday_full)
    _warn_ot(warnings, weekly_hours, srn_name)
    _warn_nonstandard_week(warnings, grid, srn_name, history.carry_over)
    _warn_premium_duty(warnings, grid, srn_name, holidays)
    _warn_fairness(warnings, grid, srn_name)
    _warn_behind_double_pay(warnings, grid, srn_name, history, holidays)
    _warn_overdue_weekend_off(
        warnings,
        srn_name,
        history.weekend_off_cycle_weeks,
        history.weeks_since_weekend_off,
    )
    return warnings


def _warn_inherited_overrun(
    warnings: list[str],
    grid: dict[str, list[ShiftState]],
    srn_name: str,
    carry_over: dict[str, int],
    max_consecutive: int,
) -> None:
    """Name each carried-in run a handover week continues past the limit.

    Decision 040: on a unit's first roster an inherited run may continue only
    as far as staffing forces; the matron must see the tool ending the old
    roster's run, not starting one.
    """
    for name, schedule in grid.items():
        streak = carry_over.get(name, 0)
        if name == srn_name or streak <= 0:
            continue
        over: list[int] = []
        d = 0
        while d < NUM_DAYS and schedule[d].is_working:
            if streak + d + 1 > max_consecutive:
                over.append(d)
            d += 1
        if over and d < NUM_DAYS:
            days = ", ".join(_DAY_NAMES[i] for i in over)
            warnings.append(
                f"{name}: works {days} past the legal 6 days in a row — a run "
                "carried in from the previous roster, continued only because "
                f"this week could not be staffed otherwise; first day off: "
                f"{_DAY_NAMES[d]}"
            )


def _warn_split_rest(
    warnings: list[str],
    grid: dict[str, list[ShiftState]],
    srn_name: str,
) -> None:
    """Name every engine-created rest split (H8's forced-split exemption, decision 027).

    Derivable from the grid alone: a split is more off-blocks than the nurse's
    own pins form, exactly the allowance ``add_h8`` enforces. Her own split
    requests are her choice (H2) and are never warned; the SRN's fixed
    Sun/Sat rest is not a decision.
    """
    off_states = (ShiftState.REST, ShiftState.REST_REQUESTED, ShiftState.LEAVE)
    pin_states = (ShiftState.REST_REQUESTED, ShiftState.LEAVE)
    for name in sorted(grid):
        if name == srn_name:
            continue
        schedule = grid[name]
        off = [s in off_states for s in schedule]
        pinned = [s in pin_states for s in schedule]
        off_blocks = sum(
            1 for d, o in enumerate(off) if o and (d == 0 or not off[d - 1])
        )
        pin_blocks = sum(
            1 for d, p in enumerate(pinned) if p and (d == 0 or not pinned[d - 1])
        )
        if off_blocks <= max(1, pin_blocks):
            continue
        days = ", ".join(_DAY_NAMES[d] for d, o in enumerate(off) if o)
        warnings.append(
            f"{name}: rest days are split this week ({days}) — the only way "
            "to staff this week legally; each single rest day still gives "
            "the legal 36 continuous hours of rest"
        )


def _warn_floor_blocks(
    warnings: list[str],
    coverage: list[tuple[BlockCoverage, BlockCoverage]],
) -> None:
    """Flag blocks sitting at the legal staffing minimum (H4).

    There is no coverage target (decision 026), only the fact that a block is
    running at the floor with zero slack. ``coverage`` already carries each
    block's ``at_floor`` fact, so this needs no floor value of its own.
    """
    for d, (morning, afternoon) in enumerate(coverage):
        if morning.at_floor:
            warnings.append(
                f"{_DAY_NAMES[d]} morning: {morning.staff_count} staff"
                " (at the legal minimum)"
            )
        if afternoon.at_floor:
            warnings.append(
                f"{_DAY_NAMES[d]} afternoon: {afternoon.staff_count} staff"
                " (at the legal minimum)"
            )


def _warn_full_pairs(
    warnings: list[str],
    grid: dict[str, list[ShiftState]],
    rn_names: set[str],
    prev_saturday_full: dict[str, bool],
) -> None:
    """Name every RN back-to-back full pair, in-week and across the seam (spec H9).

    A seam pair (last Saturday's 7-7 followed by this Sunday's) is invisible
    in this grid alone, so ``prev_saturday_full`` carries it in.
    """
    for name in sorted(rn_names & grid.keys()):
        schedule = grid[name]
        if prev_saturday_full.get(name, False) and schedule[0] is ShiftState.FULL:
            warnings.append(
                f"{name}: full days last Sat+Sun back-to-back — the only "
                "legal arrangement with this week's RN cover"
            )
        for d in range(NUM_DAYS - 1):
            if schedule[d] is ShiftState.FULL and schedule[d + 1] is ShiftState.FULL:
                warnings.append(
                    f"{name}: full days {_DAY_NAMES[d]}+{_DAY_NAMES[d + 1]} "
                    "back-to-back — the only legal arrangement with this "
                    "week's RN cover"
                )


def _warn_ot(
    warnings: list[str],
    weekly_hours: dict[str, int],
    srn_name: str,
) -> None:
    """Report any floor nurse working above the 40h standard weekly pattern."""
    for name, hours in sorted(weekly_hours.items()):
        if name == srn_name or hours <= _STANDARD_HOURS:
            continue
        ot = hours - _STANDARD_HOURS
        warnings.append(
            f"{name}: {hours}h this week ({ot}h above {_STANDARD_HOURS}h standard)"
        )


def _warn_nonstandard_week(
    warnings: list[str],
    grid: dict[str, list[ShiftState]],
    srn_name: str,
    carry_over: dict[str, int],
) -> None:
    """Flag any worked week that is not the standard 2-full/3-half mix (spec H10/§7).

    H10 is hard (decision 026), so a deviation here is always forced by D(r)
    pins or leave shortening her workable days, or by the 6-day limit on the
    run she carried in (decision 041) — never a shortfall absorbed into her
    hours. Zero-work weeks are skipped: an all-leave row already explains
    itself.
    """
    for name, schedule in sorted(grid.items()):
        if name == srn_name:
            continue
        fulls = sum(s == ShiftState.FULL for s in schedule)
        halves = sum(s in (ShiftState.AM, ShiftState.PM) for s in schedule)
        if fulls + halves == 0 or (fulls, halves) == (
            _STANDARD_FULLS,
            _STANDARD_HALVES,
        ):
            continue
        streak = carry_over.get(name, 0)
        pinned = {
            d
            for d, s in enumerate(schedule)
            if s in (ShiftState.REST_REQUESTED, ShiftState.LEAVE)
        }
        cause = "requested days off or leave"
        if workable_days(pinned, streak, STATUTORY_LIMITS) < NUM_DAYS - len(pinned):
            cause += f" and the 6-days-in-a-row limit ({streak} days carried in)"
        warnings.append(
            f"{name}: {fulls} full + {halves} half shifts this week"
            f" — shortened by {cause}"
        )


def _warn_premium_duty(
    warnings: list[str],
    grid: dict[str, list[ShiftState]],
    srn_name: str,
    holidays: frozenset[int],
) -> None:
    """List floor nurses working each premium day, for double-pay tracking (S3)."""
    for day in sorted(premium_days(holidays)):
        workers = sorted(
            name
            for name, schedule in grid.items()
            if name != srn_name and schedule[day].is_working
        )
        if not workers:
            continue
        label = (
            "Sunday duty"
            if day == SUNDAY
            else f"Public holiday duty ({_WEEKDAYS[day]})"
        )
        warnings.append(f"{label}: {', '.join(workers)}")


def _warn_fairness(
    warnings: list[str],
    grid: dict[str, list[ShiftState]],
    srn_name: str,
) -> None:
    """Flag nurses whose working-day count deviates >2 days from team average."""
    counts = {
        name: sum(1 for s in schedule if s.is_working)
        for name, schedule in grid.items()
        if name != srn_name
    }
    if not counts:
        return
    avg = sum(counts.values()) / len(counts)
    for name, days in sorted(counts.items()):
        gap = days - avg
        if abs(gap) > _FAIRNESS_THRESHOLD:
            direction = "above" if gap > 0 else "below"
            warnings.append(
                f"{name}: {days} working days this week"
                f" ({abs(gap):.1f} {direction} team average of {avg:.1f})"
            )


def _warn_rn_less_blocks(
    warnings: list[str],
    coverage: list[tuple[BlockCoverage, BlockCoverage]],
) -> None:
    """Every block with no RN, possible only for a declared facility (decision 027).

    The instruction names what the in-charge must arrange, not just the gap,
    and must reach the printed sheet the matron signs.
    """
    for d, day in enumerate(coverage):
        for block, cov in zip(_BLOCK_NAMES, day):
            if cov.staff_count and not cov.rn_present:
                warnings.append(
                    f"{_DAY_NAMES[d]} {block}: NO REGISTERED NURSE on this "
                    "block — before this shift runs, make sure a registered "
                    "nurse is in indirect supervision (on call, the matron, "
                    "or a senior RN of a nearby department)"
                )


def _warn_short_blocks(
    warnings: list[str],
    coverage: list[tuple[BlockCoverage, BlockCoverage]],
) -> None:
    """Every block below the legal floor, reachable only under the declaration
    (decision 027). Counts, not judgement."""
    for d, day in enumerate(coverage):
        for block, cov in zip(_BLOCK_NAMES, day):
            if cov.below_floor:
                warnings.append(
                    f"{_DAY_NAMES[d]} {block}: {cov.staff_count} staff — "
                    "below the legal staffing minimum (short-staffed mode)"
                )


def _warn_behind_double_pay(
    warnings: list[str],
    grid: dict[str, list[ShiftState]],
    srn_name: str,
    history: WeekHistory,
    holidays: frozenset[int],
) -> None:
    """Flag a floor nurse a full shift or more behind her double-pay share (S16).

    Not flagged when she works a Sunday or holiday this week (the rotation is
    already paying her back) or takes one off by leave or request (her choice).
    """
    floor = sorted(name for name in grid if name != srn_name)
    surplus = surplus_hours(history.double_pay_history, floor)
    premium = premium_days(holidays)
    for name in floor:
        hours = behind_hours(surplus[name])
        if hours is None:
            continue
        if any(premium_credit_hours(grid[name][day]) for day in premium):
            continue
        warnings.append(
            f"{name}: {hours}h behind on double-pay hours "
            "(Sundays and public holidays)"
        )


def _warn_overdue_weekend_off(
    warnings: list[str],
    srn_name: str,
    cycle_weeks: int | None,
    weeks_since: dict[str, int],
) -> None:
    """Flag a nurse well past this team's own cadence without a completed weekend off.

    Same cadence and suppression rules as ``_warn_overdue_sunday``, but a
    completed block can never be confirmed from this week's grid alone (it
    needs next week's Sun+Mon too, spec S17), so there is no this-week reset
    check here; ``weeks_since`` is trusted as computed.
    """
    if cycle_weeks is None:
        return
    threshold = cycle_weeks * OVERDUE_MARGIN
    for name in sorted(weeks_since):
        if name == srn_name:
            continue
        weeks = weeks_since[name]
        if weeks > threshold:
            warnings.append(
                f"{name}: hasn't had a weekend off in {weeks} weeks "
                f"(expected roughly every {cycle_weeks})"
            )
