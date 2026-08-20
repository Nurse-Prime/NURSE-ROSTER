# 007 — The "how many more are needed" bar respects the short-staffed declaration

- **Date:** 2026-08-20
- **Owner:** Claude (implementation decision; it changes no scheduling rule —
  the engine's precheck is untouched — only which sentence the sheet's action
  bar shows)

## Context

The sheet's action bar tells a thin ward how many more nurses it needs before a
week can be generated (design §6). The implementation plan computed that as
`2 * floor - len(floor_nurses)`, matching `engine/capacity.py::precheck_week`.

That formula is the precheck's certainty for an **undeclared** facility only.
A facility under the standing short-staffed declaration is prechecked on an
entirely different, much lower bar (engine spec §1, H3/H4 declared-facility
exemptions): at least one RN on the team, and at least 14 block-presences —
i.e. two floor nurses, not six.

So a declared 1-RN + 3-EN ward — the exact team H4's exemption was written
for — would have been told *"2 more needed"* and never offered generate, while
the engine standing behind that bar would happily have produced its thin week.

## Decision

`_more_nurses_needed` branches on `fac.parent.short_staffed`:

- **undeclared** (the default, and every facility until its in-charge opts in):
  `2 * coverage_floor` floor nurses, exactly as before;
- **declared:** 2 floor nurses (7 block-presences each against the 14 an open
  ward needs), and at least one of them an RN — an all-EN ward is refused
  regardless of the declaration.

## Why

The bar's whole job is to describe her ward truthfully. A bar that withholds
generate from a team the engine would accept turns the declaration into a dead
setting, and does it silently — she would see a number, not a refusal, so there
would be nothing to escalate or appeal. The two numbers are the precheck's own
two branches, read off `engine/capacity.py` rather than re-derived, so the bar
cannot promise a team size the precheck then refuses, or refuse one it accepts.

This mirrors, in the arithmetic only, a rule that still lives in exactly one
place: the engine decides, the bar only anticipates. If the precheck's
arithmetic ever changes, `_more_nurses_needed` is the single web-side caller to
follow it.

## Rejected alternatives

- **Ship the plan's formula unchanged** — leaves the declared-facility path
  unreachable from the new primary screen, which would have been discovered by
  the first short-staffed ward rather than by us.
- **Call `precheck_week` from the view to get the real answer** — exact, and
  removes the arithmetic duplication entirely; rejected because the bar renders
  on every GET and the precheck wants the week's requests and leave, which the
  sheet has not collected yet at that point. Worth revisiting if the precheck
  grows a cheap team-only entry point.
