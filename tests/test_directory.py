"""Tests for the bundled national facility directory (Batch D).

The directory is static reference data shipped in the repo, so these run with no
database — they prove the file loads, is non-trivial, and contains the reference
facility the whole project is built around.
"""

from web import directory


def test_directory_loads_and_is_substantial() -> None:
    facilities = directory.all_facilities()
    # Namibia's Master Facility List has hundreds of entries across 14 regions;
    # a tiny count would mean the bundled file is truncated or wrong.
    assert len(facilities) > 400


def test_directory_contains_the_reference_facility() -> None:
    names = {f.name for f in directory.all_facilities()}
    assert "Aranos Health Centre" in names


def test_every_entry_has_a_name() -> None:
    assert all(f.name.strip() for f in directory.all_facilities())


def test_aranos_health_centre_is_well_formed() -> None:
    aranos = next(
        f for f in directory.all_facilities() if f.name == "Aranos Health Centre"
    )
    assert aranos.type == "Health Centre"
    assert aranos.region == "Hardap"
    assert aranos.ownership == "Public"
