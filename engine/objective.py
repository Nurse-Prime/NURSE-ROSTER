"""Soft constraints as penalty terms in the CP-SAT objective (spec §4–§5).

S4 is a no-op in v1: every request is a hard D(r) pin (H2). S5/S6 are the
hard rules H8/H9, and S1/S2 are gone or hard H10 (decision 026), so none of
them appear here. Priority order (spec §5, strongest first):

    RN depth (S14) ≫ even daily presence (S13) ≫ AM/PM balance (S10 + S11)
    + kind week-ending (S12) > premium-day halves (S15) + double-pay rotation (S16)
    + weekend-off rotation (S17)
    ≫ Am-after-rest (S7) + Pm-before-rest (S8) + Am-separator (S9) > fairness (S3)

Weights preserve this ordering. H10 fixes every nurse's weekly counts, so no
term here can distort a total, only where the fixed total lands; AM/PM
balance outranks the other arrangement rules so it overrides the structural
morning-bias of S7/S9.
"""

from ortools.sat.python import cp_model

from engine.constraints import ShiftVars
from engine.double_pay import premium_days, surplus_hours
from engine.model import NUM_DAYS, DoublePayHistory, Nurse, Rank, ShiftState

# The structural tiers (the exemption counts) are solved exactly in phase A
# and locked as hard bounds before phase B minimises the weighted sum below
# (spec §5, engine/solver.py). Within phase B the tiers remain one weighted
# sum, calibrated for real ward size (~18 nurses); a much larger team could
# let many lower-tier penalties outweigh one higher-tier unit. Extending the
# hierarchy is deferred until a real facility shows the need.

# Phase B keeps each phase-A count in its objective so the solver may still
# reduce it below the locked bound while polishing; the weights dominate every
# arrangement tier so no cosmetic gain ever buys an exemption.
_W_FORCED_PAIR: int = 5000
FORCED_PAIR_WEIGHT = _W_FORCED_PAIR  # exported for engine/solver.py's phase B

# Splits sit above pairs (decision 027): rest is closer to the law's spirit.
_W_FORCED_SPLIT: int = 50_000
FORCED_SPLIT_WEIGHT = _W_FORCED_SPLIT  # exported for engine/solver.py's phase B

# Declared-mode shortfalls sit above the comfort exemptions: an RN-less or
# below-minimum block bends the safety tier H3/H4 (decision 027). RN-less
# outranks body-short: supervision is the sharper risk.
_W_FORCED_SHORT: int = 1_000_000
FORCED_SHORT_WEIGHT = _W_FORCED_SHORT
# Handover overrun days (decision 040) bend law, so they outrank the comfort
# exemptions; Primus ranks them below a short or RN-less block.
_W_FORCED_OVERRUN: int = 200_000
FORCED_OVERRUN_WEIGHT = _W_FORCED_OVERRUN
_W_FORCED_RN_LESS: int = 20_000_000
FORCED_RN_LESS_WEIGHT = _W_FORCED_RN_LESS

# Penalty weights — strongest first (see module docstring / spec §5).
_W_S14_BELOW2: int = 150  # per RN short of 2 in a block ("settle for 2" — heavy)
_W_S14_BELOW3: int = 25  # per RN short of 3 in a block ("aim for 3" — light)
_W_S13: int = 120  # per staff outside the weekly evenness band, per block/day
_W_S10_GAP: int = 100  # per unit of morning/afternoon staff gap, per day
_W_S10_DIR: int = 50  # extra per unit the afternoon exceeds the morning, per day
_W_S11: int = 100  # per unit of a nurse's Am/Pm half-day imbalance beyond one
_W_S12_STREAK5: int = 100  # per nurse whose in-week trailing work run reaches 5 days
_W_S12_STREAK6: int = 100  # again on top when it reaches 6 (cumulative 200)
_W_S12_SAT_FULL: int = 60  # per Saturday 7-7 (blocks next Sunday's 7-7 via H9)
_W_S15: int = 40  # per premium-day 7-7 — double pay is shared via halves
# S16: a nurse one full shift (11h) ahead pays this for a premium-day 7-7
# (16 for a half): weight = gap_hours × shift_hours × _W_S16 / 11².
_W_S16: int = 30
_S16_FULL_SHIFT_SQ: int = 121
# The gap counts up to two full shifts (22h): beyond that a far-behind nurse
# would price everyone else off the premium days, out-weighing S13 (spec §5).
_S16_MAX_GAP_HOURS: int = 2 * 11
_W_S17_COMPLETE: int = 60  # per teed-up due nurse whose Sun+Mon does NOT close a block
_W_S17_TEE: int = 25  # per due nurse who does NOT end the week resting Fri+Sat
_W_S7: int = 10  # per worked day after rest that is not Am
_W_S8: int = 10  # per worked day before rest that is not Pm
_W_S9: int = 10  # per half-shift between two fulls that is Pm rather than Am
_W_S3: int = 2  # per day spread between max and min working days across nurses


def arrangement_terms(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    nurses: list[Nurse],
    double_pay_history: dict[str, DoublePayHistory] | None = None,
    prev_weekend_rest: dict[str, bool] | None = None,
    weekend_off_history: dict[str, int] | None = None,
    completion_misses: list[cp_model.IntVar] | None = None,
    holidays: frozenset[int] = frozenset(),
) -> list[cp_model.LinearExprT]:
    """Every soft tier (spec §4–§5): placement, never totals.

    Needs the nurse list, not a count, because S14 reads ranks. The history
    maps feed S16/S17 (absent = cold start). ``completion_misses`` lets the
    solver hand in the S17(ii) indicators it built for phase A's tie-break,
    so the rule keeps one set of variables (see s17_completion_misses).
    """
    num_nurses = len(nurses)
    terms: list[cp_model.LinearExprT] = []

    terms += _s14_rn_depth(model, shift_vars, nurses)
    terms += _s13_even_presence(model, shift_vars, num_nurses)
    terms += _s10_block_balance(model, shift_vars, num_nurses)
    terms += _s11_nurse_am_pm_spread(model, shift_vars, num_nurses)
    terms += _s12_kind_week_ending(model, shift_vars, num_nurses)
    terms += _s15_premium_halves(shift_vars, num_nurses, holidays)
    terms += _s16_double_pay_rotation(
        shift_vars, nurses, double_pay_history or {}, holidays
    )
    terms += _s17_weekend_off(
        model,
        shift_vars,
        nurses,
        prev_weekend_rest or {},
        weekend_off_history or {},
        completion_misses,
    )
    terms += _s7_am_after_rest(model, shift_vars, num_nurses)
    terms += _s8_pm_before_rest(model, shift_vars, num_nurses)
    terms += _s9_separator_is_am(model, shift_vars, num_nurses)
    terms += _s3_fairness_spread(model, shift_vars, num_nurses)
    # S4: no-op in v1 — all requests are hard H2 pins; no soft preference list yet.

    return terms


def _s14_rn_depth(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    nurses: list[Nurse],
) -> list[cp_model.LinearExprT]:
    """S14: aim for 3 RNs per block, settle for 2 (spec S14).

    A block with a lone RN is one sick call from an illegal shift (H3), so a
    shortfall below 2 is penalised heavily and below 3 lightly. Targets are
    capped by supply, so a thin-RN ward spreads what it has and is never
    punished for the unreachable.
    """
    rn_indices = [i for i, n in enumerate(nurses) if n.rank == Rank.RN]
    if not rn_indices:
        return []  # no RNs to spread — H3 alone decides feasibility

    settle = min(2, len(rn_indices))
    aim = min(3, len(rn_indices))

    terms: list[cp_model.LinearExprT] = []
    block_states = [
        ("m", (ShiftState.AM, ShiftState.FULL)),
        ("a", (ShiftState.PM, ShiftState.FULL)),
    ]

    for d in range(NUM_DAYS):
        for label, states in block_states:
            rn_present = cp_model.LinearExpr.sum(
                [shift_vars[i][d][s] for i in rn_indices for s in states]
            )
            # Minimisation drives each shortfall to max(0, target - rn_present).
            below2 = model.new_int_var(0, settle, f"s14_below2_d{d}_{label}")
            model.add(below2 >= settle - rn_present)
            terms.append(_W_S14_BELOW2 * below2)

            if aim > settle:
                below3 = model.new_int_var(0, aim, f"s14_below3_d{d}_{label}")
                model.add(below3 >= aim - rn_present)
                terms.append(_W_S14_BELOW3 * below3)

    return terms


def _s13_even_presence(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    num_nurses: int,
) -> list[cp_model.LinearExprT]:
    """S13: spread presence evenly, no clumped days (spec S13).

    Two facets, one weight: (i) each of the 14 block presences and (ii) each
    day's on-duty headcount is held to the band [floor(mean), floor(mean)+1]
    of its own week. Presence alone cannot stop fulls clumping onto one day
    (8 fulls and 4F+9H present identically), and headcount is the "half the
    team off in a day" complaint directly. Deviation from the week's own mean
    is what has a gradient, since total presence is fixed by H10; the band
    exists because the mean is rarely an integer.
    """
    terms: list[cp_model.LinearExprT] = []

    # (i) block presence evenness
    block_states = [
        ("m", (ShiftState.AM, ShiftState.FULL)),
        ("a", (ShiftState.PM, ShiftState.FULL)),
    ]
    presences: list[cp_model.LinearExpr] = [
        cp_model.LinearExpr.sum(
            [shift_vars[n][d][s] for n in range(num_nurses) for s in states]
        )
        for d in range(NUM_DAYS)
        for _, states in block_states
    ]
    total_presence = cp_model.LinearExpr.sum(presences)
    mean_p = model.new_int_var(0, num_nurses, "s13_mean_presence")
    model.add(2 * NUM_DAYS * mean_p <= total_presence)
    model.add(total_presence <= 2 * NUM_DAYS * mean_p + 2 * NUM_DAYS - 1)
    for b, presence in enumerate(presences):
        dev = model.new_int_var(0, num_nurses, f"s13_pdev_b{b}")
        model.add(dev >= presence - mean_p - 1)
        model.add(dev >= mean_p - presence)
        terms.append(_W_S13 * dev)

    # (ii) daily on-duty headcount evenness
    workers: list[cp_model.LinearExpr] = [
        cp_model.LinearExpr.sum(
            [
                shift_vars[n][d][s]
                for n in range(num_nurses)
                for s in (ShiftState.AM, ShiftState.PM, ShiftState.FULL)
            ]
        )
        for d in range(NUM_DAYS)
    ]
    total_workers = cp_model.LinearExpr.sum(workers)
    mean_w = model.new_int_var(0, num_nurses, "s13_mean_workers")
    model.add(NUM_DAYS * mean_w <= total_workers)
    model.add(total_workers <= NUM_DAYS * mean_w + NUM_DAYS - 1)
    for d, on_duty in enumerate(workers):
        dev = model.new_int_var(0, num_nurses, f"s13_wdev_d{d}")
        model.add(dev >= on_duty - mean_w - 1)
        model.add(dev >= mean_w - on_duty)
        terms.append(_W_S13 * dev)

    return terms


def _s15_premium_halves(
    shift_vars: ShiftVars,
    num_nurses: int,
    holidays: frozenset[int],
) -> list[cp_model.LinearExprT]:
    """S15: prefer halves over 7-7s on every premium day (spec S15, decision 042).

    Sunday and public-holiday work is paid double; a full concentrates 11 such
    hours on one nurse while halves share them. The light per-full penalty
    leaves exactly as many premium-day fulls as coverage arithmetic forces.
    """
    return [
        _W_S15 * shift_vars[n][day][ShiftState.FULL]
        for day in sorted(premium_days(holidays))
        for n in range(num_nurses)
    ]


def _s16_weight(gap_hours: float, state: ShiftState) -> int:
    """S16's cost for one premium-day shift by a nurse ``gap_hours`` ahead."""
    gap = min(gap_hours, _S16_MAX_GAP_HOURS)
    return round(gap * state.paid_hours * _W_S16 / _S16_FULL_SHIFT_SQ)


def _s16_double_pay_rotation(
    shift_vars: ShiftVars,
    nurses: list[Nurse],
    double_pay_history: dict[str, DoublePayHistory],
    holidays: frozenset[int],
) -> list[cp_model.LinearExprT]:
    """S16: send premium-day shifts to whoever is behind on double pay (spec S16).

    A shift on a Sunday or holiday costs in proportion to how far the nurse's
    surplus sits above the most-behind floor nurse's, times the shift's hours;
    the most-behind costs nothing. S15 fixes how many fulls, S16 only who.
    """
    floor = [i for i, n in enumerate(nurses) if n.rank != Rank.SRN]
    surplus = surplus_hours(double_pay_history, [nurses[i].name for i in floor])
    if not surplus:
        return []
    lowest = min(surplus.values())
    terms: list[cp_model.LinearExprT] = []
    for i in floor:
        gap = surplus[nurses[i].name] - lowest
        for state in (ShiftState.FULL, ShiftState.AM, ShiftState.PM):
            weight = _s16_weight(gap, state)
            if weight:
                terms += [
                    weight * shift_vars[i][day][state]
                    for day in sorted(premium_days(holidays))
                ]
    return terms


def _due_nurses(nurses: list[Nurse], weekend_off_history: dict[str, int]) -> set[int]:
    """Indices of the nurses whose turn it is (fewest completed weekend-offs).

    Absent name = zero, so cold start makes everyone due. One definition,
    read by both S17 facets and by the solver's phase-A tie-break.
    """
    counts = [weekend_off_history.get(n.name, 0) for n in nurses]
    fewest = min(counts)
    return {i for i, c in enumerate(counts) if c == fewest}


def s17_completion_misses(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    nurses: list[Nurse],
    prev_weekend_rest: dict[str, bool],
    weekend_off_history: dict[str, int],
) -> list[cp_model.IntVar]:
    """S17(ii) indicators: one per due nurse carrying a teed-up block in.

    miss_i is 1 when her Sun+Mon do not close the block her stored prior week
    teed up. Built apart from _s17_weekend_off so the solver can also break
    phase A's tie on the same indicators (decision 009). Empty whenever no
    due nurse is teed up, which is most weeks.
    """
    if len(nurses) < 2:
        return []  # a solo ward cannot rotate weekends; coverage owns her days

    due = _due_nurses(nurses, weekend_off_history)
    sun, mon = 0, 1
    misses: list[cp_model.IntVar] = []

    # miss_i is forced up when either Sun or Mon is worked.
    for i, nurse in enumerate(nurses):
        if i not in due or not prev_weekend_rest.get(nurse.name, False):
            continue
        miss = model.new_bool_var(f"s17_miss_n{i}")
        model.add(miss >= 1 - shift_vars[i][sun][ShiftState.REST])
        model.add(miss >= 1 - shift_vars[i][mon][ShiftState.REST])
        misses.append(miss)

    return misses


def _s17_weekend_off(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    nurses: list[Nurse],
    prev_weekend_rest: dict[str, bool],
    weekend_off_history: dict[str, int],
    completion_misses: list[cp_model.IntVar] | None = None,
) -> list[cp_model.LinearExprT]:
    """S17: weekend-off rotation, 2+2 rest days across the seam (spec S17).

    A weekend off grants no extra rest: the standard two rest days on Fri+Sat
    of one week continued by the standard two on Sun+Mon of the next. "Due"
    nurses have the fewest completed weekend-offs in the lookback (absent =
    zero, so cold start makes everyone due). Facet (i) tee-up: a per-nurse
    penalty when a due nurse does not end the week resting Fri+Sat, so the
    solver tees up as many due nurses as S13's evenness allows. Facet (ii)
    completion: a heavier penalty when a due nurse whose stored prior week
    ended Fri+Sat off does not get Sun+Mon. REST is forced on pinned days by
    H2, so days off for any reason count toward a block.

    "Completion outweighs tee-up" is carried structurally (decision 009): the
    same indicators break phase A's tie, so phase B starts from a roster that
    already closes every block it can, whatever the team size.
    """
    if len(nurses) < 2:
        return []  # a solo ward cannot rotate weekends; coverage owns her days

    due = _due_nurses(nurses, weekend_off_history)

    fri, sat = 5, 6
    terms: list[cp_model.LinearExprT] = []

    # (i) tee-up: one miss term per due nurse, no shared "any one" flag. S13's
    # evenness penalty is the only counterweight: a weekend off moves where
    # already-fixed rest days land, so clustering is its only real cost.
    for i in sorted(due):
        end = model.new_bool_var(f"s17_tee_end_n{i}")
        model.add(end <= shift_vars[i][fri][ShiftState.REST])
        model.add(end <= shift_vars[i][sat][ShiftState.REST])
        tee_miss = model.new_bool_var(f"s17_tee_miss_n{i}")
        model.add(tee_miss >= 1 - end)
        terms.append(_W_S17_TEE * tee_miss)

    # (ii) completion: weight the indicators the solver already built for its
    # phase-A tie-break (or build them here when called without them).
    misses = (
        completion_misses
        if completion_misses is not None
        else s17_completion_misses(
            model, shift_vars, nurses, prev_weekend_rest, weekend_off_history
        )
    )
    terms += [_W_S17_COMPLETE * miss for miss in misses]

    return terms


def _s10_block_balance(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    num_nurses: int,
) -> list[cp_model.LinearExprT]:
    """S10: balance morning vs afternoon staff each day (spec S10).

    Penalise the gap between the two blocks, plus an extra penalty whenever
    the afternoon outnumbers the morning: mornings are busier, so a day may
    lean morning-heavy but never afternoon-heavy. Full shifts sit in both
    blocks and cancel out, so the gap is the Am-vs-Pm half-day split and never
    touches a weekly count (H10).
    """
    terms: list[cp_model.LinearExprT] = []

    for d in range(NUM_DAYS):
        morning = cp_model.LinearExpr.sum(
            [
                shift_vars[n][d][s]
                for n in range(num_nurses)
                for s in (ShiftState.AM, ShiftState.FULL)
            ]
        )
        afternoon = cp_model.LinearExpr.sum(
            [
                shift_vars[n][d][s]
                for n in range(num_nurses)
                for s in (ShiftState.PM, ShiftState.FULL)
            ]
        )

        diff = model.new_int_var(-num_nurses, num_nurses, f"s10_diff_d{d}")
        gap = model.new_int_var(0, num_nurses, f"s10_gap_d{d}")
        model.add(diff == morning - afternoon)
        model.add_abs_equality(gap, diff)
        terms.append(_W_S10_GAP * gap)

        # afternoon-excess = max(0, afternoon - morning); minimisation drives it there.
        aft_excess = model.new_int_var(0, num_nurses, f"s10_aft_d{d}")
        model.add(aft_excess >= afternoon - morning)
        terms.append(_W_S10_DIR * aft_excess)

    return terms


def _s11_nurse_am_pm_spread(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    num_nurses: int,
) -> list[cp_model.LinearExprT]:
    """S11: spread each nurse's half-days across morning and afternoon (spec S11).

    Penalise an Am/Pm half-day imbalance beyond one, so a 2:1 split (the best
    possible with three half-days) is free but an all-Am or all-Pm week is not.
    Counters the morning-bias of S7/S9.
    """
    terms: list[cp_model.LinearExprT] = []

    for n in range(num_nurses):
        am_sum = cp_model.LinearExpr.sum(
            [shift_vars[n][d][ShiftState.AM] for d in range(NUM_DAYS)]
        )
        pm_sum = cp_model.LinearExpr.sum(
            [shift_vars[n][d][ShiftState.PM] for d in range(NUM_DAYS)]
        )

        diff = model.new_int_var(-NUM_DAYS, NUM_DAYS, f"s11_diff_n{n}")
        imbalance = model.new_int_var(0, NUM_DAYS, f"s11_imb_n{n}")
        model.add(diff == am_sum - pm_sum)
        model.add_abs_equality(imbalance, diff)

        # One half-day of difference (a 2:1 split) is free; penalise beyond that.
        excess = model.new_int_var(0, NUM_DAYS, f"s11_excess_n{n}")
        model.add(excess >= imbalance - 1)
        terms.append(_W_S11 * excess)

    return terms


def _s12_kind_week_ending(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    num_nurses: int,
) -> list[cp_model.LinearExprT]:
    """S12: prefer endings that leave next week room to be staffed (spec S12).

    Each week is solved on its own, and with H8/H9 hard a week ending in long
    streaks and Saturday 7-7s can make the following week impossible on a
    small ward. Penalise a trailing work run reaching 5 days (again at 6) and
    a Saturday 7-7 (which bans next Sunday's 7-7 via the H9 seam).
    """
    terms: list[cp_model.LinearExprT] = []

    for n in range(num_nurses):
        work = [
            cp_model.LinearExpr.sum(
                [
                    shift_vars[n][d][s]
                    for s in (ShiftState.AM, ShiftState.PM, ShiftState.FULL)
                ]
            )
            for d in range(NUM_DAYS)
        ]

        # Lower-bounded indicators: forced to 1 only when every day in the
        # trailing window is worked; minimisation keeps them 0 otherwise.
        run5 = model.new_bool_var(f"s12_run5_n{n}")  # worked days 2..6
        model.add(run5 >= cp_model.LinearExpr.sum([work[d] for d in range(2, 7)]) - 4)
        run6 = model.new_bool_var(f"s12_run6_n{n}")  # worked days 1..6
        model.add(run6 >= cp_model.LinearExpr.sum([work[d] for d in range(1, 7)]) - 5)

        terms.append(_W_S12_STREAK5 * run5)
        terms.append(_W_S12_STREAK6 * run6)
        terms.append(_W_S12_SAT_FULL * shift_vars[n][NUM_DAYS - 1][ShiftState.FULL])

    return terms


def _s7_am_after_rest(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    num_nurses: int,
) -> list[cp_model.LinearExprT]:
    """S7: prefer an Am shift on the first worked day after a rest day (spec S7)."""
    terms: list[cp_model.LinearExprT] = []

    for n in range(num_nurses):
        for d in range(1, NUM_DAYS):
            bad = model.new_bool_var(f"s7_n{n}_d{d}")
            # Penalise working Pm or Full on the day after a rest day (Am is free).
            model.add(
                bad
                >= shift_vars[n][d - 1][ShiftState.REST]
                + shift_vars[n][d][ShiftState.PM]
                + shift_vars[n][d][ShiftState.FULL]
                - 1
            )
            terms.append(_W_S7 * bad)

    return terms


def _s8_pm_before_rest(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    num_nurses: int,
) -> list[cp_model.LinearExprT]:
    """S8: prefer a Pm shift on the last worked day before a rest day (spec S8)."""
    terms: list[cp_model.LinearExprT] = []

    for n in range(num_nurses):
        for d in range(NUM_DAYS - 1):
            bad = model.new_bool_var(f"s8_n{n}_d{d}")
            # Penalise working Am or Full on the day before a rest day (Pm is free).
            model.add(
                bad
                >= shift_vars[n][d + 1][ShiftState.REST]
                + shift_vars[n][d][ShiftState.AM]
                + shift_vars[n][d][ShiftState.FULL]
                - 1
            )
            terms.append(_W_S8 * bad)

    return terms


def _s9_separator_is_am(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    num_nurses: int,
) -> list[cp_model.LinearExprT]:
    """S9: when a half shift separates two full shifts, prefer it be Am (spec S9)."""
    terms: list[cp_model.LinearExprT] = []

    for n in range(num_nurses):
        for d in range(1, NUM_DAYS - 1):
            bad = model.new_bool_var(f"s9_n{n}_d{d}")
            # Penalise full, Pm, full — the separating half is a Pm (Am is free).
            model.add(
                bad
                >= shift_vars[n][d - 1][ShiftState.FULL]
                + shift_vars[n][d][ShiftState.PM]
                + shift_vars[n][d + 1][ShiftState.FULL]
                - 2
            )
            terms.append(_W_S9 * bad)

    return terms


def _s3_fairness_spread(
    model: cp_model.CpModel,
    shift_vars: ShiftVars,
    num_nurses: int,
) -> list[cp_model.LinearExprT]:
    """S3: penalise workload spread (max - min working days) across nurses."""
    if num_nurses < 2:
        return []  # nothing to balance with a single decision-variable nurse

    # add_max_equality / add_min_equality need plain IntVars, not LinearExprs.
    wd_vars: list[cp_model.IntVar] = []
    for n in range(num_nurses):
        wd = model.new_int_var(0, NUM_DAYS, f"s3_wd_n{n}")
        model.add(
            wd
            == cp_model.LinearExpr.sum(
                [
                    shift_vars[n][d][s]
                    for d in range(NUM_DAYS)
                    for s in (ShiftState.AM, ShiftState.PM, ShiftState.FULL)
                ]
            )
        )
        wd_vars.append(wd)

    max_days = model.new_int_var(0, NUM_DAYS, "s3_max_days")
    min_days = model.new_int_var(0, NUM_DAYS, "s3_min_days")
    spread = model.new_int_var(0, NUM_DAYS, "s3_spread")

    model.add_max_equality(max_days, wd_vars)
    model.add_min_equality(min_days, wd_vars)
    model.add(spread == max_days - min_days)

    return [_W_S3 * spread]
