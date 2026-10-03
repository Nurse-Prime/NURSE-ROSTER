# 015 — The full test suite runs on pull requests only

- **Date:** 2026-10-03
- **Owner:** Primus

## Context

The Free GitHub plan includes 2,000 Actions minutes a month for private repos.
The full pytest job takes 65–87 minutes on GitHub's runners. The first three CI
runs (2026-10-03) used about 250 minutes. Running the suite on every PR and
again on `main` after each merge fits roughly 10–12 merged PRs a month.

## Decision

The Tests job runs only on `pull_request` events. A push to `main` (a merge)
still runs lint/type-check and the dependency audit.

## Why

Chosen by Primus on 2026-10-03 from the options presented, with the reason
attached to that option: it roughly halves CI minutes, keeping the free 2,000 a
month workable.

## Accepted risk

If `main` changes after a PR's tests ran, the exact merged code is not
re-tested. Checklist §3's "tests run on every push" now means every push to a
pull request.

## Rejected alternatives

- **Keep testing `main` after every merge** — safer, but about twice the
  minutes per PR.
