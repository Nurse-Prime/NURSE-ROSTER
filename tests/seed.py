"""The seeded fixture: one team and one week, shared by the test fixtures and
by the script that records the real engine's answer for it.

One definition, so the recording in ``tests/fixtures/seeded_week.json`` can
never drift from the team ``conftest.db`` actually seeds.
"""

import datetime

# Six floor nurses behind one SRN. Two RNs and four ENs supply exactly the
# 42 block-presences a floor-3 ward needs, which is the shape the suite's web
# and service tests were written against.
SEED_TEAM: tuple[tuple[str, str], ...] = (
    ("SRN1", "SRN"),
    ("RN1", "RN"),
    ("RN2", "RN"),
    ("EN1", "EN"),
    ("EN2", "EN"),
    ("EN3", "EN"),
    ("EN4", "EN"),
)

# The suite's fixed Sunday (== conftest.TEST_WEEK_START).
SEED_WEEK = datetime.date(2026, 5, 31)
