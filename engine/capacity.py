"""Pre-solve refusal checks, plus the read-only team-facts arithmetic.

``precheck_week`` is the front door (design §6): necessary-condition arithmetic
that refuses a provably-impossible week before CP-SAT ever runs, with a plain-
language, escalation-ready message. It can only ever say "definitely
impossible" — a week it passes still goes to the solver, which remains the
only source of a "definitely possible" answer (or the generic diagnosis when
a subtler arrangement collision makes an arithmetically-fine week infeasible
anyway).

``team_summary`` is the settings-card fact (design §6, 2026-07-14): now that
the coverage target is gone and the floor is fixed law, there is nothing left
to advise on — only plain facts about the team to show (size, RN count, what
it sustains). Neither function can make a week legal; the solver alone proves
that. The web layer must never re-derive these numbers.
"""

import datetime
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from engine.constraints import H10_COUNTS_BY_WORKABLE_DAYS
from engine.model import DayOffRequest, InfeasibleResult, LeaveEntry, Nurse, Rank

# Best achievable block-presences on a <=40h, rule-respecting week with w
# workable days (spec H10). Derived from H10's own (fulls, halves) table so
# the two can never drift apart — precheck_week's soundness rests on this
# staying in sync with the hard constraint the solver actually enforces
# (Task 3 review finding, 2026-07-14: this used to be a second literal copy).
_PRESENCES_BY_WORKABLE_DAYS = {
    w: 2 * fulls + halves for w, (fulls, halves) in H10_COUNTS_BY_WORKABLE_DAYS.items()
}
_STANDARD_PRESENCES = _PRESENCES_BY_WORKABLE_DAYS[7]  # 2 fulls (2 blocks) + 3 halves
_BLOCKS_PER_WEEK = 14
_DAYS_PER_WEEK = 7


@dataclass(frozen=True)
class TeamSummary:
    """The read-only team facts the settings card shows (design §6)."""

    team_size: int  # floor nurses, SRN excluded
    rn_count: int
    sustainable: int  # supply // 14 on standard weeks — what full attendance staffs
    min_team: int  # 2 x floor


def precheck_week(
    nurses: Sequence[Nurse],
    floor: int,
    week_start: datetime.date | None = None,
    requests: Iterable[DayOffRequest] = (),
    leave: Iterable[LeaveEntry] = (),
    *,
    allow_short_staffed: bool = False,
) -> InfeasibleResult | None:
    """Refuse provably-impossible weeks before the solver runs (design §6).

    Necessary-condition arithmetic only — every message here is a certainty,
    phrased so the in-charge can forward it to HR/matron. Anything subtler
    (arrangement collisions) stays the solver's job via its own diagnosis.
    """
    off = _off_days_in_week(week_start, requests, leave)
    floor_nurses = [n for n in nurses if n.rank is not Rank.SRN]

    def presences(nurse: Nurse) -> int:
        """This nurse's block-presences once her own days off are deducted."""
        return _presences(_DAYS_PER_WEEK - len(off.get(nurse.name, set())))

    if allow_short_staffed:
        # Rulings D2/D3: the declaration relaxes H3/H4, so only two
        # certainties remain. (1) Zero-RN facilities: refused, always —
        # declaration or not (design §0). (2) Fewer than 14 block-presences
        # cannot put even one body on every block — the F2 absolute floor
        # (>= 1 staff, a ward open 07:00-19:00 is never scheduled empty).
        if not any(n.rank is Rank.RN for n in floor_nurses):
            return InfeasibleResult(
                reason=(
                    "Even in short-staffed mode, the roster needs at least "
                    "one Registered Nurse on the team — an all-EN ward "
                    "cannot be rostered. Escalate to your matron."
                ),
                failing_constraint="H3",
                failing_day=None,
                reason_key="no_rn_on_team",
                reason_params={},
            )
        supply = sum(presences(n) for n in floor_nurses)
        if supply < _BLOCKS_PER_WEEK:
            return InfeasibleResult(
                reason=(
                    f"Even at one nurse per shift, the team can staff only "
                    f"{supply} of the 14 half-day blocks in a week. The "
                    "ward cannot open every day: escalate."
                ),
                failing_constraint="H4",
                failing_day=None,
                reason_key="supply_short_declared",
                reason_params={"supply": supply},
            )
        return None

    min_team = 2 * floor  # 7N >= 14 x floor
    if len(floor_nurses) < min_team:
        return InfeasibleResult(
            reason=(
                f"A ward legally needs at least {floor} staff on every shift, "
                f"morning and afternoon — that takes a team of at least "
                f"{min_team} nurses on standard weeks. This unit has "
                f"{len(floor_nurses)}. Understaffing is an HR problem the "
                "roster cannot absorb: escalate to your matron."
            ),
            failing_constraint="H4",
            failing_day=None,
            reason_key="team_too_small",
            reason_params={
                "floor": floor,
                "min_team": min_team,
                "team_size": len(floor_nurses),
            },
        )

    rns = [n for n in floor_nurses if n.rank is Rank.RN]
    if len(rns) < 2:
        return InfeasibleResult(
            reason=(
                "Every shift legally needs a Registered Nurse, morning and "
                "afternoon — covering all 14 shift-blocks takes at least "
                f"2 RNs. This team has {len(rns)}."
            ),
            failing_constraint="H3",
            failing_day=None,
            reason_key="too_few_rns",
            reason_params={"rn_count": len(rns)},
        )
    rn_supply = sum(presences(n) for n in rns)
    if rn_supply < _BLOCKS_PER_WEEK:
        return InfeasibleResult(
            reason=(
                f"After this week's leave, the RNs can cover only {rn_supply} "
                "of the 14 shift-blocks that each need a Registered Nurse. "
                "The week cannot be staffed legally without another RN."
            ),
            failing_constraint="H3",
            failing_day=None,
            reason_key="rn_supply_short",
            reason_params={"rn_supply": rn_supply},
        )
    supply = sum(presences(n) for n in floor_nurses)
    required = floor * _BLOCKS_PER_WEEK
    if supply < required:
        return InfeasibleResult(
            reason=(
                f"Too much leave this week: the team can staff {supply} of "
                f"the {required} shift-slots the legal minimum of {floor} "
                "per shift requires. Escalate: borrow staff or refer."
            ),
            failing_constraint="H4",
            failing_day=None,
            reason_key="supply_short",
            reason_params={"supply": supply, "required": required, "floor": floor},
        )
    return None


def team_summary(nurses: Sequence[Nurse], floor: int) -> TeamSummary:
    """The settings-card facts for a team (design §6): size, RN depth, what it
    sustains at standard weeks, and the smallest legal team for this floor.

    Nothing here is advice or a choice — the floor is fixed law, so there is
    no target to compare against anymore, only what the team's own numbers are.
    """
    floor_nurses = [n for n in nurses if n.rank is not Rank.SRN]
    return TeamSummary(
        team_size=len(floor_nurses),
        rn_count=sum(1 for n in floor_nurses if n.rank is Rank.RN),
        sustainable=len(floor_nurses) * _STANDARD_PRESENCES // _BLOCKS_PER_WEEK,
        min_team=2 * floor,
    )


def _presences(workable_days: int) -> int:
    """Block-presences a nurse can supply on a legal week of ``workable_days``.

    "Presence" is a body in one half-day block, so a 7-7 counts twice and a
    half counts once — the unit the coverage floor is measured in. The lookup
    is H10's own table (see ``_PRESENCES_BY_WORKABLE_DAYS``), so this is the
    *most* a rule-respecting week can contribute, never an estimate. An
    out-of-range count falls back to the full standard week, which keeps the
    precheck conservative: it can only ever over-state supply, so it never
    refuses a week that was actually staffable.
    """
    return _PRESENCES_BY_WORKABLE_DAYS.get(workable_days, _STANDARD_PRESENCES)


def _off_days_in_week(
    week_start: datetime.date | None,
    requests: Iterable[DayOffRequest],
    leave: Iterable[LeaveEntry],
) -> dict[str, set[datetime.date]]:
    """Distinct pinned-off dates per nurse, clipped to the week; a request and
    a leave day on the same date count once."""
    requests = list(requests)
    leave = list(leave)
    if week_start is None:
        if requests or leave:
            raise ValueError("week_start is required when passing off-day pins")
        return {}
    week = {week_start + datetime.timedelta(days=i) for i in range(_DAYS_PER_WEEK)}
    off: dict[str, set[datetime.date]] = {}
    for request in requests:
        if request.date in week:
            off.setdefault(request.nurse_name, set()).add(request.date)
    for entry in leave:
        day = entry.start
        while day <= entry.end:
            if day in week:
                off.setdefault(entry.nurse_name, set()).add(day)
            day += datetime.timedelta(days=1)
    return off
