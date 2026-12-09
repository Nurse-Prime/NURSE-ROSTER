# Build plan — what is next

The engine (v1), the application layer, the web interface and the
productization stages P0–P6 are built and live; their history is in
[`docs/history/build-log.md`](history/build-log.md). The architecture-fixes
plan that followed (`docs/superpowers/plans/2026-10-04-architecture-fixes.md`)
is complete through fix 8. This page lists only what remains, grouped by what
it is waiting on. Nothing here is scheduled; each item starts when its owner
says so.

## Waiting on a measured trigger

- **Fix 7c, background solve.** Revisit when any of these is measured on the
  live host: p95 generate latency above 15 seconds, more than one generate in
  flight at once in the logs, or more than 30 active facilities. The design
  to use then (a job row, a worker process, a polling page) is to be recorded
  as a decision when it starts, not re-derived.

## Waiting on a ruling from the in-charge or the owner

- **Clinical SRN.** The spec models one SRN: an office `4-7` Mon–Fri outside
  coverage. A clinical SRN who works floor shifts is not representable. A
  spec-first milestone: amend the spec before the engine, after rulings on
  whether it is a per-nurse flag or a facility setting, whether she counts
  toward the RN floor, and her paid hours.
- **Midwife versus accoucheur.** The gendered title for a nurse who practises
  midwifery. Needs a `gender` field, a spec update, and a derived helper that
  never stores the word. Drives no scheduling rule.
- **Public-holiday input.** Spec S3 counts public-holiday work for fairness,
  but the model has no public-holiday input. Deferred unless a facility
  needs it.
- **Real leave categories.** The five engine leave types are kept until the
  in-charge confirms her facility's actual set. Their short codes on the
  register (Ann, Sick, Vac, Comp, Wksp) were ruled 2026-12-08 and the kind is
  stored with each week (decision 039).
- **The Afrikaans catalog.** A first draft in `web/i18n.py`, flagged
  `# review`; the in-charge corrects it. Adding a language is one more
  column.
- **A configurable weekly hour budget.** The H10 table generalised to a
  chosen budget, a future paid tier (spec §9). v1 is the 40-hour week only.

## Deferred by the v1 guardrails (CLAUDE.md)

Payments and subscriptions, night-duty rostering (v2), maternity-specific
rules, mobile app-store packaging, pay calculation. Not built unless the
owner explicitly asks.

## Small engineering items, no ruling needed

From the architecture-fixes plan's "not in this plan" list:

- The engine test suite's own runtime (about 30 to 40 minutes on CI; per-test
  budget tuning).
- Giving the engine's `Nurse` an id, following decision 020.
- Removing the `srn_name` sentinel threaded through `engine/warnings.py`.
- Re-verifying the Supabase token on every request instead of trusting the
  signed session cookie (decision 012 lists it as a later round).

## Owner-side actions outside the code

Recorded in the build log's hardening pass and still the owner's to confirm:
Supabase backups are on and one test-restore has been done; the Privacy
Policy and Terms have had legal review.

## How work is run

One branch and one pull request per change, merged only on a completed green
CI run (decisions 015 and 017). Anything expensive to reverse gets a record
in `docs/decisions/` in the same pull request. The spec stays authoritative
for every scheduling rule; when it is unclear, the work stops and asks.
