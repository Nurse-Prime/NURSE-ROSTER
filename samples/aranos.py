"""Aranos Health Centre — real weekly input for the engine (golden-test baseline).

Transcribed from the off-duty register photo (week ending Sat 06 Jun 2026) and
confirmed with the nurse-in-charge on 2026-06-02: names, ranks, the Sun/Mon
requested-off and night-shift returns, D.D. Dhlamini's vacation, and each nurse's
carry-over streak. Night-duty staff are intentionally excluded (v2).
"""

import datetime

from engine.config import FacilityConfig
from engine.model import DayOffRequest, LeaveEntry, LeaveType, Nurse, Rank, RosterInput

# The Sunday that begins the week ending Sat 06 Jun 2026.
WEEK_START = datetime.date(2026, 5, 31)


def aranos_input() -> RosterInput:
    """Return a RosterInput for the (draft) Aranos day-duty roster."""
    nurses = [
        Nurse("A.M. Uukongo", Rank.SRN),
        Nurse("A.F. Eiman", Rank.RN),
        Nurse("J.P. Fillipus", Rank.RN),
        Nurse("P. Shetunyenga", Rank.RN),
        Nurse("A.K. Mupunga", Rank.RN),
        Nurse("V. Aochamus", Rank.RN),
        Nurse("C.C. Saul", Rank.EN),
        Nurse("D.D. Dhlamini", Rank.EN),
        Nurse("A. Martin", Rank.EN),
        Nurse("R. Namhadi", Rank.EN),
        Nurse("S. Ashimbanga", Rank.EN),
        Nurse("M. Aileka", Rank.EN),
        Nurse("H. Nekundi", Rank.EN),
        Nurse("M.T. Petersen", Rank.EN),
        Nurse("M.J. Fele", Rank.EN),
        Nurse("F.B. Jahs", Rank.EN),
        Nurse("N.S. Matwila", Rank.EN),
        Nurse("L. Kuhlewind", Rank.EN),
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

    # Off Sun 31 May + Mon 1 Jun, back on the 2nd: the three RNs on requested leave,
    # A. Martin (requested), and R. Namhadi & N.S. Matwila returning to day duty from
    # night shift. Modelled as D(r) pins — the engine simply may not schedule them.
    off_sun_mon = [
        "A.F. Eiman",
        "P. Shetunyenga",
        "V. Aochamus",
        "A. Martin",
        "R. Namhadi",
        "N.S. Matwila",
    ]
    requests = [
        DayOffRequest(nurse_name=name, date=WEEK_START + datetime.timedelta(days=d))
        for name in off_sun_mon
        for d in (0, 1)
    ]

    # Trailing consecutive-work streaks as of Sat 30 May (H7 seam). Nurses resting at
    # the seam are 0; only longer runs constrain this week. Confirmed by the in-charge.
    carry_over = {
        "A.M. Uukongo": 0,
        "A.F. Eiman": 0,
        "J.P. Fillipus": 2,
        "P. Shetunyenga": 0,
        "A.K. Mupunga": 4,
        "V. Aochamus": 0,
        "C.C. Saul": 5,
        "D.D. Dhlamini": 0,
        "A. Martin": 5,
        "R. Namhadi": 0,
        "S. Ashimbanga": 2,
        "M. Aileka": 3,
        "H. Nekundi": 4,
        "M.T. Petersen": 2,
        "M.J. Fele": 2,
        "F.B. Jahs": 5,
        "N.S. Matwila": 0,
        "L. Kuhlewind": 3,
    }

    return RosterInput(
        week_start=WEEK_START,
        nurses=nurses,
        carry_over=carry_over,
        requests=requests,
        leave=leave,
        config=FacilityConfig(),
    )
