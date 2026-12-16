"""Public API for the nurse-roster engine.

Callers import from `engine`, not from internal sub-modules directly.
The internal layout is an implementation detail that can change without
breaking anything outside this package.
"""

from engine.capacity import TeamSummary, team_summary
from engine.config import STATUTORY_LIMITS, LegalLimits
from engine.model import (
    REASON_KEYS,
    BlockCoverage,
    DayOffRequest,
    DoublePayHistory,
    InfeasibleResult,
    LeaveEntry,
    LeaveType,
    Nurse,
    Rank,
    RosterInput,
    RosterOutput,
    ShiftState,
    SolveStats,
    WeekHistory,
)
from engine.render import render_roster
from engine.solver import SolverTimedOut, solve_week
from engine.validation import InvalidRosterInput, validate_input
from engine.warnings import OVERDUE_MARGIN, coverage_summary, generate_warnings

__all__ = [
    "OVERDUE_MARGIN",
    "REASON_KEYS",
    "STATUTORY_LIMITS",
    "BlockCoverage",
    "DayOffRequest",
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
    "SolveStats",
    "SolverTimedOut",
    "DoublePayHistory",
    "TeamSummary",
    "WeekHistory",
    "coverage_summary",
    "generate_warnings",
    "render_roster",
    "solve_week",
    "team_summary",
    "validate_input",
]
