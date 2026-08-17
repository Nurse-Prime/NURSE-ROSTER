"""Render engine output as plain text — a roster a nurse can read and approve.

`render_roster` is the single entry point. A RosterOutput is laid out like the
paper off-duty register (nurses down the side, Sun–Sat across) with weekly hours,
the trailing streak, a coverage summary, and any warnings. An InfeasibleResult is
rendered as a plain-language explanation instead.

Pure presentation: engine output in, string out. No solver logic, no I/O.
"""

from engine.model import BlockCoverage, InfeasibleResult, RosterOutput

_DAY_NAMES: tuple[str, ...] = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")
_CELL: int = 5  # column width for one day's shift code (wide enough for "Leave")


def render_roster(result: RosterOutput | InfeasibleResult) -> str:
    """Format a solved roster, or an infeasible week, as human-readable text."""
    if isinstance(result, InfeasibleResult):
        return _render_infeasible(result)
    return _render_roster_output(result)


def _render_roster_output(r: RosterOutput) -> str:
    """Lay a solved week out like the paper off-duty register.

    Nurses down the side, Sun–Sat across, then each nurse's paid hours and the
    consecutive-day streak she carries into next week. Below the grid: the
    per-block coverage summary and every warning the engine raised.

    The warnings are printed unconditionally — including the "none" line — for
    the reason the spec calls the output contract (§7): the first live quality
    decay went unnoticed because a display silently dropped the warnings the
    engine had attached. A renderer that can omit them is a renderer that can
    hide a 51-hour week.
    """
    name_w = max(len("Nurse"), *(len(name) for name in r.grid))

    days = " ".join(d.center(_CELL) for d in _DAY_NAMES)
    header = f"{'Nurse':<{name_w}}  {days}  {'Hrs':>4}  {'Streak':>6}"

    lines = [
        f"Roster — week of {r.week_start:%a %d %b %Y}",
        "=" * len(header),
        header,
        "-" * len(header),
    ]

    for name, schedule in r.grid.items():
        cells = " ".join(s.value.center(_CELL) for s in schedule)
        lines.append(
            f"{name:<{name_w}}  {cells}  "
            f"{r.weekly_hours[name]:>4}  {r.ending_streak[name]:>6}"
        )

    lines += ["-" * len(header), "", "Coverage (staff per block):"]
    for d, (morning, afternoon) in enumerate(r.coverage):
        lines.append(
            f"  {_DAY_NAMES[d]}   AM {_render_block(morning)}"
            f"   PM {_render_block(afternoon)}"
        )

    lines.append("")
    if r.warnings:
        lines.append("Warnings:")
        lines += [f"  • {w}" for w in r.warnings]
    else:
        lines.append("Warnings: none")

    return "\n".join(lines)


def _render_block(block: BlockCoverage) -> str:
    """One block's staff count, flagged if it has no RN or is sitting at the floor."""
    if not block.rn_present:
        return f"{block.staff_count} (NO RN!)"
    if block.at_floor:
        return f"{block.staff_count} (at floor)"
    return str(block.staff_count)


def _render_infeasible(r: InfeasibleResult) -> str:
    """Explain, in plain language, why the week cannot be staffed legally."""
    lines = [
        "This week cannot be staffed legally.",
        "",
        f"Failing constraint: {r.failing_constraint}",
    ]
    if r.failing_day is not None:
        lines.append(f"First failing day: {r.failing_day:%A %d %b %Y}")
    lines += ["", r.reason]
    return "\n".join(lines)
