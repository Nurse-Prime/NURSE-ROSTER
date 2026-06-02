"""Solve the sample Aranos week and print the roster.

Run from the repo root:

    python -m examples.run_aranos
"""

from engine import render_roster, solve_week
from samples.aranos import aranos_input


def main() -> None:
    result = solve_week(aranos_input())
    print(render_roster(result))


if __name__ == "__main__":
    main()
