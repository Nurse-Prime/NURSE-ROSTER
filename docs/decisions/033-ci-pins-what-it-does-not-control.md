# 033 — CI pins what it does not control

- **Date:** 2026-12-03
- **Owner:** Claude (implementation decision, fixing broken CI)

## Context

CI went red without any change on our side, in two ways at once:

- From 2026-11-14 every job died in setup:
  `The version '3.14.5' with architecture 'x64' was not found for Ubuntu 26.04.`
  GitHub moved `ubuntu-latest` to 26.04, and `actions/setup-python` has 3.14.5
  builds for 22.04 and 24.04 only (3.14.6 and later also build for 26.04). The
  workflow reads `.python-version`, which Render also reads to choose the
  production Python.
- With setup fixed, the application tests died at `supabase start`:
  `inbucket in supabase/config.toml is no longer supported. Use local_smtp
  instead.` The workflow asked `supabase/setup-cli` for `latest`. The last green
  run (2026-10-31) got v2.122.0; v3.0.0 (2026-11-02) dropped the `[inbucket]`
  section our config still uses, and CI now got v3.5.0.

## Decision

- All four jobs run on `ubuntu-24.04`.
- The Supabase CLI is pinned to `2.122.0`, the version of the last green run.

## Why

Python and app dependencies were already pinned exactly; the runner image and
the CLI were the two things left on "latest", and each broke CI on someone
else's release day. Pinning them makes CI change only when this repo changes.
`.python-version` stays the single pin for CI and Render, so CI keeps testing
the exact Python that serves nurses. Moving to Ubuntu 26.04 or Supabase CLI v3
becomes a deliberate change with its own pull request: v3 needs
`supabase/config.toml` migrated from `[inbucket]` to `local_smtp`.

## Rejected alternatives

- **Bump `.python-version` to 3.14.10** — also fixes setup and picks up patch
  releases, but changes the production runtime inside a CI repair. Worth doing
  as its own change, with a deploy check.
- **Pin only the Python minor in CI (`python-version: 3.14`)** — CI and
  production could then run different Pythons.
- **Migrate `config.toml` to CLI v3 now** — a larger change with unknowns (v3
  may change more than the mail section, and local development runs a v2 CLI),
  made under pressure. It gets its own pull request.
