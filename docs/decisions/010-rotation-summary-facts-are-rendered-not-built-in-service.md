# 010 — The Team-page rotation summary is rendered in web.i18n, not built in app.service

- **Date:** 2026-09-12
- **Owner:** Claude (implementation decision — no scheduling rule, spec text,
  or route changes; only where a display string is assembled)

## Context

`app.service.rotation_summary_for` (2026-09-10) built its four per-nurse
sentences — Sunday shift counts, weekend-off counts, and the two overdue
notes — as hardcoded English f-strings, then handed them straight to
`team.html`. Every other user-facing string in the app goes through
`web/i18n.py`'s `{en, af}` catalog; the engine's own `InfeasibleResult` gets
the same treatment via `web.i18n.infeasible_reason`, which takes structural
facts (`reason_key` + params) and renders them in the reader's language,
falling back to English only on a genuine gap.

The rotation summary skipped that path entirely, so switching the app to
Afrikaans relabelled the whole Team page except this one feature — a real
regression against CLAUDE.md's explicit EN/Afrikaans requirement, not a style
nit, and invisible to the existing tests because they only ever asserted the
English sentences.

## Decision

`NurseRotationSummary` (`app/service.py`) now carries structural facts only —
counts, `*_overdue_weeks`/`*_cycle_weeks` (`None` when not overdue),
`sunday_self_requested_misses`, `weekend_teed_up` — never a finished
sentence. A new `web.i18n.rotation_summary_text(summary, lang) ->
RotationSummaryText` renders those facts into the reader's language from six
new catalog keys (`team.rotation.sunday_line`, `.sunday_overdue`,
`.sunday_self_requested`, `.weekend_line`, `.weekend_teed_up`,
`.weekend_overdue`). `web/views.py::team()` calls it once per nurse with
`g.lang` before handing the dict to the template; `team.html` is unchanged,
since the rendered dataclass keeps the same field names the raw one had.

## Why

This is the same split the codebase already committed to for
`infeasible_reason`: the app/service layer stays UI-language-agnostic and
produces facts; `web.i18n` owns every sentence a nurse actually reads. Putting
the fix there — instead of, say, teaching `app.service` about `g.lang` — keeps
one place responsible for language, matches the existing test shape
(`tests/test_i18n.py` already has the analogous
`test_infeasible_reason_renders_params_in_both_languages`), and means the next
display feature has a precedent to follow instead of a second way to do it.

The Afrikaans strings are first-draft, marked `# review` like every other new
entry in the catalog — the established "I draft, you correct" flow, not a
claim of native fluency.

## Rejected alternatives

- **Build the sentences in `web/views.py::team()` instead of `web/i18n.py`** —
  works, but every other parameterised, translated sentence in the app
  (`infeasible_reason`, the sheet's day-off summaries) is a named function in
  `web/i18n.py`, not inline string-building in the view. Keeping the pattern
  in one place was worth the one extra function.
- **Leave the sentences in `app.service` and pass `lang` into
  `rotation_summary_for`** — rejected: it would make the app-service layer
  reach into `web.i18n`'s catalog (or duplicate it), inverting the dependency
  direction `infeasible_reason` established (`web` depends on `app`, never the
  reverse) for no benefit over rendering at the view.
