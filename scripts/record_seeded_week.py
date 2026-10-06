"""Record the real engine's answer for the test suite's seeded fixture week.

The web and service tests replay this recording instead of solving
(tests/fakes.py, decision 016). Re-run it only when the engine's answer for
that input is meant to change; the resulting diff in
``tests/fixtures/seeded_week.json`` is then reviewed like any other change.

Run from the repository root::

    python scripts/record_seeded_week.py

The solve runs on deterministic time, so the recording is the same on any
machine with the same OR-Tools version.
"""

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

os.environ["ROSTER_SOLVER_DETERMINISTIC"] = "1"

from engine import Nurse, Rank, RosterInput, RosterOutput, solve_week  # noqa: E402
from tests.fakes import FIXTURE, team_key  # noqa: E402
from tests.seed import SEED_TEAM, SEED_WEEK  # noqa: E402


def main() -> int:
    # Ordered by name, exactly as the store hands a department's team to the
    # service, so the recording is the answer the database path would get.
    nurses = sorted(
        (Nurse(name=name, rank=Rank(rank)) for name, rank in SEED_TEAM),
        key=lambda n: n.name,
    )
    result = solve_week(
        RosterInput(
            week_start=SEED_WEEK, nurses=nurses, carry_over={}, requests=[], leave=[]
        )
    )
    if not isinstance(result, RosterOutput):
        print(f"the seeded week was refused: {result.reason}", file=sys.stderr)
        return 1
    recording = {
        "team": team_key(nurses),
        "week_start": SEED_WEEK.isoformat(),
        "grid": {
            name: [s.value for s in states] for name, states in result.grid.items()
        },
    }
    FIXTURE.write_text(json.dumps(recording, indent=2) + "\n")
    stats = result.solve_stats
    print(
        f"recorded {FIXTURE.relative_to(ROOT)}: "
        f"A={stats.phase_a_status if stats else '?'} "
        f"B={stats.phase_b_status if stats else '?'} "
        f"warnings={len(result.warnings)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
