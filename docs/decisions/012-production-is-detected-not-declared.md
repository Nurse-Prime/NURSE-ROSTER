# 012 — Production is detected, not only declared

- **Date:** 2026-09-30
- **Owner:** Claude (implementation decision inside the approved P4 "secrets
  from the environment" direction; no user-visible behaviour change)

## Context

The boot guard that refuses development secrets only ran when `ENV=production`
was set. Without it the app booted silently on the in-repo dev `SECRET_KEY`,
with non-Secure cookies and no HSTS. The session cookie is the only thing the
app trusts to say who is signed in (the Supabase token is not re-verified on
each request), so anyone who read the public dev key could forge a session for
any user. One missing environment variable stood between a deploy and a full
account takeover. Found by the 2026-09-30 whole-project review.

## Decision

- `_is_production()` is true when `ENV=production` **or** `RENDER` is set.
  Render sets `RENDER=true` on every service (confirmed in Render's docs,
  2026-09-30), so a deploy that forgot `ENV` still gets the guard, Secure
  cookies and HSTS.
- The guard also refuses `SECRET_KEY` equal to the in-repo dev value — setting
  the known key is as bad as not setting one.
- Sentry's environment follows the same switch, so a detected deploy's alerts
  are filed under "production".

## Why

A safety check that depends on remembering to switch it on fails open on
exactly the deploy where someone forgot. Detection makes the safe state the
default on the one host we run on; `ENV=production` still works everywhere
else.

## Rejected alternatives

- **Require an explicit `ENV=development` for dev defaults** — safest in
  principle, but every local run, test and CI job would need it, and a missing
  variable on a laptop would stop work for no security gain.
- **Verify the Supabase token on every request instead** — removes the single
  point of trust, but it's a larger auth change (JWT verification, key
  rotation) for a later round, not a boot-guard fix.
