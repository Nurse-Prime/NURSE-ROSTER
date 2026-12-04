# 036 — The database stays on the free plan, kept awake by a twice-daily probe

- **Date:** 2026-12-03
- **Owner:** Primus (staying on the free plan); Claude (how the probe works)

## Context

Supabase paused the production database on 2026-12-01 after weeks without
users: sign-in broke and every Render deploy failed at boot. The free plan
pauses a project after about seven days of low user database activity, and it
makes no automatic backups. The Pro plan (about US$25 a month) never pauses
and keeps seven days of daily backups.

## Decision

- Production stays on Supabase's free plan, to be upgraded once there are
  users.
- `GET /healthz/db` makes one real read of a user table on a pooled connection
  that is never scoped to an owner, so Row-Level Security shows it no rows. It
  answers `{"status": "ok"}`, or 503 `{"status": "unavailable"}` plus a
  `db_unreachable` log line carrying only the exception's class name.
- `.github/workflows/keep-alive.yml` calls it at 05:17 and 17:17 UTC. A failed
  run is the outage alert.

## Why

- **Primus:** "free plan to save money, I will upgrade later when I get users."
- **Claude, on the probe:** it goes through the live app, so it uses the same
  connection path and database role as a nurse's request, and no database
  credential leaves Render. A failed run doubles as a "database is down"
  email. It costs about 60 of the 2,000 free Actions minutes a month.
  `get_connection()` still refuses every request without an owner; the probe
  has its own helper, which reads no one's data.

## Accepted risks

- Supabase says a few requests a day are usually enough to prevent a pause,
  not that they always are. Its warning email, about a week before a pause,
  is the backstop.
- There are no automatic backups while on the free plan. How to back up
  until the upgrade is an open decision for Primus.
- GitHub can delay or drop a scheduled run under load; two runs a day leave
  margin.

## Rejected alternatives

- **Upgrade to Pro now:** never pauses and adds backups, but costs money
  before there are users (Primus).
- **Do nothing and act on Supabase's warning email:** one missed email and
  sign-in breaks for users.
- **`pg_cron` inside the database:** may not count as user activity.
- **Connect to the database straight from GitHub:** puts a production
  database credential in GitHub.
- **A Render cron job:** costs money.
- **`SELECT 1`:** Supabase counts user queries; a read of a real table is the
  closer match.

## When this changes

On the upgrade to a paid plan, delete the schedule. `/healthz/db` can stay
as an uptime check.
