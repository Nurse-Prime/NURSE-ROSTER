"""Comments state invariants, never dates (decision 025).

A date in source is a pointer to history the reader must go and find; the
history belongs in docs/decisions, cited by number. Every source root is scanned.
"""

import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SCANNED_ROOTS = ("engine", "app", "web")

# Real calendar dates only: a deliberately invalid example date in a docstring
# (a thirteenth month, say) is an illustration, not a citation.
_DATE = re.compile(r"\b20\d\d-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b")


def _source_files() -> list[Path]:
    return sorted(
        path for root in _SCANNED_ROOTS for path in (_ROOT / root).rglob("*.py")
    )


def test_scanned_roots_exist() -> None:
    for root in _SCANNED_ROOTS:
        assert (_ROOT / root).is_dir(), root


def test_no_dated_citations_in_source() -> None:
    hits = [
        f"{path.relative_to(_ROOT)}:{number}: {line.strip()}"
        for path in _source_files()
        for number, line in enumerate(path.read_text().splitlines(), start=1)
        if _DATE.search(line)
    ]
    message = "dated citations (cite a decision number instead):\n" + "\n".join(hits)
    assert not hits, message
