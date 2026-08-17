"""Build the bundled facility directory from Namibia's Master Facility List.

Provenance: ``web/data/facilities_directory.json`` is Namibia's public Master
Facility List (https://mfl.mhss.gov.na), pulled from its JSON API. The list is
national reference data — identical for every user — so it is committed as a
static file rather than stored per-owner in the database. To refresh it, re-run
this script and commit the regenerated JSON in the same change.

    python scripts/build_facility_directory.py
"""

from __future__ import annotations

import json
import ssl
import urllib.request
from pathlib import Path
from typing import Any

Record = dict[str, Any]

API = "https://mfl.mhss.gov.na/api/facilities"
PER_PAGE = 200
OUT = (
    Path(__file__).resolve().parent.parent
    / "web"
    / "data"
    / "facilities_directory.json"
)


def _fetch_page(page: int) -> list[Record]:
    """Fetch one page of facilities from the MFL API, or an empty list at the end."""
    url = f"{API}?page={page}&per_page={PER_PAGE}"
    req = urllib.request.Request(url, headers={"User-Agent": "nurse-roster/1.0"})
    # The MFL host serves an incomplete certificate chain. This is a public
    # national registry — no secrets, read-only — so an unverified fetch of it
    # in this one-off build script is acceptable.
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with urllib.request.urlopen(req, context=ctx, timeout=60) as resp:
        payload: Record = json.load(resp)
    results: list[Record] = payload.get("results", [])
    return results


def fetch_all() -> list[Record]:
    """Page through the API, de-duplicating on the facility id."""
    rows: dict[str, Record] = {}
    page = 1
    while True:
        results = _fetch_page(page)
        if not results:
            break
        for r in results:
            rows[r["id"]] = r
        if len(results) < PER_PAGE:
            break
        page += 1
    return list(rows.values())


def _trim(value: str | None, suffix: str) -> str | None:
    """Drop a redundant suffix from a place name ("Khomas Region" → "Khomas").

    The API repeats the word in every row; the typeahead shows region and
    district beside a label that already says what they are, so the suffix is
    noise on a phone-width line. Returns ``None`` for anything that trims to
    empty, keeping "missing" a single representation.
    """
    if not value:
        return None
    return value.removesuffix(suffix).strip() or None


def to_entry(r: Record) -> Record:
    """Keep only the fields the typeahead needs; drop coordinates and ids."""
    return {
        "name": r["name"].strip(),
        "type": r.get("facility_type"),
        "region": _trim(r.get("region"), " Region"),
        "district": _trim(r.get("district"), " District"),
        "ownership": r.get("ownership"),
        "code": r.get("facility_code"),
    }


def main() -> None:
    """Rebuild ``web/data/facilities_directory.json`` from the live MFL API.

    Run by hand and committed with its output — this is a build step, not
    something the app ever executes. Entries are sorted case-insensitively by
    name so the committed file has a stable order and a refresh produces a
    readable diff rather than a reshuffle.
    """
    entries = sorted(
        (to_entry(r) for r in fetch_all()), key=lambda e: e["name"].lower()
    )
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(
        json.dumps(entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Wrote {len(entries)} facilities to {OUT}")


if __name__ == "__main__":
    main()
