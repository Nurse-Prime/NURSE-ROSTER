# 029 — A usable day roster before night duty

- **Date:** 2026-10-13
- **Owner:** Primus

## Context

Night duty (v2) was the next feature on the table. At the same time the live
app cannot be used by a first-time supervisor without asking Primus, supervisors
work from their phones, and the testers' WhatsApp group went quiet while the app
was down. In big hospitals each ward's day team and night team have separate
supervisors, so the day roster does not depend on night duty to be useful.

## Decision

In this order:

1. Finish fixing what is broken in the live app.
2. Redesign the day flow for a phone.
3. Get 3–5 real off-duty drafters using it every week.
4. Then build night duty.

Night-duty *rules* are gathered alongside, in conversation, and written into
the spec for approval. No night-duty code until step 3 is reached.

## Why

In Primus's words: the app as it stands "sucks, and somebody wouldn't figure it
out how to use the app without asking me" — and the supervisors are on phones,
because "eighty percent of them [the government computers] are not working."

## Rejected alternatives

- **Build night duty now** — doubles the parts of the app nobody can use yet,
  and the day supervisor it would sit beside doesn't need it.
- **A native mobile app** — the existing PWA already installs on Android and
  iPhone; the gap is a phone-friendly layout, not a new app.
