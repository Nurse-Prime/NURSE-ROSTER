"""How a shift looks in the web roster grid — the single source of truth.

The visual analogue of :mod:`engine.render`'s text renderer: it turns engine
``ShiftState`` values into display facts (a CSS class for its colour tag and a
short label).
Templates and CSS read from here, so the shift→appearance mapping lives in exactly
one place. Pure presentation: state in, display facts out, no logic.
"""

from dataclasses import dataclass

from engine import Nurse, Rank, ShiftState

# The one place display order of nurses is decided: highest rank first, then by
# name within a rank. The nurse-in-charge reads the roster grouped by rank (RNs
# together, then ENs), the way the paper register is laid out — not alphabetically
# across ranks. Used for the team list, the roster grid, and the generate input.
_RANK_ORDER: dict[Rank, int] = {Rank.SRN: 0, Rank.RN: 1, Rank.EN: 2}


def order_by_rank(nurses: list[Nurse]) -> list[Nurse]:
    """Sort nurses highest-rank-first, then alphabetically within each rank."""
    return sorted(nurses, key=lambda n: (_RANK_ORDER[n.rank], n.name))


def group_by_rank(nurses: list[Nurse]) -> list[tuple[str, list[Nurse]]]:
    """Group nurses into ``(rank_label, members)`` blocks in display order.

    The label is the bare rank code (``SRN``/``RN``/``EN``) — domain shorthand the
    spec says is never translated, so it carries no i18n key.
    """
    groups: list[tuple[str, list[Nurse]]] = []
    for nurse in order_by_rank(nurses):
        if not groups or groups[-1][0] != nurse.rank.value:
            groups.append((nurse.rank.value, []))
        groups[-1][1].append(nurse)
    return groups


@dataclass(frozen=True)
class CellStyle:
    """How one shift cell should appear in the grid.

    The label and title are i18n *keys* (resolved by the template's ``t()``), so
    this module stays pure presentation and the words live in one place
    (:mod:`web.i18n`).
    """

    css_class: str  # keys the cell's colour tag in static/style.css (.cell-<css_class>)
    label_key: str  # i18n key for the short text inside the cell tag
    title_key: str  # i18n key for the full description (hover / screen-reader)


# Every ShiftState has exactly one entry. Morning and afternoon are the two busy
# halves; a full day is both. The SRN's 4–7 office block, the two kinds of rest
# (engine-chosen vs nurse-requested — deliberately distinguished), and leave each
# get their own colour so the grid reads the way the paper register does.
_STYLES: dict[ShiftState, CellStyle] = {
    ShiftState.AM: CellStyle("am", "shift.am.label", "shift.am.title"),
    ShiftState.PM: CellStyle("pm", "shift.pm.label", "shift.pm.title"),
    ShiftState.FULL: CellStyle("full", "shift.full.label", "shift.full.title"),
    ShiftState.FOUR_SEVEN: CellStyle(
        "office", "shift.office.label", "shift.office.title"
    ),
    ShiftState.REST: CellStyle("rest", "shift.rest.label", "shift.rest.title"),
    ShiftState.REST_REQUESTED: CellStyle(
        "rest-req", "shift.rest_req.label", "shift.rest_req.title"
    ),
    ShiftState.LEAVE: CellStyle("leave", "shift.leave.label", "shift.leave.title"),
}


@dataclass(frozen=True)
class NurseRow:
    """One nurse's row in the grid: their name, styled cells, and an hours label."""

    name: str
    cells: list[CellStyle]
    hours_label: str  # "56", or "office" for a 4-7-only SRN, or "0" for an idle week
    rank: str = ""  # rank code for the group this row belongs to ("" when unknown)
    group_start: bool = False  # first row of a new rank block → template draws a gap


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
    nurses: list[Nurse] | None = None,
) -> list[NurseRow]:
    """Turn a roster grid into display rows (the one place cells become styles).

    When ``nurses`` (the facility's current team) is given, rows are ordered and
    grouped by rank — highest first — and each row carries its rank plus a
    ``group_start`` flag so the grid can draw a gap between rank blocks. Any name in
    the grid that is no longer on the team (a nurse who has since left) keeps its
    historical row, listed after the current team. Without ``nurses`` the rows stay
    in the grid's own order with no grouping (used where rank is irrelevant).
    """
    rank_of = {n.name: n.rank for n in nurses} if nurses else {}
    if nurses:
        ordered = [n.name for n in order_by_rank(nurses) if n.name in grid]
        ordered += sorted(name for name in grid if name not in rank_of)
    else:
        ordered = list(grid)

    rows: list[NurseRow] = []
    prev_rank: Rank | None = None
    for i, name in enumerate(ordered):
        rank = rank_of.get(name)
        rows.append(
            NurseRow(
                name=name,
                cells=[cell_style(state) for state in grid[name]],
                hours_label=_hours_label(grid[name], weekly_hours[name]),
                rank=rank.value if rank else "",
                group_start=bool(nurses) and (i == 0 or rank != prev_rank),
            )
        )
        prev_rank = rank
    return rows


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


@dataclass(frozen=True)
class DayPresence:
    """How many staff are on the floor in each block of one day.

    Plain counting via the engine's own ``counts_morning`` / ``counts_afternoon``
    semantics (a full day counts in both; the SRN's office 4-7 counts in neither)
    — display facts only, no rule logic: legality was already proven (or refused)
    by the engine when the week was generated.
    """

    morning: int
    afternoon: int


def day_presence(grid: dict[str, list[ShiftState]]) -> list[DayPresence]:
    """Per-day block staff counts for the coverage-at-a-glance strip (Sun..Sat)."""
    if not grid:
        return []
    days = len(next(iter(grid.values())))
    return [
        DayPresence(
            morning=sum(1 for s in grid.values() if s[i].counts_morning),
            afternoon=sum(1 for s in grid.values() if s[i].counts_afternoon),
        )
        for i in range(days)
    ]
