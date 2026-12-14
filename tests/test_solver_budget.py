"""The solve-time ledger and the tier table (decision 021).

Pure tests: no CP-SAT solve. They pin the arithmetic that keeps one generate
inside its time contract — the hand-written sequence let a declared facility's
tier budgets sum to 1.25 of the limit before phase B's floor, so a 30-second
contract could run to ~38 — and the order of the tiers themselves (spec §5).
"""

import pytest
from ortools.sat.python import cp_model

from engine import solver
from engine.solver import _Budget, _LockedTiers, _Tier, _tiers_for

Tier = _Tier


def _tiers(declared: bool, misses: list[cp_model.IntVar] | None = None) -> list[Tier]:
    """The tier table for a facility, over throwaway count expressions."""
    model = cp_model.CpModel()
    rn_less, shortfall, splits, pairs = (
        cp_model.LinearExpr.sum([model.new_bool_var(f"v{i}")]) for i in range(4)
    )
    return _tiers_for(declared, rn_less, shortfall, None, splits, pairs, misses or [])


def _run(declared: bool, total: float, used: list[float]) -> list[float]:
    """Walk a solve's tiers through a fresh ledger, charging ``used`` per tier
    (as much as each tier actually spent), and return every slice granted —
    the tiers' first, phase B's last."""
    tiers = _tiers(declared)
    assert len(used) == len(tiers)
    budget = _Budget(total)
    slices: list[float] = []
    for tier, spent in zip(tiers, used, strict=True):
        slices.append(budget.slice_for(tier.fraction))
        budget.spent += spent
    slices.append(budget.final_slice())
    return slices


# --- the tier table ----------------------------------------------------------


def test_undeclared_tiers_are_splits_then_pairs() -> None:
    names = [t.name for t in _tiers(False)]
    assert names == ["splits", "pairs"]


def test_declared_tiers_put_safety_before_comfort() -> None:
    """RN-less blocks ≫ staff shortfall ≫ rest splits ≫ RN pairs (spec §5)."""
    names = [t.name for t in _tiers(True)]
    assert names == ["rn_less", "shortfall", "splits", "pairs"]


def test_only_the_pairs_tier_carries_the_completion_tie_break() -> None:
    tiers = _tiers(True, misses=[cp_model.CpModel().new_bool_var("m")])
    assert [bool(t.tie_break) for t in tiers] == [False, False, False, True]


# --- the ledger --------------------------------------------------------------


def test_undeclared_slices_are_the_fixed_fractions() -> None:
    """The two comfort tiers keep exactly the slices they always had (0.25 and
    0.5 of the limit), so an undeclared facility's search trajectory is
    unchanged by the ledger; phase B gets what is left."""
    assert _run(False, 30.0, used=[0.1, 0.2]) == [7.5, 15.0, pytest.approx(29.7)]


def test_undeclared_slices_hold_even_when_a_tier_uses_its_whole_share() -> None:
    """0.25 + 0.5 never reaches the cap: the pairs tier still gets its half."""
    assert _run(False, 30.0, used=[7.5, 15.0]) == [7.5, 15.0, 7.5]


def test_declared_tiers_can_no_longer_overrun_the_limit() -> None:
    """Four tiers whose shares sum to 1.25 of the limit: the hand-written
    sequence granted 7.5 + 7.5 + 7.5 + 15 = 37.5s before phase B's floor. The
    ledger caps each slice by what is left after the reserve, so the tiers
    together never exceed the limit and phase B still gets its floor."""
    slices = _run(True, 30.0, used=[7.5, 7.5, 7.5, 6.5])
    assert slices == [7.5, 7.5, 7.5, 6.5, 1.0]
    assert sum(slices) == pytest.approx(30.0)  # exactly the limit, even at worst


def test_declared_fast_tiers_leave_phase_b_the_rest() -> None:
    """The ordinary case: every tier proves its count in a fraction of a
    second and phase B inherits almost the whole budget."""
    slices = _run(True, 30.0, used=[0.1, 0.1, 0.1, 0.2])
    assert slices[:4] == [7.5, 7.5, 7.5, 15.0]
    assert slices[4] == pytest.approx(29.5)


def test_a_spent_ledger_grants_nothing_but_the_reserve() -> None:
    budget = _Budget(3.0, reserve=1.0)
    budget.spent = 3.0
    assert budget.remaining == 0.0
    assert budget.slice_for(0.5) == 0.0
    assert budget.final_slice() == 1.0


def test_slices_are_never_negative_on_a_tiny_limit() -> None:
    """A limit below the reserve (a starved test) still yields usable slices."""
    budget = _Budget(0.5, reserve=1.0)
    assert budget.slice_for(0.25) == 0.0
    assert budget.final_slice() == 1.0


# --- the folded status the quality note reads --------------------------------


def test_folded_status_is_optimal_only_when_every_tier_proved_its_minimum() -> None:
    solver_ = cp_model.CpSolver()
    proven = _LockedTiers(solver_, (cp_model.OPTIMAL, cp_model.OPTIMAL), 0.0)
    assert proven.folded_status == cp_model.OPTIMAL
    cut_short = _LockedTiers(solver_, (cp_model.FEASIBLE, cp_model.OPTIMAL), 0.0)
    assert cut_short.folded_status == cp_model.FEASIBLE


# --- the diagnosis probes are bounded as a whole -----------------------------


def test_diagnosis_probes_share_one_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    """With no diagnosis budget at all, no probe can run, and the refusal
    stays honest (no nurse named) rather than hanging or guessing: the probes
    only ever sharpen a reason, never create one."""
    import datetime

    from engine.config import STATUTORY_LIMITS
    from engine.model import DayOffRequest, Nurse, Rank

    monkeypatch.setattr(solver, "_SOLO_DIAGNOSIS_SECONDS", 0.0)
    week = datetime.date(2026, 5, 31)
    nurse = Nurse("A", Rank.RN)
    # A week she cannot work: 6 days carried in and every day pinned but one,
    # which H7/H10 cannot arrange — the sharpest solo collision there is.
    requests = [
        DayOffRequest(nurse_name="A", date=week + datetime.timedelta(days=d))
        for d in range(1, 7)
    ]
    assert (
        solver._solo_collision_refusal(
            [nurse], requests, [], {"A": 6}, {}, STATUTORY_LIMITS, week
        )
        is None
    )
