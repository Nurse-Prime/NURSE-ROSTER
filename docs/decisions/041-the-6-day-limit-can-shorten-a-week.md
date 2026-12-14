# 041 — The 6-day limit can shorten a week, like a requested day off

- **Date:** 2026-12-14
- **Owner:** Primus (the rule); Claude (how the engine computes it)

## Context

Replaying Aranos's week of 13–19 Dec from the 12 Dec sheet: R.K. Vatuva (2 days
in) and L. Kühlewind (3 days in) both requested Fri+Sat off. That leaves 5
workable days, H10 requires 5 shifts, so each must work Sun–Thu: 7 and 8 days
in a row. Strict H7 refused the week; the handover rule (decision 040) let them
overrun with a warning that blamed staffing, which was not the cause. Fri+Sat
requests are common (4 on the 19 Dec sheet), so from week 2 on this would
refuse ordinary weeks.

## Decision

- **Primus:** option A — cut her week. When her own requests, leave and the run
  she carried in leave fewer days she can legally work, her week is the
  shorter H10 row (e.g. 2 full + 2 half, 34h), with one more rest day. Chosen
  over refusing (B) and allowing the overrun (C).
- **Claude:** "workable days" becomes min(7 − pins, most days she can legally
  work), computed in one function beside the H10 table, from her pins and
  carry-over only, with the seam read strictly even on a handover week (so the
  cut wins over a decision-040 overrun for these personal cases). The
  pre-solve capacity check keeps the pin-only count: it is an upper bound on
  supply, so it stays sound. The shortened-week warning names the cause.

## Why

**Primus** chose A from the three options presented, without adding his own
reason. The case put to him: it is the only option that keeps both the 6-day
law and the 40-hour cap without refusing a common request pattern.

**Claude:** personal and deterministic like a pin, so it can never become a
trade of her hours against coverage, which is what H10 exists to forbid.

## Rejected alternatives

- Refuse (B): lawful, but refuses ordinary weeks with Fri+Sat requests.
- Allow the overrun (C): what the paper roster does; breaks H7 every week.
