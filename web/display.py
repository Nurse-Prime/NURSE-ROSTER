"""How a shift looks in the web roster grid — the single source of truth.

The visual analogue of :mod:`engine.render`'s text renderer: it turns engine
``ShiftState`` values into display facts (a CSS class for colour, a short label,
and an icon that carries the meaning without relying on the reader's literacy).
Templates and CSS read from here, so the shift→appearance mapping lives in exactly
one place. Pure presentation: state in, display facts out, no logic.
"""

from dataclasses import dataclass

from engine import ShiftState


@dataclass(frozen=True)
class CellStyle:
    """How one shift cell should appear in the grid."""

    css_class: str  # keys the cell's colour in static/style.css (.cell-<css_class>)
    label: str  # short text inside the cell
    icon: str  # an emoji conveying the shift at a glance (literacy aid)
    title: str  # full description, shown on hover / read by screen readers


# Every ShiftState has exactly one entry. Morning and afternoon are the two busy
# halves; a full day is both. The SRN's 4–7 office block, the two kinds of rest
# (engine-chosen vs nurse-requested — deliberately distinguished), and leave each
# get their own colour so the grid reads the way the paper register does.
_STYLES: dict[ShiftState, CellStyle] = {
    ShiftState.AM: CellStyle("am", "AM", "\N{SUNRISE}", "Morning shift (07:00–13:00)"),
    ShiftState.PM: CellStyle(
        "pm", "PM", "\N{SUNSET OVER BUILDINGS}", "Afternoon shift (13:00–19:00)"
    ),
    ShiftState.FULL: CellStyle(
        "full", "Full", "\N{BLACK SUN WITH RAYS}", "Full day (07:00–19:00)"
    ),
    ShiftState.FOUR_SEVEN: CellStyle(
        "office", "4–7", "\N{OFFICE BUILDING}", "Office hours (07:00–16:00)"
    ),
    ShiftState.REST: CellStyle("rest", "Off", "\N{SLEEPING SYMBOL}", "Rest day"),
    ShiftState.REST_REQUESTED: CellStyle(
        "rest-req", "Off", "\N{PERSON WITH FOLDED HANDS}", "Requested rest day"
    ),
    ShiftState.LEAVE: CellStyle("leave", "Leave", "\N{AIRPLANE}", "On leave"),
}


@dataclass(frozen=True)
class NurseRow:
    """One nurse's row in the grid: their name, styled cells, and an hours label."""

    name: str
    cells: list[CellStyle]
    hours_label: str  # "56", or "office" for a 4-7-only SRN, or "0" for an idle week


def cell_style(state: ShiftState) -> CellStyle:
    """Return the visual style for a shift state.

    Every ``ShiftState`` is mapped, so a ``KeyError`` here means a new state was
    added without giving it an appearance — a loud failure is correct, far better
    than silently rendering a blank cell.
    """
    return _STYLES[state]


def roster_rows(
    grid: dict[str, list[ShiftState]],
    weekly_hours: dict[str, int],
) -> list[NurseRow]:
    """Turn a roster grid into display rows (the one place cells become styles)."""
    return [
        NurseRow(
            name=name,
            cells=[cell_style(state) for state in schedule],
            hours_label=_hours_label(schedule, weekly_hours[name]),
        )
        for name, schedule in grid.items()
    ]


def _hours_label(schedule: list[ShiftState], paid_hours: int) -> str:
    """How to show a nurse's weekly hours.

    Most nurses show their paid-hour total. The office-based SRN works only ``4-7``
    shifts, which credit 0 paid hours (the spec's §2 hours table does not count
    them), so a bare "0" would wrongly read as "did not work" — show "office"
    instead. A genuine no-work week (all rest/leave) still shows "0". This is a
    presentation choice only; it changes no engine value (see build-plan: SRN role
    varies by facility).
    """
    if paid_hours > 0:
        return str(paid_hours)
    if any(state.is_working for state in schedule):
        return "office"  # worked, but only 4-7 office hours → 0 paid
    return "0"


def legend() -> list[CellStyle]:
    """The distinct cell styles, in order, for a key the reader can refer to."""
    return list(_STYLES.values())
