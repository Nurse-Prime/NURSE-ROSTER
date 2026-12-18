# 045 — The engine spec is split so it loads lighter

- **Date:** 2026-12-18
- **Owner:** Primus (to shorten it) · Claude (how it is split)

## Context

`CLAUDE.md` loads the whole engine spec into every session, about 11,000
tokens, and `/usage` flagged it. Most of that was exemption mechanics,
rulings history and reasoning that most tasks never need.

## Decision

The main spec keeps every rule as it applies, with every section number and
rule ID where it was (the code cites them about 170 times). The exemption
mechanics, the input derivations, and the reasoning and history moved, word
for word, into `docs/spec/exemptions.md`, `docs/spec/inputs.md` and
`docs/spec/rationale.md`. Those files are part of the spec and just as
authoritative; a `→` pointer in the main file marks each move. `CLAUDE.md`
says to read the pointed-to section before changing or relying on a rule. The
main file now loads at about 6,700 tokens. A round-trip check confirmed that
putting every moved span back gives the original file byte for byte.

## Why

Primus: *"Fix what /usage flagged."*

Claude, on the layout: moving text word for word, instead of summarising it,
keeps each sentence in exactly one place, so no summary can drift from the
rule it summarises. Keeping the IDs in place keeps every code reference
valid.

## Rejected alternatives

- A short summary file in front of the full spec — two versions of each rule would drift apart.
- Rewriting the spec more tersely — risks changing a rule's meaning, and rule changes are Primus's to rule.
- One file per rule — too many files to read in one pass.
