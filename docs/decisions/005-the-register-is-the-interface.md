# 005 — The register is the interface

- **Date:** 2026-08-20
- **Owner:** Primus (project-shaping: it replaces the app's primary flow and is
  visible to every user). Decisions 9 and 10 in the design spec are mine.

## Context

The launch funnel recorded on 2026-07-25 showed 32 signups, ~5 active, and
**9 stalled after entering a full team**. Two fixes aimed at that exact point —
save & add another (PR #53) and the plain-language "when was she last off?"
picker (PR #64) — had both shipped *before* the count was taken. The drop-off
survived them.

Primus's reading: *"they don't understand what the fuck is happening on the
screen"*, and entering a team is a lot of work to do before anything happens.
His instruction: *"We must remove all friction in this app, all friction, if
possible."*

Two of his three proposed fixes turned out to be already built. That is the
fact that decided the approach — patching friction had already been tried and
had already failed, so a third round of the same kind of change was not worth
buying.

## Decisions

**1. The off-duty register is the interface, from the first screen.** The app
was form-shaped for a grid-shaped job: a facility form, then the same nurse form
N times, then a different grid with a hidden gesture, and the register — the one
artifact she reads fluently — shown last, as output. It becomes the first thing
she sees and the only screen she uses, changing state in place rather than
navigating.

**2. Onboarding is the first run of the weekly ritual, not configuration.**
Paper has no onboarding; she opens the register and starts writing. Every screen
placed before her first roster is a cost paper never charged her, paid before she
has any evidence the tool works. Nobody quits after seeing the thing work.

**3. The day columns unlock when the team is saved, not when she generates.**
This came out of following the paper: she writes the requested days off from the
request book *first*, then fills the rest around them. Marking-then-generating is
the ritual's own order, and it also means week 2 opens exactly where her job
starts.

**4. The app reproduces MoHSS form 9-1/0037 exactly — on screen and in print.**
Primus raised this tentatively (*"I think it would be nice if we use the exact
form for the government? i am just saying"*); a photo of the real register turned
out to be in `media/`, so the layout is documented rather than guessed. The paper
carries a printed notice — *"No off duty changes may be made without permission of
officer in charge"* — which makes it an instrument of authority. A printout that
reproduces the form inherits that authority; a generic app export does not. It
also removes any separate question of what the export should look like: what she
edits is what the matron receives.

**5. The NIGHT DUTY section is omitted from our output entirely.** The form
carries one; night rostering is v2. Printing an empty official section would
imply a capability we do not have. The cost is accepted: she keeps a second paper
form for nights until v2.

**6. Hand edits are allowed, and are refused when illegal — then repaired.** A
drag that would break a hard rule snaps back with the reason, and is followed by
an offer to pin the swap and re-solve the rest of the week around it. Rigidity
sends people back to paper; a silent illegal roster destroys the only guarantee
the product has. This is the path that gives up neither.

**7. Skipping a nurse's carry-over stays allowed, but is never silent.** An
unanswered nurse is stored as `0`, which means "starts fresh" — the most
permissive assumption available, and today it is invisible. A nurse who actually
worked five days and was skipped can lawfully be given six more: eleven straight
days on the real ward, which is precisely the failure in the project brief. Every
skipped nurse is now named in the warnings under the finished register, where it
can still be caught before she signs.

## Rejected alternatives

- **A friction sweep without the rebuild** — cheaper, and it ships the design
  brief we already wrote; rejected because two friction fixes had already shipped
  and the drop-off did not move.
- **Instrument the funnel first, then decide** — would have replaced guesswork
  with evidence; rejected as too slow against a leak already costing a third of
  signups. The consequence is recorded as a known risk in the spec: we will not
  be able to tell whether this worked.
- **Interviewing the 9 who stalled first** — cheapest source of truth at n=32;
  same reason.
- **Exact form in the PDF, app-native on screen** — better thumb ergonomics on a
  360px phone; rejected because it gives up "what you see is what the matron
  gets", which is the whole point of matching the form.
- **Allow any drag and warn loudly** — maximum flexibility; rejected because it
  lets the app print a roster it knows is illegal, contradicting CLAUDE.md's core
  guarantee.
- **Blocking the first roster until every carry-over is answered** — safest;
  rejected as a hard wall in the exact place we are removing walls.
