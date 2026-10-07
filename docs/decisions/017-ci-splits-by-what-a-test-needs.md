# 017 — CI runs the application tests on every push and the engine tests on pull requests, split by what each test needs

- **Date:** 2026-10-05
- **Owner:** Claude (implementation decision inside fix 1 of the approved
  architecture-fixes plan). Supersedes decision 015.

## Context

Decision 015 turned the whole test suite off on pushes to `main` because one
job ran everything in 65–87 runner minutes against the free plan's 2,000 a
month. The cost had two unrelated sources: the engine suite's real CP-SAT
solves, and the web tests solving the fixture week for real on every test.
Decision 016 removed the second. The first is the point of the engine suite
and stays.

## Decision

- Every test that asks for a database fixture (`dsn`, `conn`, `db`, `client`)
  is marked `db` at collection time by a hook in `tests/conftest.py`. The split
  is derived from what a test uses, never from a list of files, so a new test
  is in the right job by construction.
- `test-app` runs `pytest -m db` against the Supabase stack on every push and
  every pull request. It takes minutes.
- `test-engine` runs `pytest -m "not db"` with no services, on pull requests
  only, in parallel with `test-app`. It is the slow job, and the one that
  decision 015's push-time exemption now applies to alone.
- `lint` and `audit` are unchanged.

## Why

A push to `main` is the merge of a pull request whose engine run already
passed, so re-running tens of minutes of solves on the merge commit buys
little; re-running the fast application tests buys a check on the merge
itself. Splitting by infrastructure need also halves a pull request's wall
time, because the two jobs no longer queue behind each other.

## Rejected alternatives

- **Move tests into `tests/engine/` and `tests/app/` directories** — the same
  split, but by file location, which a new file can get wrong silently, and a
  move that would churn every `from tests.conftest import …`.
- **Run everything on every push again** — the engine job alone would cost
  what the whole suite cost before, and the budget problem returns.
- **Keep one job** — forgoes the parallelism, and keeps the fast tests hostage
  to the slow ones on every pull request.
