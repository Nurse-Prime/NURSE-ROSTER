"""Warning generation for RosterOutput (spec §7).

generate_warnings() is the single entry point. It derives all advisory messages
from the solved grid, hours, and coverage data — no solver logic here.
"""

from engine.config import FacilityConfig
from engine.model import NUM_DAYS, BlockCoverage, ShiftState

# S2 ideal pattern: 2 full (22h) + 3 half (18h) = 40h — see spec §4 S2.
_STANDARD_HOURS: int = 40
_STANDARD_FULLS: int = 2
_STANDARD_HALVES: int = 3

# Working-day gap (from team average) that triggers a fairness flag.
_FAIRNESS_THRESHOLD: float = 2.0

_DAY_NAMES: tuple[str, ...] = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")


def coverage_summary(
    grid: dict[str, list[ShiftState]],
    rn_names: set[str],
    srn_name: str,
    config: FacilityConfig,
) -> list[tuple[BlockCoverage, BlockCoverage]]:
    """Per-day (morning, afternoon) staff counts + RN presence from a grid (spec §7).

    The one place the coverage summary is computed: the solver builds
    ``RosterOutput.coverage`` with it at generate time, and the web recomputes
    it from a stored grid at view time — coverage is derivable, so it is never
    persisted (see ``app.store.StoredRoster``). The SRN sits outside the floor
    count (spec §1); a name no longer in ``rn_names`` (a nurse who has since
    left) still counts as staff, just not toward RN presence.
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
                    at_floor=morning_count == config.coverage_floor,
                ),
                BlockCoverage(
                    staff_count=afternoon_count,
                    rn_present=afternoon_rn,
                    at_floor=afternoon_count == config.coverage_floor,
                ),
            )
        )
    return coverage


def generate_warnings(
    grid: dict[str, list[ShiftState]],
    weekly_hours: dict[str, int],
    coverage: list[tuple[BlockCoverage, BlockCoverage]],
    config: FacilityConfig,
    srn_name: str,
) -> list[str]:
    """Produce human-readable advisory messages from a solved roster. See spec §7."""
    warnings: list[str] = []
    _warn_floor_blocks(warnings, coverage, config)
    _warn_ot(warnings, weekly_hours, srn_name)
    _warn_nonstandard_week(warnings, grid, srn_name)
    _warn_sunday_duty(warnings, grid, srn_name)
    _warn_fairness(warnings, grid, srn_name)
    return warnings


def _warn_floor_blocks(
    warnings: list[str],
    coverage: list[tuple[BlockCoverage, BlockCoverage]],
    config: FacilityConfig,
) -> None:
    """Flag blocks sitting at the staffing floor rather than the target (spec S1)."""
    # When floor == target there is nothing to warn — every covered block already meets
    # the standard.
    if config.coverage_floor >= config.coverage_target:
        return
    for d, (morning, afternoon) in enumerate(coverage):
        if morning.at_floor:
            warnings.append(
                f"{_DAY_NAMES[d]} morning: {morning.staff_count} staff"
                f" (at floor, below target {config.coverage_target})"
            )
        if afternoon.at_floor:
            warnings.append(
                f"{_DAY_NAMES[d]} afternoon: {afternoon.staff_count} staff"
                f" (at floor, below target {config.coverage_target})"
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
) -> None:
    """Flag any worked week that is not the standard 2-full/3-half mix (spec S2/§7).

    With the two-phase solve, counts are optimal at any stopping point — so a
    deviation here is always *forced* (pins, leave, or a coverage shortfall),
    never solver laziness, and the in-charge should see it named. Zero-work
    weeks are skipped: an all-leave row already explains itself.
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
        warnings.append(
            f"{name}: {fulls} full + {halves} half shifts this week"
            f" (standard week is {_STANDARD_FULLS} full + {_STANDARD_HALVES} half)"
        )


def _warn_sunday_duty(
    warnings: list[str],
    grid: dict[str, list[ShiftState]],
    srn_name: str,
) -> None:
    """List floor nurses working Sunday (index 0) for cross-week fairness tracking."""
    workers = sorted(
        name
        for name, schedule in grid.items()
        if name != srn_name and schedule[0].is_working
    )
    if workers:
        warnings.append(f"Sunday duty: {', '.join(workers)}")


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
