"""Pre-solve refusal checks, plus the read-only team-facts arithmetic.

``precheck_week`` refuses a provably impossible week before CP-SAT runs, with
an escalation-ready message. It is necessary-condition arithmetic only: it can
say "definitely impossible", never "definitely possible", so a week it passes
still goes to the solver. ``team_summary`` is the settings card's facts about
the team. The web layer never re-derives these numbers.
"""

import datetime
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from engine.constraints import H10_COUNTS_BY_WORKABLE_DAYS
from engine.model import DayOffRequest, InfeasibleResult, LeaveEntry, Nurse, Rank

# Best achievable block-presences on a rule-respecting week of w workable days,
# derived from H10's own table so the precheck can never drift from the hard
# constraint the solver enforces.
_PRESENCES_BY_WORKABLE_DAYS = {
    w: 2 * fulls + halves for w, (fulls, halves) in H10_COUNTS_BY_WORKABLE_DAYS.items()
}
_STANDARD_PRESENCES = _PRESENCES_BY_WORKABLE_DAYS[7]  # 2 fulls (2 blocks) + 3 halves
_BLOCKS_PER_WEEK = 14
_DAYS_PER_WEEK = 7


@dataclass(frozen=True)
class TeamSummary:
    """The read-only team facts the settings card shows."""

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
    """Refuse a provably impossible week before the solver runs.

    Every message here is a certainty, phrased for forwarding to HR or the
    matron. Arrangement collisions stay the solver's job (its own diagnosis).
    """
    off = _off_days_in_week(week_start, requests, leave)
    floor_nurses = [n for n in nurses if n.rank is not Rank.SRN]

    def presences(nurse: Nurse) -> int:
        """This nurse's block-presences once her own days off are deducted."""
        return _presences(_DAYS_PER_WEEK - len(off.get(nurse.name, set())))

    if allow_short_staffed:
        # Under the declaration (decision 027) only two certainties remain: a
        # team with no RN is refused regardless, and fewer than 14 block-
        # presences cannot put one body on every block (F2, H4's remnant).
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
    """Team size, RN depth, what standard weeks sustain, the smallest legal team."""
    floor_nurses = [n for n in nurses if n.rank is not Rank.SRN]
    return TeamSummary(
        team_size=len(floor_nurses),
        rn_count=sum(1 for n in floor_nurses if n.rank is Rank.RN),
        sustainable=len(floor_nurses) * _STANDARD_PRESENCES // _BLOCKS_PER_WEEK,
        min_team=2 * floor,
    )


def _presences(workable_days: int) -> int:
    """Block-presences a nurse can supply on a legal week of ``workable_days``.

    A 7-7 counts twice and a half once. The lookup is H10's own table, so this
    is the most a rule-respecting week can contribute. An out-of-range count
    falls back to the full standard week: the precheck can only over-state
    supply, so it never refuses a staffable week.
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
