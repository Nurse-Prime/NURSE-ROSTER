"""Public API for the nurse-roster engine.

Callers import from `engine`, not from internal sub-modules directly.
The internal layout is an implementation detail that can change without
breaking anything outside this package.
"""

from engine.capacity import CapacityAdvice, CapacityState, advise_capacity
from engine.config import STATUTORY_LIMITS, FacilityConfig, LegalLimits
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
    SundayHistory,
)
from engine.render import render_roster
from engine.solver import SolverTimedOut, solve_week
from engine.validation import InvalidRosterInput, validate_input
from engine.warnings import coverage_summary, generate_warnings

__all__ = [
    "STATUTORY_LIMITS",
    "BlockCoverage",
    "CapacityAdvice",
    "CapacityState",
    "DayOffRequest",
    "FacilityConfig",
    "InfeasibleResult",
    "InvalidRosterInput",
    "LeaveEntry",
    "LeaveType",
    "LegalLimits",
    "Nurse",
    "Rank",
    "RosterInput",
    "RosterOutput",
    "ShiftState",
    "SolverTimedOut",
    "SundayHistory",
    "advise_capacity",
    "coverage_summary",
    "generate_warnings",
    "render_roster",
    "solve_week",
    "validate_input",
]
