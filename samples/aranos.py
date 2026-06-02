"""Aranos Health Centre — sample weekly input for the engine.

⚠️  DRAFT / UNVERIFIED. Transcribed from the off-duty register photo (week ending
Sat 06 Jun 2026) for development use. Names, ranks, requests, leave, and carry-over
still need line-by-line confirmation (see docs/build-plan.md, M8) before this is
used as the golden-test baseline. Night-duty staff are intentionally excluded (v2).
"""

import datetime

from engine.config import FacilityConfig
from engine.model import LeaveEntry, LeaveType, Nurse, Rank, RosterInput

# The Sunday that begins the week ending Sat 06 Jun 2026.
WEEK_START = datetime.date(2026, 5, 31)


def aranos_input() -> RosterInput:
    """Return a RosterInput for the (draft) Aranos day-duty roster."""
    nurses = [
        Nurse("A.M. Uukongo", Rank.SRN),
        Nurse("J.P. Fillipus", Rank.RN),
        Nurse("P. Shetuyenga", Rank.RN),
        Nurse("N.K. Mupunga", Rank.RN),
        Nurse("V. Aochamus", Rank.RN),
        Nurse("A.F. Eiman", Rank.EN),
        Nurse("C.C. Saul", Rank.EN),
        Nurse("D.D. Dhlamini", Rank.EN),
        Nurse("A. Martin", Rank.EN),
        Nurse("R. Nambadi", Rank.EN),
        Nurse("S. Ashinangu", Rank.EN),
        Nurse("M.R. Atleka", Rank.EN),
        Nurse("H. Nekundi", Rank.EN),
        Nurse("M.T. Petersen", Rank.EN),
        Nurse("N.J. Festus", Rank.EN),
        Nurse("F.B. Jano", Rank.EN),
        Nurse("N.S. Matuka", Rank.EN),
        Nurse("L. Kuhlenelua", Rank.EN),
    ]

    # The one clearly-legible leave on the register: D.D. Dhlamini, vacation all week.
    leave = [
        LeaveEntry(
            nurse_name="D.D. Dhlamini",
            start=WEEK_START,
            end=WEEK_START + datetime.timedelta(days=6),
            leave_type=LeaveType.VACATION,
        )
    ]

    # Cold start: no prior streaks recorded (to be confirmed in M8).
    carry_over = {n.name: 0 for n in nurses}

    return RosterInput(
        week_start=WEEK_START,
        nurses=nurses,
        carry_over=carry_over,
        requests=[],  # D(r) requests to be transcribed / confirmed in M8
        leave=leave,
        config=FacilityConfig(),
    )
