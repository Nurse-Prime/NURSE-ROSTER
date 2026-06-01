# Production-Grade Quality Checklist
### Nurse Roster Generator — "Are we good?" gates

This is **not** a to-do list. Each line is a statement that should be **true** when you're done with that area. If it's true, that part of your software is sound.

**The one principle behind the tiers:** the real danger for a solo first-time builder is not skipping security — it's trying to do *everything* at once and never shipping. So each item is tagged with *when* it must be true:

- **[T0] From the first commit** — costs almost nothing now, painful or impossible to retrofit later.
- **[T1] Before a real nurse touches it** — the moment someone's actual data is in it.
- **[T2] Before you charge money / publish to the stores** — the paid-product and app-store bar.
- **[T3] As you grow** — matters once you have real volume; premature now.

Work top-down. Don't reach for a [T2] item while [T0] items are still false.

---

## 1. Architecture & structure

- [ ] **[T0]** The **engine** (rules in → roster out) is a standalone module with **no knowledge** of the interface, database, or payments. You could swap the entire front-end and the engine wouldn't change.
- [ ] **[T0]** There is one **single source of truth** for each rule. The "≥1 RN per block" rule is written in exactly one place, not copy-pasted.
- [ ] **[T0]** Configuration (coverage targets, hour caps) is **data, not hard-coded** scattered through the logic.
- [ ] **[T1]** Layers are clean: data model → engine → application/API → interface. Each only talks to the one below it.
- [ ] **[T3]** The app is **stateless** where it can be (no important state living only in memory), so it can run on more than one machine later.

## 2. Clean code & maintainability

- [ ] **[T0]** A formatter and linter run automatically (Python: **ruff** + **black**). Code style is never a manual debate.
- [ ] **[T0]** **Type hints** are used throughout; you run a type checker (e.g. **mypy** or **pyright**) with no errors.
- [ ] **[T0]** Names say what things are. Functions are small and do one thing. No commented-out dead code committed.
- [ ] **[T1]** Any non-obvious rule has a one-line comment explaining the *why* (e.g. "12h rest auto-satisfied in day-shift — see spec H6").
- [ ] **[T1]** No function is so long you can't see it on one screen without scrolling, without good reason.

## 3. Correctness & testing

- [ ] **[T0]** The engine has **automated unit tests**: one per hard constraint, proving a roster that violates it is rejected and a valid one is accepted.
- [ ] **[T0]** There is a **golden/regression test**: feed the real Aranos week, assert the output is legal and matches an approved expected result. If a future change breaks it, you find out instantly.
- [ ] **[T0]** **Infeasibility is tested**: an impossible week (too few RNs) must return "infeasible," never a silently-broken roster.
- [ ] **[T1]** Edge cases are covered: everyone requesting the same day, all leave at once, a single-nurse facility, a nurse entering with a 6-day carry-over streak.
- [ ] **[T2]** Tests run **automatically on every push** (CI, e.g. GitHub Actions) and a red build blocks release.
- [ ] **[T2]** Critical logic (the engine) has high, deliberate test coverage. You know the number and it's not an accident.

## 4. Version control & backup

- [ ] **[T0]** Everything is in **git**, hosted remotely (GitHub/GitLab). Your laptop dying loses nothing.
- [ ] **[T0]** A proper **`.gitignore`** exists; `venv/`, secrets, and local junk are never committed.
- [ ] **[T0]** Commits are small and message-meaningful ("add RN-floor constraint," not "stuff").
- [ ] **[T1]** Real work happens on branches and merges via review (even self-review), so `main` is always runnable.

## 5. Security

- [ ] **[T0]** **No secret ever lives in source code or git history** — API keys, DB passwords, payment keys all come from environment variables / a secrets manager.
- [ ] **[T1]** You **do not roll your own authentication.** Use a proven provider (e.g. Auth0, Clerk, Supabase Auth, Firebase Auth). If you ever store passwords yourself, they're hashed with bcrypt/argon2 — never plain text.
- [ ] **[T1]** **Authorization is enforced server-side:** a user can only ever see and edit *their own* facility's data. This is checked on the server, never trusted from the client.
- [ ] **[T1]** **All input is validated** before it reaches the engine or database. Never trust data from the client.
- [ ] **[T1]** All traffic is **HTTPS/TLS**. No plain HTTP anywhere.
- [ ] **[T2]** Dependencies are **scanned for known vulnerabilities** (e.g. `pip-audit`, GitHub Dependabot) and you patch them.
- [ ] **[T2]** Data is **encrypted at rest** (most managed databases do this by default — confirm it).
- [ ] **[T3]** Rate limiting and basic abuse protection on public endpoints.

## 6. Data, privacy & compliance

- [ ] **[T1]** You collect **only the data you actually need** (names, ranks, schedules — not ID numbers you don't use).
- [ ] **[T1]** Automated, **tested database backups** exist. You have actually restored one and confirmed it works — an untested backup is not a backup.
- [ ] **[T2]** A real **Privacy Policy** and **Terms of Service** exist, written for what the app actually does.
- [ ] **[T2]** Users can **export their data** and **delete their account + all associated data** (this is also a hard store requirement — see §13).
- [ ] **[T2]** You've checked **Namibian data-protection obligations** for handling staff personal data, and your policy reflects them.
- [ ] **[T2]** You can answer "what happens to a nurse's data when they leave a facility / cancel" — and the app does that.

## 7. Reliability & error handling

- [ ] **[T0]** The engine **never returns a wrong-but-plausible roster.** It returns a valid roster or an explicit "infeasible + reason." (This is your core trust property.)
- [ ] **[T1]** No operation **fails silently.** Every error is either handled or surfaced clearly to the user.
- [ ] **[T1]** **Bad input degrades gracefully** — a clear message, not a crash or a stack trace shown to the nurse.
- [ ] **[T1]** The solver has a **time limit**; if a huge facility can't solve fast, it returns a sensible message rather than hanging forever.
- [ ] **[T2]** Saving a roster is **safe against interruption** — a dropped connection mid-save never corrupts existing data.

## 8. Observability (knowing what's happening)

- [ ] **[T1]** **Structured logging** exists — you can reconstruct what happened when something goes wrong. (Never log passwords or personal data.)
- [ ] **[T2]** **Error tracking** is wired up (e.g. **Sentry**) so you're alerted to crashes in production before users complain.
- [ ] **[T2]** You keep an **audit trail** for roster changes (who generated/edited which roster, when) — important in a healthcare/compliance setting.
- [ ] **[T3]** Basic **uptime/health monitoring** with alerts if the service goes down.

## 9. Performance & scalability

- [ ] **[T1]** Generating a roster for a realistic facility (your real ward size) returns in a **comfortable, bounded time** you've measured.
- [ ] **[T2]** Database queries are indexed for the common lookups; no obvious slow paths.
- [ ] **[T3]** Load is understood: you know roughly how many concurrent users one instance handles and how you'd add more.
- [ ] **[T3]** Caching is used only where you've *measured* a need — not speculatively.

## 10. Payments & subscriptions

- [ ] **[T2]** **Card data never touches your servers.** A proper provider handles it (note: Stripe/PayPal are not workable for collecting from Namibia — you'll need a locally-viable gateway; settle this before launch).
- [ ] **[T2]** Subscription lifecycle is handled: sign-up, renewal, **failed payment**, cancellation, and what access a lapsed user keeps or loses.
- [ ] **[T2]** Prices, trials, and what happens at expiry are defined in one place and tested.
- [ ] **[T3]** Receipts/invoices and basic revenue records exist for your own bookkeeping.

## 11. UX & product quality

- [ ] **[T1]** **Onboarding is dead simple** — a nurse can set up their team and get a first roster without you on the phone.
- [ ] **[T1]** **Offline / poor-connectivity behaviour is deliberate.** Many Namibian facilities have weak data; the app must fail gracefully or work offline-first, not just spin. Decide this consciously.
- [ ] **[T1]** Error messages are in **plain language a nurse understands**, not developer-speak.
- [ ] **[T2]** Empty states, loading states, and "this week can't be staffed" states all look intentional, not broken.
- [ ] **[T2]** Basic **accessibility**: legible text sizes, adequate contrast, works on the cheap Android phones your users actually own.
- [ ] **[T2]** The generated roster is **easy to export/share** in a form they already use (print/PDF/image), because it has to slot into the existing approval workflow.

## 12. Deployment & operations

- [ ] **[T1]** **Dev and production are separate.** You never test against real users' live data.
- [ ] **[T2]** Deploys are **repeatable and one-command/automated**, not manual file copying.
- [ ] **[T2]** You can **roll back** a bad release quickly.
- [ ] **[T2]** Production secrets live in the host's secret store, set once, never in the repo.

## 13. App Store / Google Play readiness *(only when you go mobile)*

- [ ] **[T2]** **In-app account deletion exists** — both Apple (required since 2022) and Google Play (since 2024) will reject/remove apps without it.
- [ ] **[T2]** A **public account-deletion web URL** exists (Google requires it): HTTPS, reachable **without logging in**, linking straight to the deletion request, stating what's deleted, what's retained and why, and how long it takes.
- [ ] **[T2]** Google Play **Data Safety form** and Apple **privacy "nutrition" labels** are filled in and truthfully match what the app collects.
- [ ] **[T2]** A reachable **support contact** and a hosted **privacy policy URL** are in the store listing.
- [ ] **[T2]** Correct **age rating**, app metadata, screenshots, and you've read the relevant platform review guidelines.
- [ ] **[T3]** **Crash-free rate** is monitored and high; you watch store reviews and crash reports.

## 14. Legal & business

- [ ] **[T2]** The business exists in a form that can legally take subscription money.
- [ ] **[T2]** Terms of Service limit your liability appropriately (you generate a *suggested* roster; the nurse-in-charge remains responsible for the final approved schedule — say so explicitly).
- [ ] **[T2]** It's clear in writing that the tool is a scheduling aid, **not** a substitute for the in-charge's and matron's professional judgment.

## 15. Documentation

- [ ] **[T0]** A **README** explains how to set up and run the project from zero (future-you will forget).
- [ ] **[T1]** The **engine spec** and **project brief** are kept up to date as the rules evolve — they are the source of truth, code follows them.
- [ ] **[T2]** A short **runbook**: how to deploy, restore a backup, and what to do when the common things break.

---

## If you're starting *today*, this is your whole list (the [T0] gates)

1. Git + remote host + `.gitignore` (no secrets, no `venv/`).
2. Engine is a standalone module, separate from everything else.
3. Each rule lives in exactly one place; config is data.
4. Formatter + linter + type checker run clean.
5. Unit tests per hard constraint + the Aranos golden test + an infeasibility test.
6. The engine never returns a wrong roster — valid, or "infeasible + reason."
7. A README that gets someone from zero to running.

Everything else has a later, correct moment. Get these seven true and your foundation is genuinely production-grade from the first commit — which is exactly what you asked for.
