"""Solve the sample Aranos week and print the roster.

Run from the repo root:

    python -m examples.run_aranos
"""

from engine import render_roster, solve_week
from samples.aranos import aranos_input


def main() -> None:
    """Solve the bundled Aranos week and print it — the engine with no database.

    The shortest path to seeing the whole product work: no Postgres, no Flask,
    no login. ``render_roster`` handles both outcomes, so this prints either a
    legal roster or the plain-language reason the week cannot be staffed.
    """
    result = solve_week(aranos_input())
    print(render_roster(result))


if __name__ == "__main__":
    main()
