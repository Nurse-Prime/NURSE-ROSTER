# 033 — CI runs on a pinned Ubuntu, not `ubuntu-latest`

- **Date:** 2026-12-03
- **Owner:** Claude (implementation decision, fixing broken CI)

## Context

By 2026-11-14 every CI job failed in setup, before any test ran:
`The version '3.14.5' with architecture 'x64' was not found for Ubuntu 26.04.`
GitHub moved `ubuntu-latest` to 26.04, and `actions/setup-python` has 3.14.5
builds for 22.04 and 24.04 only (3.14.6 and later also build for 26.04). The
workflow reads `.python-version`, which Render also reads to choose the
production Python.

## Decision

All four jobs in `.github/workflows/ci.yml` run on `ubuntu-24.04`.

## Why

It fixes CI without touching production. `.python-version` stays the single
pin for both CI and Render, so CI keeps testing the exact Python that serves
nurses. Moving to a newer Ubuntu is a one-line change, made when it is needed
rather than whenever GitHub decides.

## Rejected alternatives

- **Bump `.python-version` to 3.14.10** — also fixes CI and picks up patch
  releases, but it changes the production runtime inside a CI repair. Worth
  doing as its own change, with a deploy check.
- **Pin only the Python patch in CI (`python-version: 3.14`)** — CI and
  production could then run different Pythons, which is the drift this pin
  exists to prevent.
