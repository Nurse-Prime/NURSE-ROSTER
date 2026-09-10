"""Warning generation for RosterOutput (spec §7).

generate_warnings() is the single entry point. It derives all advisory messages
from the solved grid, hours, and coverage data — no solver logic here.
"""

from engine.model import NUM_DAYS, BlockCoverage, ShiftState

# H10 standard week (a free week's workable-days row): 2 full (22h) + 3 half
# (18h) = 40h — see spec H10 (promoted from soft S2 on 2026-07-14).
_STANDARD_HOURS: int = 40
_STANDARD_FULLS: int = 2
_STANDARD_HALVES: int = 3

# Working-day gap (from team average) that triggers a fairness flag.
_FAIRNESS_THRESHOLD: float = 2.0

# How far past a team's own derived cadence a nurse must be before she's
# flagged overdue (design 2026-09-09-rotation-fairness-design.md §3) — a
# proposed default; validate against real stored data and adjust if it
# fires too eagerly or too rarely in practice.
_OVERDUE_MARGIN: float = 1.5

_DAY_NAMES: tuple[str, ...] = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")
_BLOCK_NAMES: tuple[str, str] = ("morning", "afternoon")


def coverage_summary(
    grid: dict[str, list[ShiftState]],
    rn_names: set[str],
    srn_name: str,
    floor: int,
) -> list[tuple[BlockCoverage, BlockCoverage]]:
    """Per-day (morning, afternoon) staff counts + RN presence from a grid (spec §7).

    The one place the coverage summary is computed: the solver builds
    ``RosterOutput.coverage`` with it at generate time, and the web recomputes
    it from a stored grid at view time — coverage is derivable, so it is never
    persisted (see ``app.store.StoredRoster``). The SRN sits outside the floor
    count (spec §1); a name no longer in ``rn_names`` (a nurse who has since
    left) still counts as staff, just not toward RN presence. ``floor`` is the
    legal staffing minimum (H4, fixed law since the 2026-07-14 standard-week
    ruling — ``STATUTORY_LIMITS.coverage_floor`` for a real caller).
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
    prev_saturday_full: dict[str, bool] | None = None,
    sunday_cycle_weeks: int | None = None,
    weeks_since_full_sunday: dict[str, int] | None = None,
    weekend_off_cycle_weeks: int | None = None,
    weeks_since_weekend_off: dict[str, int] | None = None,
) -> list[str]:
    """Produce human-readable advisory messages from a solved roster. See spec §7.

    ``rn_names`` is required (not defaulted): every caller knows its RN set,
    and a silently-empty set would suppress the H9 pair warnings without
    saying so (Task 3 of the 2026-07-14 standard-week-law plan dropped the
    old ``config`` param and the previous ``None`` default with it).

    ``prev_saturday_full`` is the H9 seam input (spec H9 amendment): True per
    RN when the *previous* week's Saturday was a 7-7, needed to warn a seam
    pair. The four ``sunday_cycle_weeks``/``weeks_since_*`` facts are the
    self-calibrated overdue-rotation inputs (design 2026-09-09-rotation-
    fairness-design.md §3-§4) — all trailing and defaulted so existing
    callers need no change.
    """
    warnings: list[str] = []
    _warn_rn_less_blocks(warnings, coverage)
    _warn_short_blocks(warnings, coverage)
    _warn_floor_blocks(warnings, coverage)
    _warn_split_rest(warnings, grid, srn_name)
    _warn_full_pairs(warnings, grid, rn_names, prev_saturday_full or {})
    _warn_ot(warnings, weekly_hours, srn_name)
    _warn_nonstandard_week(warnings, grid, srn_name)
    _warn_sunday_duty(warnings, grid, srn_name)
    _warn_fairness(warnings, grid, srn_name)
    _warn_overdue_sunday(
        warnings, grid, srn_name, sunday_cycle_weeks, weeks_since_full_sunday or {}
    )
    _warn_overdue_weekend_off(
        warnings,
        grid,
        srn_name,
        weekend_off_cycle_weeks,
        weeks_since_weekend_off or {},
    )
    return warnings


def _warn_split_rest(
    warnings: list[str],
    grid: dict[str, list[ShiftState]],
    srn_name: str,
) -> None:
    """Name every engine-created rest split (H8 forced-split exemption,
    design 2026-07-17).

    Derivable from the grid alone: the stored states distinguish engine rest
    (REST) from the nurse's own pins (REST_REQUESTED, LEAVE), so a split is
    simply more off-blocks than her pins already form — exactly the allowance
    ``add_h8`` enforces. Phase A proves the count minimal, so each warning is
    a fact the in-charge must see: this nurse's rest is split because no other
    legal arrangement of the week existed. Her OWN split requests are her
    choice (H2 wins) and are never warned. The SRN's fixed Sun/Sat rest is
    not a decision and is skipped.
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
    """Flag blocks sitting at the legal staffing minimum (spec H4, amended 2026-07-14).

    The coverage TARGET is gone (S1 deleted, design 2026-07-14) — there is no
    "below target" to report anymore, only the fact that a block is running at
    the legal floor (H4, fixed law) with zero slack. ``coverage`` already
    carries each block's ``at_floor`` fact (computed against the floor by
    :func:`coverage_summary`), so this needs no floor value of its own.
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
    """Name every RN back-to-back full pair, in-week and across the seam
    (spec H9 amendment, 2026-07-14).

    Pairs exist only when the RN floor forced them (phase A minimises them to
    the provable minimum), so each one is a fact the in-charge must see: this
    nurse carries two 11h days in a row because no other legal cover existed.
    A seam pair — the previous week's Saturday 7-7 followed by this week's
    Sunday 7-7 (the case ``add_h9`` already counts, see engine/constraints.py)
    — is invisible in this grid alone, so ``prev_saturday_full`` carries it in;
    an RN flagged True there whose Sunday (index 0) is FULL gets the seam
    wording instead of silence.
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
) -> None:
    """Flag any worked week that is not the standard 2-full/3-half mix (spec H10/§7).

    H10 is hard now (design 2026-07-14): the solver can never distort a
    nurse's count for coverage or laziness, so a deviation here is always
    *forced* — by D(r) pins or leave shortening her workable days (spec H10's
    pro-rated table) — never a shortfall being absorbed into her hours. Zero-
    work weeks are skipped: an all-leave row already explains itself.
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
            " — shortened by requested days off or leave"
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


def _warn_rn_less_blocks(
    warnings: list[str],
    coverage: list[tuple[BlockCoverage, BlockCoverage]],
) -> None:
    """Every block with no RN — possible only for a declared short-staffed
    facility (H3 is hard otherwise). The instruction names what the
    in-charge must ARRANGE, not just the gap — Primus's approval condition
    (rulings D2, 2026-07-17/18); it must reach the printed sheet."""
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
    """Every block below the legal floor — again only reachable via the
    standing declaration (ruling D3). Counts, not judgement."""
    for d, day in enumerate(coverage):
        for block, cov in zip(_BLOCK_NAMES, day):
            if cov.below_floor:
                warnings.append(
                    f"{_DAY_NAMES[d]} {block}: {cov.staff_count} staff — "
                    "below the legal staffing minimum (short-staffed mode)"
                )


def _warn_overdue_sunday(
    warnings: list[str],
    grid: dict[str, list[ShiftState]],
    srn_name: str,
    cycle_weeks: int | None,
    weeks_since: dict[str, int],
) -> None:
    """Flag a nurse who has gone well past this team's own Sunday rotation
    cadence without a full Sunday (design 2026-09-09-rotation-fairness-
    design.md §3).

    ``cycle_weeks`` is None when there's no basis to judge yet (cold start,
    or no full Sundays ever observed) — nothing is flagged. A nurse getting
    a full Sunday THIS week is never flagged even if she was overdue walking
    in: ``weeks_since`` reflects prior weeks only, so her own grid is
    checked directly to catch that reset.
    """
    if cycle_weeks is None:
        return
    threshold = cycle_weeks * _OVERDUE_MARGIN
    for name in sorted(weeks_since):
        if name == srn_name:
            continue
        schedule = grid.get(name)
        if schedule is not None and schedule[0] == ShiftState.FULL:
            continue  # she's getting one this week — no longer overdue
        weeks = weeks_since[name]
        if weeks > threshold:
            warnings.append(
                f"{name}: hasn't had a full Sunday in {weeks} weeks "
                f"(expected roughly every {cycle_weeks})"
            )


def _warn_overdue_weekend_off(
    warnings: list[str],
    grid: dict[str, list[ShiftState]],
    srn_name: str,
    cycle_weeks: int | None,
    weeks_since: dict[str, int],
) -> None:
    """Flag a nurse who has gone well past this team's own weekend-off
    rotation cadence without a completed weekend off (design 2026-09-09-
    rotation-fairness-design.md §4).

    Same cadence/suppression rules as ``_warn_overdue_sunday``, but a
    completed block can never be CONFIRMED from THIS week's grid alone (it
    needs next week's Sun+Mon too, per S17) — so, unlike the Sunday warning,
    she stays flagged even once teed up: the block is a soft promise, not a
    guarantee, and coverage can still bump her Sun+Mon next week (S17's own
    graceful collapse). What DOES change when she's teed up this week
    (Fri+Sat both off, visible in this grid) is the wording: naming her as
    simply overdue while she's mid-block reads as contradictory to the
    in-charge, so the message instead names the open block and when it
    should close (follow-up ruling, 2026-09-10).
    """
    if cycle_weeks is None:
        return
    threshold = cycle_weeks * _OVERDUE_MARGIN
    for name in sorted(weeks_since):
        if name == srn_name:
            continue
        weeks = weeks_since[name]
        if weeks <= threshold:
            continue
        schedule = grid.get(name)
        teed_up_this_week = (
            schedule is not None
            and not schedule[5].is_working
            and not schedule[6].is_working
        )
        if teed_up_this_week:
            warnings.append(
                f"{name}: due her weekend off — resting Fri+Sat this week, "
                "closes Sun+Mon next week if the week allows"
            )
        else:
            warnings.append(
                f"{name}: hasn't had a weekend off in {weeks} weeks "
                f"(expected roughly every {cycle_weeks})"
            )
