# Double-pay fairness — Sundays and public holidays shared by hours

Date: 2026-12-16 · Approved by Primus in conversation, 2026-12-16

## Intent

Real users asked (relayed by Primus, 2026-12-01) for overtime days to be shared
equally — "not for someone to have 7 Sundays while the other has nothing."
At an MoHSS facility both a Sunday and a public holiday are worked as normal
days and **paid double**. They carry the same weight in a nurse's pay, so what
must come out even is **one number per nurse: her double-pay hours, Sundays and
public holidays together** (Primus, 2026-12-16: "one can have few holidays but
more Sundays … they both have the same weight when it comes to getting paid").

## Facts from Primus (2026-12-16)

- A public holiday is staffed like any other day. **No hours change**: the
  standard week (H10) is untouched; the day is simply claimed as overtime.
- The SRN keeps her `4-7` Mon–Fri on a weekday holiday (holidays run like
  other days). She stays outside the rotation, as she is outside the floor.
- He has not watched whether a Sunday holiday moves to Monday. The Public
  Holidays Act (Act 26 of 1990) says it does; the calendar follows the Act and
  the in-charge can unmark any day.

## Goals

1. The engine knows which days of a week are public holidays.
2. Sunday and holiday shifts go first to the nurse furthest behind on
   double-pay hours, measured fairly for transfer-ins and long leave.
3. The register, the printed sheet and the Team page show it.

## Non-goals

- Pay calculation (spec §9 — the engine counts hours, never money).
- Any change to hours, rest, coverage, or the SRN's schedule.
- Holiday-specific staffing levels (a holiday is staffed like any day).

## Anti-goals

- A holiday changing any nurse's weekly count (would breach H10).
- A transfer-in being handed every Sunday until she "catches up" from zero.
- The tool silently missing a presidentially declared day with no way for the
  in-charge to add it.

## Approaches considered

| | Approach | Trade-off | Outcome |
|---|---|---|---|
| A | Separate holiday rotation beside the Sunday one | Two counts; a nurse can be "even" on each and still behind on pay | Rejected by Primus — pay weight is the same |
| B | Treat a holiday as an extra Sunday in today's 4-week S16 count | Holidays vanish from a 4-week window within a month | Rejected |
| C | Count and display only, no steering | Cheapest; doesn't make shares equal | Rejected |
| **D** | **One double-pay-hours count (Sunday + PH), per week on the team, over 12 months, steering S16** | Replaces S16's full/half mix guarantee with an hours balance | **Chosen by Primus** |

Calendar source: **X — built-in Namibian calendar + the in-charge's own marks**
(chosen) over Y — built-in only (a declared day would wait on a code change).

## The design (as decided)

### 1. Holiday calendar (built in)

A pure function `namibian_public_holidays(year) -> set[date]`, stdlib only (no
`holidays` package — it lags new days such as Genocide Remembrance Day):

- Fixed: 1 Jan, 21 Mar, 1 May, 4 May, 25 May, 28 May (Genocide Remembrance,
  from 2025), 26 Aug, 10 Dec, 25 Dec, 26 Dec.
- Easter-based: Good Friday, Easter Monday, Ascension Day (Easter + 39).
- Act rule: a holiday falling on a Sunday adds the following Monday.

### 2. The in-charge's marks

A facility-level table of overrides: `(facility_id, date, is_holiday)` —
`true` adds a declared day, `false` removes a built-in one. RLS like every
owned table. Effective holidays = calendar ∪ added − removed. Marked on the
register by tapping a date header; shown as **PH** on the register and the
printed sheet.

### 3. Engine input

`RosterInput` gains the week's holiday day-indexes (0–6). The engine never
computes dates itself; the application derives them (calendar + marks).
"Premium day" = Sunday (index 0) or a holiday index.

### 4. History: double-pay hours (replaces `SundayHistory`)

Per current floor nurse, over the stored weeks of the **last 12 months**
(52 weeks; today's widest lookback is 26):

- `premium_hours` = 11 per 7-7 + 6 per Am/Pm worked on a premium day;
- `weeks_on_team` = stored weeks she appears in.

The **team rate** = Σ premium_hours ÷ Σ weeks_on_team over current floor
nurses. Her **fair share** = team rate × her weeks_on_team, and her
**surplus** = premium_hours − fair share (negative = behind). Measured in
hours, not as a rate, so one full shift always weighs 11h however long the
window (a rate would dilute it 52-fold — Claude's refinement while planning,
same intent: "per week on the team"). A nurse with no stored week
(transfer-in) has surplus 0 — at the team average, no bias either way. Past
holidays are re-derived from the calendar + current marks, so a day marked
late still counts.

### 5. Steering (S16 rewritten, S15 extended)

- **S15** — prefer halves over 7-7s on **every premium day**, not only Sunday.
  Same weight, same tier.
- **S16** — assigning a premium-day shift costs in proportion to how far the
  nurse's surplus sits above the most-behind nurse's surplus, scaled by the
  shift's hours. The most-behind nurse costs nothing. Same tier as today
  (above S7–S9, below S12/S13).

### 6. Display

- **Team page**: each nurse's double-pay hours over the window and the team
  average.
- **Warnings** (spec §7): the "Sunday duty" list becomes "Sunday / PH duty"
  per premium day.

## Calls left to the builder (Claude's, marked as such)

- **Overdue warning** (Claude's call): the "hasn't had a full Sunday in N
  weeks" warning is replaced by "behind on double-pay hours" — fires when her
  surplus is −11h or lower (one full shift behind her fair share) and she
  works no premium shift this week. A full-Sunday warning no longer matches
  a measure where an even nurse may legitimately have only halves.
- **Integer weights** (Claude's call): CP-SAT needs integer coefficients;
  coefficient = round(gap_hours × shift_hours × 30 / 121), so a nurse one
  full shift (11h) ahead pays 30 for a premium 7-7 — today's
  one-full-Sunday weight — and 16 for a premium half.
- Marks live on the facility, not the department: holidays are national, and
  a facility's departments share one calendar.

## Spec and records to update (before code)

- Engine spec §1 (Holidays input; "Sunday history" → double-pay history),
  S3 (PH counting now built), S15, S16, §5 priority line, §7 warnings.
- Decision **042** (owner: Primus) — double-pay hours, Sunday + PH together,
  12-month window, built-in calendar + marks; supersedes S16's
  "~1 full + ~3 half Sundays per cycle" mix.
- Note: two decision files are numbered 041; renumbering is out of scope.

## Testing

- Calendar: known years (Easter dates; a Sunday holiday adds Monday; 28 May
  from 2025).
- Engine: a holiday week gives no nurse different hours (H10 untouched); the
  behind nurse gets the premium shift; halves preferred on a weekday holiday.
- Service: transfer-in starts at the average; a late mark re-derives history.
- Golden Aranos test stays green unchanged: its week has no holiday and it
  runs with no Sunday history (cold start), so neither S15 nor S16 changes it.
- `tests/test_sunday_rotation.py` is rewritten for the hours measure.
