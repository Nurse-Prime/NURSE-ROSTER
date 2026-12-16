"""Input validation — reject malformed RosterInput with one clear, complete message.

validate_input() runs at the top of solve_week, before any solving. It does not
judge whether a week can be staffed (the solver's job, reported as InfeasibleResult);
it only catches malformed or self-contradictory input — so a real user sees a plain
explanation instead of a crash, and a mistyped name never silently swallows a day off.
"""

from engine.config import LegalLimits
from engine.model import Rank, RosterInput, WeekHistory


class InvalidRosterInput(ValueError):
    """Raised when RosterInput is malformed. `problems` lists every issue found."""

    def __init__(self, problems: list[str]) -> None:
        """Build the exception from every problem found, not just the first.

        ``problems`` is kept as a list so a caller (the web form) can render
        them individually, while ``str(exc)`` gives the same set as one
        bulleted message for the CLI. One pass, one fix-list.
        """
        self.problems = problems
        body = "\n  - ".join(problems)
        super().__init__(f"Invalid roster input:\n  - {body}")


def validate_input(roster_input: RosterInput) -> None:
    """Raise InvalidRosterInput listing every malformed thing about the input.

    Collects all problems rather than failing on the first, so the user can fix the
    whole input in one pass.
    """
    problems: list[str] = []
    names = [n.name for n in roster_input.nurses]
    name_set = set(names)

    if not roster_input.nurses:
        problems.append("The nurse pool is empty — add at least one nurse.")

    seen: set[str] = set()
    for name in names:
        if name in seen:
            problems.append(f"Duplicate nurse name {name!r} — names must be unique.")
        seen.add(name)

    bad_days = sorted(d for d in roster_input.holidays if not 0 <= d <= 6)
    if bad_days:
        problems.append(
            f"holidays must be day indexes 0–6 (Sunday–Saturday); got {bad_days}."
        )

    srns = sorted(n.name for n in roster_input.nurses if n.rank == Rank.SRN)
    if len(srns) > 1:
        problems.append(
            f"More than one SRN ({', '.join(srns)}); exactly one is supported."
        )

    if roster_input.week_start.weekday() != 6:  # Python weekday(): Monday=0 … Sunday=6
        problems.append(
            f"week_start must be a Sunday; got {roster_input.week_start} "
            f"({roster_input.week_start:%A})."
        )

    for req in roster_input.requests:
        if req.nurse_name not in name_set:
            problems.append(
                f"Day-off request for unknown nurse {req.nurse_name!r} "
                f"(on {req.date}) — check the spelling."
            )

    for entry in roster_input.leave:
        if entry.nurse_name not in name_set:
            problems.append(f"Leave entry for unknown nurse {entry.nurse_name!r}.")
        if entry.end < entry.start:
            problems.append(
                f"Leave for {entry.nurse_name!r} ends before it starts "
                f"({entry.end} < {entry.start})."
            )

    problems.extend(
        _history_problems(roster_input.history, name_set, roster_input.limits)
    )

    problems.extend(_limits_problems(roster_input.limits))

    if problems:
        raise InvalidRosterInput(problems)


def _limits_problems(limits: LegalLimits) -> list[str]:
    """Sanity checks on the legal envelope (guards against a nonsensical limit)."""
    problems: list[str] = []
    if limits.weekly_hours_cap < 1:
        problems.append(
            f"weekly_hours_cap must be at least 1; got {limits.weekly_hours_cap}."
        )
    if not 1 <= limits.max_consecutive_days <= 7:
        problems.append(
            f"max_consecutive_days must be between 1 and 7; got "
            f"{limits.max_consecutive_days}."
        )
    if limits.coverage_floor < 1:
        problems.append(
            f"coverage_floor must be at least 1; got {limits.coverage_floor}."
        )
    return problems


def _history_problems(
    history: WeekHistory, name_set: set[str], limits: LegalLimits
) -> list[str]:
    """Every way the stored-week facts can disagree with the team (spec §1).

    One check per field of :class:`WeekHistory`: a name the team does not
    have (a spelling drift between a stored week and the current team), a
    streak outside the legal 0–cap range, a negative count, a cycle below
    one week.
    """
    problems: list[str] = []
    cap = limits.max_consecutive_days
    for name, streak in history.carry_over.items():
        if name not in name_set:
            problems.append(
                f"Carry-over for unknown nurse {name!r} — check the spelling."
            )
        elif not 0 <= streak <= cap:
            problems.append(
                f"Carry-over for {name!r} is {streak}; it must be between 0 and {cap}."
            )

    for name in history.prev_saturday_full:
        if name not in name_set:
            problems.append(
                f"Previous-Saturday 7-7 flag for unknown nurse {name!r} — "
                "check the spelling."
            )

    for name, record in history.double_pay_history.items():
        if name not in name_set:
            problems.append(
                f"Double-pay history for unknown nurse {name!r} — "
                "check the spelling."
            )
        elif record.hours < 0:
            problems.append(
                f"Double-pay history for {name!r} has negative hours "
                f"({record.hours})."
            )
        elif record.weeks < 1:
            problems.append(
                f"Double-pay history for {name!r} must cover at least 1 week; "
                f"got {record.weeks}."
            )

    for name in history.prev_weekend_rest:
        if name not in name_set:
            problems.append(
                f"Weekend-rest flag for unknown nurse {name!r} — check the spelling."
            )

    for name, count in history.weekend_off_history.items():
        if name not in name_set:
            problems.append(
                f"Weekend-off history for unknown nurse {name!r} — "
                "check the spelling."
            )
        elif count < 0:
            problems.append(f"Weekend-off history for {name!r} is negative ({count}).")

    for name in history.weeks_since_full_sunday:
        if name not in name_set:
            problems.append(
                f"Weeks-since-full-Sunday for unknown nurse {name!r} — "
                "check the spelling."
            )

    for name in history.weeks_since_weekend_off:
        if name not in name_set:
            problems.append(
                f"Weeks-since-weekend-off for unknown nurse {name!r} — "
                "check the spelling."
            )

    if history.sunday_cycle_weeks is not None and history.sunday_cycle_weeks < 1:
        problems.append(
            "sunday_cycle_weeks must be at least 1; got "
            f"{history.sunday_cycle_weeks}."
        )

    if (
        history.weekend_off_cycle_weeks is not None
        and history.weekend_off_cycle_weeks < 1
    ):
        problems.append(
            "weekend_off_cycle_weeks must be at least 1; got "
            f"{history.weekend_off_cycle_weeks}."
        )

    return problems
