from dataclasses import dataclass


@dataclass(frozen=True)
class FacilityConfig:
    """Editable facility settings the nurse-in-charge controls — data, not logic.

    These describe *ward demand* and are meant to be configured per facility. The
    non-negotiable statutory limits live separately in :class:`LegalLimits`, which
    no settings path (CLI, database, future UI) can weaken — that "a user cannot
    relax the law" is the core trust property (brief §5).
    """

    # Coverage numbers referenced by H3, H4, and S1
    coverage_target: int = 4  # ideal staff per block; penalised when below (S1)
    coverage_floor: int = 3  # hard minimum per block — never crossed (H4)


@dataclass(frozen=True)
class LegalLimits:
    """The statutory envelope — fixed law, identical for every facility.

    Deliberately separate from :class:`FacilityConfig` so that no editing path can
    ever store a value that weakens it: the law is version-controlled code, not a
    per-facility setting. The defaults *are* the law; real callers never set these
    (the engine fills :data:`STATUTORY_LIMITS` by default). Tests may construct
    tighter limits to exercise H5/H7.
    """

    # Labour Act 11 of 2007, emergency-healthcare provisions
    weekly_hours_cap: int = 60  # max paid hours per nurse per week (H5)
    max_consecutive_days: int = 6  # 36h rest rule reduces to this in day-shift (H7)


# The single source of truth for the legal envelope. Every real roster uses this;
# it lives in code, with no input, column, or flag that can relax it.
STATUTORY_LIMITS = LegalLimits()
