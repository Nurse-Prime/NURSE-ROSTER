# Nurse Roster Generator

An engine that automatically generates a fair, legally-compliant weekly day-shift roster for a nurse-in-charge at a Namibian MoHSS health facility. It takes a nurse pool, requested days off, and approved leave as inputs, and returns either a complete 7-day roster that provably satisfies every hard rule, or a clear statement of which day is impossible and why.

**Status:** engine functional (M1–M7) — it solves, renders a readable roster, and carries the week seam forward. The golden Aranos regression test (M8) is the remaining T0 gate. See [docs/build-plan.md](docs/build-plan.md).

---

## Source-of-truth documents

| Document | What it covers |
|---|---|
| [docs/nurse-roster-project-brief.md](docs/nurse-roster-project-brief.md) | What the product is, who it's for, why |
| [docs/nurse-roster-engine-v1-spec_2.md](docs/nurse-roster-engine-v1-spec_2.md) | The exact scheduling rules the engine must enforce |
| [docs/production-quality-checklist.md](docs/production-quality-checklist.md) | The tiered quality bar (T0–T3) |

---

## Prerequisites

- Python 3.14 (comes with the repo's `./venv`)
- Google OR-Tools 9.15 — already installed in `./venv`
- No other runtime dependencies

You do **not** need to create a new environment or install anything globally.

---

## Setup

```bash
# 1. Activate the virtual environment
source venv/bin/activate

# 2. (First time, or after pulling new changes) install / sync dev dependencies
pip install -r requirements-dev.txt
```

---

## Daily commands

All commands assume the venv is active (`source venv/bin/activate`) **or** you prefix them with `./venv/bin/`.

```bash
# Format code (black rewrites files in place)
black .

# Lint (ruff checks style + import order; --fix applies safe auto-fixes)
ruff check .
ruff check . --fix

# Type-check the engine
mypy engine/

# Run all tests
pytest

# Run tests with a coverage report
pytest --cov=engine --cov-report=term-missing
```

All four must pass clean before every commit.

---

## Project structure

```
nurse-roster/
├── engine/          # Standalone scheduling module — no UI, no DB, no payments
│   ├── __init__.py  # Public API: solve_week, render_roster, data types
│   ├── config.py    # FacilityConfig dataclass (coverage targets, hour caps)
│   ├── model.py     # Data types + NUM_DAYS: Nurse, ShiftState, RosterInput/Output
│   ├── pins.py      # One source of truth: requests + leave → pinned cells (H2)
│   ├── constraints.py  # Hard constraints H1–H7 (one function each)
│   ├── objective.py    # Soft constraints S1–S4 + penalty weights
│   ├── solver.py       # Orchestrator: builds the CP-SAT model and runs it
│   └── render.py       # Plain-text roster renderer (presentation only)
├── samples/         # Real-facility input transcriptions
│   └── aranos.py    # aranos_input() — DRAFT, pending verification (build-plan M8)
├── examples/
│   └── run_aranos.py  # `python -m examples.run_aranos` → solve + print a roster
├── tests/
│   ├── conftest.py               # Shared fixtures
│   ├── test_hard_constraints.py  # One test per H1–H7
│   ├── test_infeasibility.py     # Impossible week → InfeasibleResult
│   ├── test_output.py            # Warnings + ending carry-over
│   └── test_render.py            # Renderer smoke tests
├── docs/            # Source-of-truth documents + build-plan.md
├── pyproject.toml   # Tool config (black, ruff, mypy)
├── requirements.txt         # Runtime: ortools
└── requirements-dev.txt     # Dev: black, ruff, mypy, pytest, pytest-cov
```

---

## Running on a specific week

Run the bundled sample (a **draft** transcription of a real Aranos week) and print the roster:

```bash
python -m examples.run_aranos
```

Or call the engine directly:

```python
from engine import render_roster, solve_week
from samples.aranos import aranos_input

result = solve_week(aranos_input())   # RosterOutput or InfeasibleResult
print(render_roster(result))
```

See `docs/nurse-roster-engine-v1-spec_2.md` for the full input/output specification.
