# 042 — Double-pay hours are shared, Sundays and public holidays together

- **Date:** 2026-12-16
- **Owner:** Primus (the rule and the calendar source); Claude (the surplus measure and the warning)

## Context

Users asked (relayed 2026-12-01) for overtime days to be shared equally, "not
for someone to have 7 Sundays while the other has nothing". The engine knew no
public holidays, and S16 rotated Sundays only, counting fulls and halves over
the last 4 stored weeks.

## Decision

- **Primus:** a public holiday is staffed like any other day and changes no
  hours; it is paid double, like Sunday. Sundays and public holidays share one
  measure, each nurse's double-pay hours, over 12 months, judged per week she
  was on the team. This supersedes S16's "~1 full + ~3 half Sundays per cycle"
  mix. Holiday dates come from a built-in Namibian calendar (Public Holidays
  Act 26 of 1990, including the Monday after a Sunday holiday) plus the
  in-charge's own marks to add a declared day or remove one.
  A Sunday or holiday she spends on leave or a requested day off counts as
  taken, a half shift (6h); a routine rest day the tool gave her there counts
  as missed, so she is still owed her share.
- **Claude:** the measure is a surplus in hours (her hours minus the team rate
  times her weeks), not a rate, so one full shift always weighs 11h however
  long the window. The old "no full Sunday in N weeks" warning becomes "at
  least 11h behind on double-pay hours", which matches a measure where an even
  nurse may hold only halves. Marks are per facility: holidays are national.
  The gap S16 prices counts up to two full shifts (22h), so a far-behind nurse
  never makes a premium shift cost more than a missing staff member (S13).
  The account export carries the marks (format 5).

## Why

**Primus:** "public holidays are worked normal as other days — its just that
they are claimed as overtime hours … no hours are disturbed." And: "one can
have few holidays but more sundays … they both have the same weight when it
comes to getting paid." On leave and requested days off: "their PH and
Sundays counts as taken/worked, not missed … they got rest! and you cant get
both!" But routine rest days "count as missed double pay … they didn't choose
to be off it was just their turn". The credit is 6 hours.

**Claude:** a rate over 52 weeks dilutes one shift 52-fold and stops steering.
Uncapped, a nurse 150h behind made every colleague's holiday shift cost 409,
over three times S13's 120, and thinned the holiday to the legal minimum.

## Rejected alternatives

- A separate holiday rotation: a nurse even on each count can be behind on pay.
- Holidays as extra Sundays in the 4-week count: they vanish within a month.
- Count and display only: does not make shares equal.
- Built-in calendar only: a presidentially declared day would wait on a code change.
