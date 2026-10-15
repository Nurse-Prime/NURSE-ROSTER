# 032 — Marks are kept in the tab until the roster is made

- **Date:** 2026-10-13
- **Owner:** Claude

## Context

Days off and leave marked on the register lived only in the open page until
"Make the roster" posted them. Opening Team or Settings, the phone's Back
button, or saving a new nurse lost every mark. "Redo this week" (decision 031)
also needs to carry a made week's marks back to the register.

## Decision

Marks are kept in `sessionStorage` per ward and week (`nr-marks:<unit>:<week>`)
as she makes them, restored when the register opens on that week, and dropped
once the week is made. A mark the server stamped back after a refused generate
wins over the kept copy. "Redo this week" writes the made week's D(r) and leave
cells into the same key before the confirm page.

Leave comes back without its kind (the stored week keeps none) and posts as
annual leave; the engine treats every kind of leave the same.

## Why

Marks are a draft of one week, typed by one person on one phone, minutes before
she makes the roster. The tab is the right lifetime for that: nothing new on
the server, no schema change, and nothing left behind on a shared phone once
the tab closes. Typed-but-unsaved names, which are not kept, get a leave-page
warning instead.

## Rejected alternatives

- **Store marks on the server** — survives a closed tab, but needs a table and
  a write per tap for a draft that lives a few minutes.
- **Only warn before leaving** — stops the loss, but still makes her choose
  between her marks and the page she needed.
- **Carry redo marks in the session cookie** — a ward with a lot of leave can
  exceed the cookie's 4 KB.
