# Sentry 3 Migration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run `init_sentry` on sentry-sdk 3.0.2 with exactly today's privacy behaviour, proven by tests.

**Architecture:** One call changes — `sentry_sdk.init` in `web/observability.py` — swapping the two removed options for an explicit `data_collection` dict and turning off 3.0's new Sentry Logs stream. `_scrub_event` stays as a second, independent layer. Tests in `tests/test_observability.py` pin every privacy property.

**Tech Stack:** Python 3.14, Flask, sentry-sdk 3.0.2, pytest, black, ruff, mypy.

**Spec:** `docs/superpowers/specs/2026-12-04-sentry-3-migration-design.md`

## Global Constraints

- Worktree: `/private/tmp/claude-501/-Users-primus-hq-dev-nurse-roster/df523474-d5ae-446e-9427-ece2088819a1/scratchpad/wt-sentry3`, branch `feat/sentry-3`. Run every command from there.
- Python is always `/Users/primus.hq/dev/nurse-roster/venv/bin/python` (project rule: one venv, never a second). Written below as `$PY`.
- Pin exactly `sentry-sdk[flask]==3.0.2`.
- Nothing new may reach Sentry; nothing billable may be enabled (spec anti-goals).
- `sentry-sdk` stays optional: lazy import inside `init_sentry`, inert without `SENTRY_DSN`.
- Code stays lean: no rationale blocks; one pointer comment `# see docs/decisions/038-*.md` where the config is.

## Facts about 3.0.2 (read from the installed package source)

- `data_collection` keys: `user_info: bool`, `cookies`, `url_query_params` (each `{"mode": "off"|"denylist"|"allowlist", "terms": [...]}`), `http_headers: {"request": {mode, terms}}`, `http_bodies: list[str]`, `graphql: {document, variables}`, `gen_ai: {inputs, outputs}`, `mcp: {inputs, outputs}`, `database_query_data: bool`, `queues: bool`, `stack_frame_variables: bool | {mode, terms}`, `frame_context_lines: int` (default 5 — source lines of our code, as today; leave it).
- Header `allowlist` mode **matches by substring and replaces non-matching values with `"[Filtered]"` instead of dropping the key** — `"host"` also keeps `x-forwarded-host`. `_scrub_event`'s exact-match drop is what gives today's behaviour; it must stay.
- `max_request_body_size` still exists (default `"medium"`); keep `"never"`.
- `LoggingIntegration(level=..., event_level=None, breadcrumb_level=INFO)`: `level` is the Sentry Logs threshold (default INFO) — must be `None`.
- `before_send_log` runs synchronously when a log is captured (`client._capture_telemetry`), so a test can record logs offline the way `sentry_events` records events.
- `sentry_sdk.get_client()`, `get_global_scope().set_client(None)` still exist.

## Review Focus

1. A session cookie whose value names a nurse → must not appear on the event (3.0 collects cookies by default).
2. The client IP from the connection itself (`REMOTE_ADDR`), not only from an edge header → no `user.ip_address` on the event (`user_info` default is now on).
3. A header that substring-matches an allow-listed name (`X-Forwarded-Host`) → dropped, not kept.
4. An INFO or ERROR log line with no crash → never sent as a Sentry Log (new 3.0 stream).
5. Booting with `SENTRY_DSN` set on 3.0.2 → `init_sentry()` returns `True`, no `TypeError` (the failure that made decision 037 necessary).

Items 1–3 → Task 1, Step 1. Item 4 → Task 2. Item 5 → every Sentry test calls the real `init_sentry()`.

---

### Task 0: Install sentry-sdk 3.0.2 into the project venv — **ask Primus first**

Project rule: ask before installing dependencies. The same venv serves `feat/last-off-own-page`, which still pins 2.77.0; with 3.0.2 installed, `mypy` on that branch fails until it is rebased onto `main` after this ships.

- [ ] **Step 1:** Get Primus's yes in chat.
- [ ] **Step 2:** In the worktree, set `requirements.txt` line `sentry-sdk[flask]==2.77.0` → `sentry-sdk[flask]==3.0.2`.
- [ ] **Step 3:** Run `$PY -m pip install 'sentry-sdk[flask]==3.0.2'`. Expected: `Successfully installed sentry-sdk-3.0.2`.
- [ ] **Step 4:** Run `$PY -m pytest tests/test_observability.py -q`. Expected: Sentry tests FAIL with `TypeError: Unknown option 'send_default_pii'` — the baseline.

### Task 1: Event privacy on 3.0 (`data_collection`)

**Files:**
- Modify: `web/observability.py` (`init_sentry`, the `sentry_sdk.init` call)
- Modify: `tests/test_observability.py`
- Modify: `requirements.txt` (from Task 0)

**Interfaces:**
- Produces: `init_sentry(production: bool = False) -> bool` — signature unchanged.

- [ ] **Step 1: Write the failing tests**

In `test_sentry_event_carries_no_query_body_referer_or_locals`, extend the request: set a cookie `session=Maria Nangolo` on the test client, pass `environ_base={"REMOTE_ADDR": "198.51.100.7"}`, add header `X-Forwarded-Host: maria-nangolo.example`. Add assertions on the JSON-dumped event:

```python
assert "198.51.100.7" not in sent
assert "maria-nangolo" not in sent.lower()
assert not event.get("user", {}).get("ip_address")
assert {k.lower() for k in event["request"].get("headers", {})} <= {"user-agent", "content-type", "content-length", "host"}
assert not event["request"].get("cookies")
```

Update the docstring's "`send_default_pii=False` stops none of these" to name `data_collection`.

Rewrite `test_sentry_records_the_release_and_keeps_pii_off` assertions against the resolved options (3.0 stores the resolved dict back on `options["data_collection"]`):

```python
dc = options["data_collection"]
assert dc["user_info"] is False
assert dc["cookies"]["mode"] == "off"
assert dc["url_query_params"]["mode"] == "off"
assert dc["http_bodies"] == []
assert dc["stack_frame_variables"] is False
assert dc["http_headers"]["request"]["mode"] == "allowlist"
assert sorted(dc["http_headers"]["request"]["terms"]) == ["content-length", "content-type", "host", "user-agent"]
for flag in ("database_query_data", "queues"):
    assert dc[flag] is False
assert dc["graphql"] == {"document": False, "variables": False}
assert dc["gen_ai"] == {"inputs": False, "outputs": False}
assert dc["mcp"] == {"inputs": False, "outputs": False}
assert options["max_request_body_size"] == "never"
```

- [ ] **Step 2: Run to verify they fail**

Run: `$PY -m pytest tests/test_observability.py -q -k sentry`
Expected: FAIL (still `TypeError: Unknown option 'send_default_pii'`).

- [ ] **Step 3: Implement in `init_sentry`**

Remove `send_default_pii` and `include_local_variables`; add `data_collection=` with exactly the values Step 1 asserts. Header terms come from `_SENTRY_HEADERS_KEPT` (sorted list) so the allow-list has one source. Keep `max_request_body_size="never"`, `before_send=_scrub_event`, `release`, `environment` unchanged. Replace the two removed options' comments with one line + `# see docs/decisions/038-*.md`.

- [ ] **Step 4: Run to verify they pass**

Run: `$PY -m pytest tests/test_observability.py -q`
Expected: all PASS.

- [ ] **Step 5: Lint and types**

Run: `$PY -m black --check . && $PY -m ruff check . && $PY -m mypy engine/ app/ web/`
Expected: no errors. (A TypedDict complaint on the `data_collection` literal means a key or value shape is wrong — fix the value, don't cast.)

- [ ] **Step 6: Commit**

```bash
git add requirements.txt web/observability.py tests/test_observability.py
git commit -m "feat(observability): move Sentry to 3.0.2 with explicit data_collection"
```

### Task 2: No Sentry Logs stream

**Files:**
- Modify: `web/observability.py` (`LoggingIntegration(...)` arguments)
- Modify: `tests/test_observability.py` (`sentry_events` fixture + one new test)

**Interfaces:**
- Consumes: `sentry_events` fixture from the existing tests.
- Produces: fixture `sentry_logs: list[object]`, recording what `before_send_log` sees and returning `None`.

- [ ] **Step 1: Write the failing test**

Add fixture `sentry_logs(sentry_events)` that sets `sentry_sdk.get_client().options["before_send_log"]` to a recorder returning `None`. Then:

```python
def test_log_lines_are_never_sent_as_sentry_logs(sentry_logs: list[object]) -> None:
    logging_config.logger.info("solve finished")
    logging_config.logger.error("something failed")
    assert sentry_logs == []
```

Keep `test_error_log_alone_raises_no_sentry_event` as is (events-from-logs still off).

- [ ] **Step 2: Run to verify it fails**

Run: `$PY -m pytest tests/test_observability.py::test_log_lines_are_never_sent_as_sentry_logs -q`
Expected: FAIL — two logs recorded (3.0's default `level=INFO`).

- [ ] **Step 3: Implement**

`LoggingIntegration(event_level=None, level=None)`; `breadcrumb_level` stays at its INFO default. Update the comment above it to say Sentry Logs are off too.

- [ ] **Step 4: Run to verify it passes**

Run: `$PY -m pytest tests/test_observability.py -q`
Expected: all PASS, including `test_error_log_alone_raises_no_sentry_event` and `test_unhandled_exception_reaches_sentry_tagged_with_request_id` (still exactly one event).

- [ ] **Step 5: Lint, types, commit**

Run Task 1 Step 5's command; expected clean.

```bash
git add web/observability.py tests/test_observability.py
git commit -m "feat(observability): keep log lines out of Sentry Logs"
```

### Task 3: Lift the hold and record the decision

**Files:**
- Modify: `.github/dependabot.yml` (remove the `ignore:` block and its comment line)
- Create: `docs/decisions/038-sentry-3-with-explicit-data-collection.md`
- Modify: `docs/decisions/037-sentry-stays-on-2x-until-its-own-migration.md` (one line under the title: `**Superseded by 038** (2026-12-04).`)

- [ ] **Step 1:** Remove the ignore rule; validate: `ruby -ryaml -e 'p YAML.load_file(".github/dependabot.yml")["updates"][0].key?("ignore")'` → `false`.
- [ ] **Step 2:** Write decision 038 in the house format (Date · Owner: Primus, design approved 2026-12-04 with the condition "no money involved" · Context · Decision · Why · Rejected alternatives = the spec's approaches 2 and 3). Name the two 3.0 surprises it guards: `data_collection` defaults collect more, and the logging integration's new Sentry Logs stream.
- [ ] **Step 3:** Commit: `git commit -m "docs: decision 038 — Sentry 3 with explicit data_collection; lift the 2.x hold"`.

### Task 4: Ship

- [ ] **Step 1:** Push `feat/sentry-3`, open a PR (body: what changed, the two 3.0 surprises, link spec + decision 038). Full suite runs in CI (~30 min; it is too slow to run locally).
- [ ] **Step 2:** All four checks green (pip-audit is advisory) → merge with a merge commit; Render auto-deploys. Confirm on Render Events and `curl https://off-on-duty.com/healthz` → 200.
- [ ] **Step 3:** Tell Primus: `feat/last-off-own-page` needs a rebase onto `main` (its mypy fails on the 3.0.2 venv until then). `SENTRY_DSN` stays unset — turning tracking on is a separate step after checking the Sentry plan is free.
