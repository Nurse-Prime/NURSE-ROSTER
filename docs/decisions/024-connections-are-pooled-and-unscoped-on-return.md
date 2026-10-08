# 024 — Connections are pooled, opened per worker, and unscoped on return

- **Date:** 2026-10-08
- **Owner:** Claude, approved by the user (fix 7a of the architecture-fixes
  plan)

## Context

Every signed-in request opened its own Postgres connection and closed it at
teardown. Against the hosted database that is a TLS handshake and a role
login per page, paid before the first query runs. Decision 022 made each
connection carry its owner as a session setting and deferred one question
to this fix: a pooled connection serves many owners in turn, so what
guarantees the scope of one never reaches the next?

## Decision

- **One pool per process.** `store.open_pool(dsn)` builds a
  `psycopg_pool.ConnectionPool` (one connection kept, at most four) and the
  factory stores it on `app.extensions`. `web/db.py` checks a connection out
  on a request's first use, scopes it to the signed-in owner, and returns it
  at teardown. The store stays the one place the driver is named.
- **Built closed, opened on a worker's first request.** Render runs gunicorn
  with `--preload`, so `create_app()` runs in the master before the workers
  fork. A connection opened there would be inherited by every worker, two
  processes writing one socket. The pool therefore never connects in the
  factory; `get_connection()` opens it, which is a no-op once open.
- **`RESET ALL` on every return.** At teardown `web/db.py` runs
  `store.clear_scope` before handing the connection back, which returns
  every session setting to its default, the owner claim included:
  `auth.uid()` is null and the connection sees and writes nothing until the
  next request scopes it. This happens before the connection is available
  to anyone else. It runs on the request's own thread, not as the pool's
  `reset` hook (see the rejected alternatives), so the connection is back
  in the pool, ready for reuse, when the request ends.
- **Checked before it is handed out.** A connection the server dropped while
  idle is replaced rather than failing the request that drew it.
- **Verified once, not per connection.** The schema check of decision 023
  runs at boot on its own throwaway connection; pooled connections skip it.

## Why

The cost moved is the per-request connect, which on a one-worker host serving
one nurse at a time was most of a cheap page's latency. The invariant kept is
the one decision 022 bought: a connection is one owner's for exactly one
request. Resetting on return rather than scoping on checkout alone means a
bug that reaches the pool without scoping sees nothing, the fail-closed
default, instead of the previous owner's ward. `tests/test_db_pool.py` holds
the proof: the factory leaves the pool closed, requests reuse one
connection, a returned connection answers `auth.uid()` with null, and two
owners served by the same connection each see only their own rows.

## Rejected alternatives

- **Opening the pool in the factory** — simplest, and wrong under
  `--preload` for the fork reason above. A `post_fork` hook in
  `gunicorn.conf.py` would also work but ties correctness to the host's
  start command; opening lazily holds everywhere, tests included.
- **The pool's own `reset` hook for the unscoping** — the obvious home, and
  the first build used it. With a hook, psycopg_pool hands every return to
  a worker thread, so a request arriving right behind another found the
  pool empty and opened a second connection instead of reusing the first;
  the pool grew to its maximum under ordinary page loads and the reuse the
  tests state could not be asserted. The invariant held either way (the
  reset always completes before a connection re-enters the pool), only the
  cost did not. Clearing at teardown costs one round trip on the request's
  thread and leaves the pool deterministic.
- **`DISCARD ALL` instead of `RESET ALL`** — also drops prepared statements
  and temporary objects the app does not use; `RESET ALL` undoes exactly what
  scoping did, and anything else a future session setting might add.
- **Setting the claim to the empty string on return** — the narrowest
  inverse, but it only covers the one setting we know of today.
- **A background solve (fix 7c)** — not a pool question; deferred to its
  trigger in the plan.
