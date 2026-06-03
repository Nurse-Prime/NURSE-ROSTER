"""Application layer for the nurse-roster tool.

Sits above the engine: it persists facilities and rosters, wires each week to
the previous one, and exposes plain commands. It imports from ``engine`` but the
engine never imports from here — the rules stay independent of storage and UI.
"""

from app.store import (
    StoredFacility,
    StoredRoster,
    add_nurse,
    connect,
    list_facilities,
    load_facility,
    load_facility_by_name,
    load_latest_roster_before,
    load_roster,
    save_facility,
    save_roster,
)

__all__ = [
    "StoredFacility",
    "StoredRoster",
    "add_nurse",
    "connect",
    "list_facilities",
    "load_facility",
    "load_facility_by_name",
    "load_latest_roster_before",
    "load_roster",
    "save_facility",
    "save_roster",
]
