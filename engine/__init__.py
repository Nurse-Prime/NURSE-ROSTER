"""Public API for the nurse-roster engine.

Callers import from `engine`, not from internal sub-modules directly.
The internal layout is an implementation detail that can change without
breaking anything outside this package.
"""

from engine.config import FacilityConfig
from engine.model import (
    BlockCoverage,
    DayOffRequest,
    InfeasibleResult,
    LeaveEntry,
    LeaveType,
    Nurse,
    Rank,
    RosterInput,
    RosterOutput,
    ShiftState,
)
from engine.solver import solve_week

__all__ = [
    "BlockCoverage",
    "DayOffRequest",
    "FacilityConfig",
    "InfeasibleResult",
    "LeaveEntry",
    "LeaveType",
    "Nurse",
    "Rank",
    "RosterInput",
    "RosterOutput",
    "ShiftState",
    "solve_week",
]
