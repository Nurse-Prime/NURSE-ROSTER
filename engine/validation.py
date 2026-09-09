"""Input validation — reject malformed RosterInput with one clear, complete message.

validate_input() runs at the top of solve_week, before any solving. It does not
judge whether a week can be staffed (the solver's job, reported as InfeasibleResult);
it only catches malformed or self-contradictory input — so a real user sees a plain
explanation instead of a crash, and a mistyped name never silently swallows a day off.
"""

from engine.config import LegalLimits
from engine.model import Rank, RosterInput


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

    cap = roster_input.limits.max_consecutive_days
    for name, streak in roster_input.carry_over.items():
        if name not in name_set:
            problems.append(
                f"Carry-over for unknown nurse {name!r} — check the spelling."
            )
        elif not 0 <= streak <= cap:
            problems.append(
                f"Carry-over for {name!r} is {streak}; it must be between 0 and {cap}."
            )

    for name in roster_input.prev_saturday_full:
        if name not in name_set:
            problems.append(
                f"Previous-Saturday 7-7 flag for unknown nurse {name!r} — "
                "check the spelling."
            )

    for name, history in roster_input.sunday_history.items():
        if name not in name_set:
            problems.append(
                f"Sunday history for unknown nurse {name!r} — check the spelling."
            )
        elif history.fulls < 0 or history.halves < 0:
            problems.append(
                f"Sunday history for {name!r} has negative counts "
                f"({history.fulls} fulls, {history.halves} halves)."
            )

    for name in roster_input.prev_weekend_rest:
        if name not in name_set:
            problems.append(
                f"Weekend-rest flag for unknown nurse {name!r} — check the spelling."
            )

    for name, count in roster_input.weekend_off_history.items():
        if name not in name_set:
            problems.append(
                f"Weekend-off history for unknown nurse {name!r} — "
                "check the spelling."
            )
        elif count < 0:
            problems.append(f"Weekend-off history for {name!r} is negative ({count}).")

    for name in roster_input.weeks_since_full_sunday:
        if name not in name_set:
            problems.append(
                f"Weeks-since-full-Sunday for unknown nurse {name!r} — "
                "check the spelling."
            )

    for name in roster_input.weeks_since_weekend_off:
        if name not in name_set:
            problems.append(
                f"Weeks-since-weekend-off for unknown nurse {name!r} — "
                "check the spelling."
            )

    if (
        roster_input.sunday_cycle_weeks is not None
        and roster_input.sunday_cycle_weeks < 1
    ):
        problems.append(
            "sunday_cycle_weeks must be at least 1; got "
            f"{roster_input.sunday_cycle_weeks}."
        )

    if (
        roster_input.weekend_off_cycle_weeks is not None
        and roster_input.weekend_off_cycle_weeks < 1
    ):
        problems.append(
            "weekend_off_cycle_weeks must be at least 1; got "
            f"{roster_input.weekend_off_cycle_weeks}."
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
