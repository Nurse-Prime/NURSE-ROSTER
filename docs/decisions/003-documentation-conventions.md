# 003 — Documentation conventions: what gets a docstring, and what doesn't

- **Date:** 2026-08-17
- **Owner:** Primus (both scope calls below were mine; the sweep that applied
  them was delegated)

## Context

A handover review of the whole codebase found production code already close to
fully documented — the engine especially, where every constraint already cited
its spec ID and the ruling that last changed it. Three real gaps remained:

1. ~45 production functions and classes with no docstring at all, concentrated
   in `app/cli.py` (the entire command surface) and the nested Flask
   hooks/closures in `web/`.
2. ~250 test functions with no docstring.
3. No map from a spec rule (H3, S15, …) to the code that implements it, and a
   README module map that had gone stale — it still described
   `FacilityConfig`, "H1–H7", "S1–S9", "191 tests", and `--target/--floor`
   flags that no longer exist.

The goal was explicit: someone new should be able to pick this up and not have
to ask me anything.

## Decisions

1. **Every production function, class, and module gets a docstring — no
   exceptions.** Including private helpers, nested Flask hooks, and one-line
   properties. Verified mechanically: 316 of 316 in `engine/`, `app/`, `web/`,
   `samples/`, `examples/`, `scripts/`.

2. **A docstring says *why*, not *what*.** The code already says what it does.
   `_presences` doesn't get "returns presences" — it gets the reason the lookup
   is conservative (it can only over-state supply, so the precheck can never
   refuse a week that was actually staffable). Where a rule exists because of
   something that happened, the docstring says so and dates it.
   *Amended by decision 025: the docstring says so by citing a decision
   record or spec rule id; the date lives in the record, never in code.*

3. **Tests get docstrings selectively, not uniformly.** A test whose name
   already says everything — `test_h5_no_nurse_exceeds_weekly_hours_cap` — is
   left alone. A docstring is added where the *why* is invisible:
   - fixtures and helpers, especially ones encoding a specific scenario
     (`_tiny_team` is 1 RN + 3 EN = 28 block-presences against 42 needed —
     that arithmetic is the whole reason the test exists);
   - regression guards, which must record what regressed and when
     (`test_carry_forces_rest_claims_sunday_only` guards the PR #59 rollback);
   - anything protecting a rule against silent decay under a time limit.

   **Why not all of them:** a docstring that restates the function name is a
   second copy of the same fact that has to be kept in sync when the test is
   renamed, and it dilutes the ones that carry real information. A well-named
   test is already documentation. This only holds because the test names here
   are genuinely descriptive; if that stops being true, this decision should be
   revisited rather than worked around.

4. **`docs/rule-index.md` is the entry point for reading the code.** One table
   mapping every rule H1–H10 and S3–S17 to the function that implements it,
   plus the domain vocabulary (what a "block" is, what "presence" means, why
   the SRN is excluded from coverage) and an explanation of the two-phase
   solve. The spec stays authoritative; the index is a map to the code, and
   when the two disagree the index is what's wrong.

   Every file and symbol it references is verified to resolve — a handover
   document with a dead pointer is worse than no document, because it costs the
   reader time before they learn not to trust it.

5. **The README's module map is part of the documentation and is kept
   correct.** It is the first thing a newcomer reads, so a stale entry there
   misleads before anything else gets a chance to help. Now includes the
   reading order and the one-way `web/ → app/ → engine/` dependency rule
   (verified: the engine imports neither layer above it).

## Rejected alternatives

- **Docstrings on all ~250 tests, for uniform coverage** — most would restate
  the test name. Coverage as a number is not the goal; a reader who trusts every
  docstring to be worth reading is.
- **Skipping tests entirely, on "a good test name needs no docstring"** — true
  for the assertions, false for the fixtures and the regression guards, where
  the scenario's arithmetic and the history are nowhere in the name.
- **Putting the rule map in module docstrings instead of a separate document** —
  it answers a cross-cutting question ("where does the RN rule live?") that no
  single module owns, so a reader would have to already know the answer to find
  it.
- **Generating API docs (Sphinx/pdoc) from the docstrings** — the audience is
  one engineer reading the source, not a published API surface. A build step and
  a hosted site would be maintenance without a reader. Worth revisiting only if
  the engine is ever consumed by someone who cannot see the code.
