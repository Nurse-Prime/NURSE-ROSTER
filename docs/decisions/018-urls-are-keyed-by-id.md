# 018 — URLs are keyed by id; names are data

- **Date:** 2026-10-07
- **Owner:** Claude (implementation decision inside fix 2b of the approved
  architecture-fixes plan; user-visible, so recorded)

## Context

Every roster-unit page was addressed by the names the in-charge typed:
`/facility/<name>/…` for a clinic and `/facility/<name>/d/<department>/…`
for one ward of a hospital. That meant every unit route was declared twice
(eighteen pairs), the resolver had to reject a facility addressed the wrong
way for its kind, a rename moved every page and broke every bookmark, and the
request log had to redact paths because a name could appear in one.

## Decision

- A roster unit is addressed by its department id: `/d/<id>/sheet`,
  `/d/<id>/team`, and so on. A facility (the building) is addressed by its
  facility id: `/f/<id>` for the departments landing, `/f/<id>/departments/new`,
  `/f/<id>/delete`. `/facility/new` stays, since nothing exists yet to key on.
- Every id-keyed view resolves through one funnel that loads the record and
  checks its owner against the signed-in account. An id that is unknown or
  belongs to someone else is a 404, never a 403: the URL must not confirm that
  something exists behind it.
- The old name-keyed URLs stay routed for one release as permanent redirects
  onto the unit's register (or a hospital's landing), owner-scoped the same
  way. The page they named within the unit is not preserved.
- Paths carry only ids, so the request log and the error tracker log them as
  they are. The nurse-name redaction is gone with the route it existed for.
  A test asserts that no route rule takes a free-text converter outside the
  legacy redirect, the language switch and the week date.

## Why

Names are what the in-charge calls things; an address must not change when
she corrects a spelling. One rule per route halves the surface to read and
test, and the owner check becomes one function instead of a lookup that
happened to be owner-scoped by name.

## Rejected alternatives

- **Slugs derived from names** — stable only until a rename, which is the case
  that matters; and still a per-owner uniqueness problem.
- **Keep the name URLs and add id ones** — doubles the routes again, for the
  sake of URLs nobody types by hand.
- **Preserve the exact page on a legacy redirect** — more code to carry for a
  release, for bookmarks that almost all point at the register anyway.
