# 011 — Static assets are content-versioned; the service worker's cache name is derived

- **Date:** 2026-09-30
- **Owner:** Claude (implementation decision inside the existing PWA direction —
  no user-visible behaviour changes except that style fixes now actually arrive)

## Context

The service worker serves static files cache-first and only let go of them when
someone remembered to bump `CACHE_VERSION` by hand. It was last bumped on
2026-08-20; two production commits changed `style.css` after that (the Team-page
rotation summary and the bulk team editor), so every phone that had the app
installed kept the old stylesheet and rendered the new features unstyled. It also
cached failed responses, so a 5xx during a deploy could be served forever.
Found by the 2026-09-30 whole-project review.

## Decision

- Every stylesheet and script URL built with `url_for('static', …)` carries
  `?v=<first 10 hex of the file's SHA-256>` (`web/assets.py`, applied by a
  `url_defaults` hook in `create_app`). A changed file has a new URL, so a
  cache-first rule can never serve the old copy under it.
- Fonts, icons, images and the manifest keep plain URLs: the CSS loads fonts by
  plain URL, so a versioned `<link rel=preload>` would stop matching and the font
  would download twice.
- `sw.js` moved from `web/static/` to `web/templates/` and is rendered by
  `/sw.js`. Its shell list uses the versioned URLs, and `CACHE_VERSION` is
  `roster-` + a hash over every stylesheet, script, the manifest, and the
  `sw.js`, `offline.html` and `base.html` templates. Any change to those ships a
  new worker; its `activate` step deletes every older cache.
- The worker only caches responses with `response.ok`.

## Why

The manual bump already failed once in production, silently, and nothing in a
review of a CSS change reminds anyone that a different file needs editing. Tying
the version to the bytes removes the step instead of adding a checklist item.

## Rejected alternatives

- **Network-first for static files** — simpler, same freshness, but one extra
  round trip per asset per page load; on weak rural data that is the slowest part
  of the page, and the product must work on poor connectivity (checklist §11).
- **Version from the deploy commit (`RENDER_GIT_COMMIT`)** — every deploy would
  re-download every asset on every phone, even when no asset changed.
- **Keep the manual bump plus a test that fails when CSS changes without it** —
  still a step a person has to take; the derived version needs none.
