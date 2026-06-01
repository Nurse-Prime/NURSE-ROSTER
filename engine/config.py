from dataclasses import dataclass


@dataclass(frozen=True)
class FacilityConfig:
    """Facility-level scheduling parameters — data, not logic."""

    # Coverage numbers referenced by H3, H4, and S1
    coverage_target: int = 4  # ideal staff per block; penalised when below (S1)
    coverage_floor: int = 3  # hard minimum per block — never crossed (H4)

    # Labour Act 11 of 2007, emergency-healthcare provisions
    weekly_hours_cap: int = 60  # max paid hours per nurse per week (H5)
    max_consecutive_days: int = 6  # 36h rest rule reduces to this in day-shift (H7)
