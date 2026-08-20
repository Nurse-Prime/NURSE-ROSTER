"""The national facility directory — read-only reference data.

Namibia's Master Facility List (every public, private, NGO and FBO health
facility) is bundled as a static JSON file and loaded once here. It is the same
for every user, so it is *not* stored per-owner in the database; it only powers
the typeahead when a nurse-in-charge names her facility. She may still enter a
facility that is not on the list — the suggestions never restrict her input.

Regenerate the data with ``scripts/build_facility_directory.py``.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

_DATA = Path(__file__).resolve().parent / "data" / "facilities_directory.json"


class Facility(NamedTuple):
    """One facility from the national Master Facility List.

    Reference data about a *building*, not about this app's users — it has no
    owner, no team, and no rosters, and is never written to. Do not confuse it
    with :class:`app.store.StoredFacility`, which is a facility a nurse-in-charge
    actually created and owns. Every field but ``name`` is optional because the
    national list itself has gaps.
    """

    name: str
    type: str | None
    region: str | None
    district: str | None
    ownership: str | None
    code: str | None


@lru_cache(maxsize=1)
def all_facilities() -> tuple[Facility, ...]:
    """The full directory, sorted by name, loaded once and cached."""
    rows = json.loads(_DATA.read_text(encoding="utf-8"))
    return tuple(
        Facility(
            name=r["name"],
            type=r.get("type"),
            region=r.get("region"),
            district=r.get("district"),
            ownership=r.get("ownership"),
            code=r.get("code"),
        )
        for r in rows
    )
