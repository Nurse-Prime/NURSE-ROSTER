"""Public API for the nurse-roster engine.

Callers import from `engine`, not from internal sub-modules directly.
The internal layout is an implementation detail that can change without
breaking anything outside this package.
"""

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
    "coverage_summary",
    "generate_warnings",
    "render_roster",
    "solve_week",
    "validate_input",
]
