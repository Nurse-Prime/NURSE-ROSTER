"""Single source of truth for mapping a week's requests + leave to pinned cells.

A "pinned" cell is a (nurse, day) where the engine may not place a working shift
(engine-spec H2): either a D(r) requested rest or a formal leave day. This mapping
is needed in three places — the H2 constraint, infeasibility diagnosis, and output
extraction — so it lives here once instead of being re-derived in each.

Pure module: no OR-Tools, no solver state. Inputs in, cell sets out.
"""

import datetime
from dataclasses import dataclass

from engine.model import NUM_DAYS, DayOffRequest, LeaveEntry, Nurse


@dataclass(frozen=True)
class PinnedCells:
    """Cells where no working shift may be placed this week (engine-spec H2).

    Both sets hold (nurse_name, day_index) pairs, day_index in 0..6 (Sun..Sat).
    `requested` and `on_leave` are kept apart so output extraction can show the
    correct state — D(r) vs Leave — for each rest cell (engine-spec §7).
    """

    requested: frozenset[tuple[str, int]]
    on_leave: frozenset[tuple[str, int]]

    @property
    def all(self) -> frozenset[tuple[str, int]]:
        """Every pinned cell — the union, for callers that don't need the split."""
        return self.requested | self.on_leave


def pinned_cells(
    requests: list[DayOffRequest],
    leave: list[LeaveEntry],
    nurses: list[Nurse],
    week_start: datetime.date,
) -> PinnedCells:
    """Map this week's D(r) requests and leave to (nurse_name, day_index) cells.

    Entries for unknown nurses, or dates outside the Sun–Sat window, are ignored.
    See engine-spec H2 — this is the one place that translation happens.
    """
    nurse_names = {n.name for n in nurses}

    requested: set[tuple[str, int]] = set()
    for req in requests:
        if req.nurse_name not in nurse_names:
            continue
        day_idx = (req.date - week_start).days
        if 0 <= day_idx < NUM_DAYS:
            requested.add((req.nurse_name, day_idx))

    on_leave: set[tuple[str, int]] = set()
    for entry in leave:
        if entry.nurse_name not in nurse_names:
            continue
        d = entry.start
        while d <= entry.end:
            day_idx = (d - week_start).days
            if 0 <= day_idx < NUM_DAYS:
                on_leave.add((entry.nurse_name, day_idx))
            d += datetime.timedelta(days=1)

    return PinnedCells(requested=frozenset(requested), on_leave=frozenset(on_leave))
