# Settings as rows, not paragraphs

- **Date:** 2026-12-17
- **Status:** approved by Primus 2026-12-17 ("yes go ahead")

## Intent

Primus, after the navigation frame shipped: *"everything looks amazing except
the settings page itself, that looks like an essay … according to UI/UX best
practices it should not be like that."*

## What changes (`web/templates/settings.html` only, plus strings and CSS)

- **Your team**: the two paragraphs become a facts list. Team (`N nurses · R
  RNs`), Staff per shift (`about S`), Legal minimum (`MIN nurses · 2 RNs`),
  Hours & days in a row (`Set by law`).
- **Options**: one row per setting, made of a label, a one-line summary and a
  **switch** showing On/Off.
  - The switch is the same POST form as today, rendered as
    `<button role="switch" aria-checked>`, so it still needs no JavaScript.
  - The long explanation sits under **How it works** (`<details>`), so nothing
    is lost.
- **The supervision condition stays visible** under the short-staffed row,
  using the existing vetted wording. It was Primus's condition for shipping
  short-staffed mode (2026-07-17), so it is never hidden behind a tap.
- **The "team too small" nudge** stays a highlighted line, shown only when it
  applies.
- **The delete action** is unchanged, at the bottom.
- **Strings:** the strings the new page no longer uses are removed. New
  strings get Afrikaans drafts marked `# review`.

## Approaches

One sensible way: standard settings rows (label, value or switch,
progressive disclosure for details).
- **Rejected: a sub-page per setting.** It is a tap deeper for two switches.
- **Rejected: shortening the paragraphs only.** It is still prose, with no
  at-a-glance state.

## Not changing

The routes, POST values, flashes and the meaning of either setting.
