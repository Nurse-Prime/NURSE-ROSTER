"""The nurse-roster test suite.

Organised by what each file protects, not by source file:

- **Hard rules** — ``test_hard_constraints`` (H1–H7), ``test_h8_h9``,
  ``test_h10``, ``test_forced_pairs`` and ``test_short_staffed`` (the H9/H3/H4
  exemptions). Each proves a violating roster is rejected and a valid one
  accepted, the checklist's §3 T0 gate.
- **The trust guarantee** — ``test_infeasibility``: an impossible week returns
  an explicit reason, never a broken roster.
- **The golden week** — ``test_golden_aranos``: the real Aranos input must stay
  legal, so a future change that breaks it is caught immediately.
- **Soft quality** — ``test_spread``, ``test_balance``, ``test_sunday_rotation``,
  ``test_weekend_off``, ``test_two_phase``: the rules that make a roster one a
  nurse-in-charge would actually approve, plus proof that starving the solver
  cannot decay the counts.
- **Layers above the engine** — ``test_store``, ``test_service``, ``test_cli``,
  ``test_web``, ``test_auth``, ``test_observability`` and friends.

Most tests run real CP-SAT solves, so the full suite takes minutes rather than
seconds — that is the cost of testing the actual solver instead of a mock.

Files whose names start with ``test_store``/``test_service``/``test_web``/
``test_auth`` need the local Supabase stack running (``supabase start``);
everything under ``engine/`` needs nothing but the venv. Shared fixtures live
in ``conftest.py``.
"""
