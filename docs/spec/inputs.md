# Engine spec — input details

Part of the engine spec (`docs/nurse-roster-engine-v1-spec_2.md`), and just as authoritative. How the inputs that §1 names are asked, stored and derived. Moved here word for word from the main file on 2026-12-18 (decision 045).

## Carry-over streak

**Asked once per nurse, not once per facility (ruling 2026-08-20):** entered at onboarding for the whole team, and again for any nurse the tool has never rostered (stored as the date she was last off, so it is asked again once it is out of date — ruling 2026-12-03, §10) — a mid-run transfer-in. Once a nurse appears in a stored week her streak is carried forward from it automatically and her entered answer is never read again, nor allowed to overwrite it. *(This replaces the original "cold-start only" wording; see §10.)*

## Public holidays

**Never entered by hand in the ordinary case:** the application computes Namibia's statutory holidays (Public Holidays Act 26 of 1990: the fixed dates, Good Friday, Easter Monday, Ascension Day, and the Monday after a holiday that falls on a Sunday); the in-charge may mark an extra declared day or unmark a built-in one, once, for her facility. The engine receives only the week's holiday day-indexes.

## Double-pay history

Per nurse: **premium hours** (11 per `7-7`, 6 per `Am`/`Pm` worked on a Sunday or public holiday; a Sunday or public holiday spent on **leave or a requested day off** counts as **taken**, 6h — her own choice, so she cannot be owed double pay for rest she chose; the tool's routine rest day `D` there counts **nothing**, because it was her turn, not her choice, and she is still owed — ruling 2026-12-16) and **weeks on the team**, across the last 52 stored weeks (ruling 2026-12-16, replacing the 4-week full/half Sunday counts). Feeds S16. **Never entered by hand:** derived from stored weeks, with past holidays re-derived from the calendar and the facility's current marks; an absent nurse = no record = at the team average (a transfer-in is neither favoured nor penalised). The SRN has none.

## Weekend-off seam

Per nurse, two derived facts feeding S17: **did the previous stored week end with Fri+Sat off** (the teed-up half of a weekend-off block), and **how many completed weekend-offs** (four consecutive off days across a seam) she has in the lookback window (up to 26 stored weeks). **Never entered by hand:** derived from stored weeks; unknown/absent = not teed, zero history (cold start rotates freely).
