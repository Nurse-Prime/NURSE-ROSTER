# App navigation — always know where you are

- **Date:** 2026-12-16
- **Status:** built (branch feat/app-navigation), approved by Primus 2026-12-16
- **Decision record:** `docs/decisions/044-the-app-has-a-frame-and-a-menu.md`

## Intent

Primus, 2026-12-16: *"The links to various important pages are not even real
proper buttons, and they are hidden where most users won't see them … I found
myself looking for the settings page so hard."* Then: *"there is just no proper
organisation of everything in the app. Like a proper home page, users need to
clearly see and know that now I am in the home page, now I am in the Aranos
facility, now I am in settings, like a proper app!"*

He wants **a menu where everything is**, **Home as the default**, a facility
page that **clearly says which facility you are in**, and navigation that is
**always visible where it is needed**.

Why it matters more than polish: the app is installed as a PWA in standalone
mode (`manifest.webmanifest`: `"display": "standalone"`). Installed, there is
no browser back button or address bar — on an iPhone there is no system back
at all. Today every page except the register leans on the browser for "where
am I / how do I get out", so in the installed app the hub links at the bottom
of the register are the *only* way around.

## What exists today

- One top bar on every page: brand (→ Home), EN/AF pill, a small grey
  underlined "Account" link. It never names the facility or the page.
- Home (`/`, `facilities.html`) lists facility cards. Nothing says "Home".
- A **departmental** facility opens on a ward list (`facility_departments.html`);
  a **combined** facility redirects straight to its one register.
- Per roster unit (ward or combined facility) there are: Register
  (`sheet.html`), Team (`team.html`, `team_edit.html`), Past weeks
  (`weeks.html`, single week view), Month (`month.html`, only when the monthly
  view is on), Settings (`settings.html`), Last days off (`last_off.html`) and
  the delete confirmations.
- The register links to Team · Edit team · Past weeks · Settings as small text
  links (`.quiet-link`) at the very bottom of the page, under the grid, the
  holidays card and the day-duty note (`sheet.html` `sheet-nav`). Every other
  unit page has only a "Back" link to the register.
- Already pinned to the screen: the register's dates row (sticky top), the
  register's action bar "Make the roster" (`.sheet-bar`, sticky bottom), the
  bulk-select bar on Team / Past weeks (`.bulk-bar`, sticky bottom), and the
  leave-type bottom sheet (`.sheet-backdrop`, fixed, z-index 50).

## Goals

1. On every signed-in page she can tell, without thinking, **where she is**:
   Home, or which facility (and ward), and which page inside it.
2. Every page of a facility is **one tap away** from every other, through a
   control that is always on screen on a phone.
3. **One menu holds everything** that is not a daily destination, so nothing
   has to be hunted for again.
4. It works in the installed app with no browser chrome: every page has its own
   way back up.

## Non-goals

- No change to what any page *does* — the register, team, weeks, month and
  settings keep their content and behaviour.
- The public pages (landing, login, signup, privacy, terms) keep their current
  top bar.
- No JavaScript framework, no client-side routing (decision of 2026-06-09:
  server-rendered Flask, light JS only where it helps). The new navigation
  needs **no JavaScript at all**.
- No swipe gestures, no animations beyond what CSS already does.

## Anti-goals (failure even if it "works")

- Settings (or anything) ends up behind a control she has to discover — the
  exact failure being fixed.
- Navigation chrome prints on the matron's sheet (decision 005: what she sees
  is the form the matron gets).
- The bottom bar covers the "Make the roster" button, the bulk-delete bar, the
  leave picker, or the last rows of the grid.
- Icon-only buttons whose meaning she has to guess.

## Approaches considered

| | Approach | Trade-off | Verdict |
|---|---|---|---|
| A | **Combo: a bottom bar with the daily sections + "Menu", where Menu holds everything else** | ~56px of phone height; one more page (the menu) | **Chosen by Primus** |
| B | Bottom tab bar only, every destination a tab | Visible, but 6+ destinations don't fit a 360px phone (platform guidance caps a bar at 5) | Rejected |
| C | A ☰ menu in the top bar only | Saves the most room, but hides everything — NN/g measured hidden navigation as markedly less discoverable and slower, on phones too; out of thumb reach | Rejected — it is the problem being reported |
| D | A button row at the top of each page, no fixed bar | Cheapest; but scrolls away on a long register | Rejected — "always visible" |

Primus first leaned to C (*"if there is at least a menu where everything is,
it's even better use of a small phone screen"*), then chose A once the guidance
was laid out: *"Sure, that sounds much better… let's do it!"* Guidance used:
web.dev PWA app design (standalone apps must supply their own back/up),
Microsoft Edge PWA best practices (app-style navigation, not a website header),
Android/Material layout guidance (a bottom bar for 3–5 top-level destinations;
a top-bar menu is out of thumb reach), NN/g hamburger-menu study (combo beats
hidden).

## The design

### 1. Three levels, each named on screen

```
Home  ──►  Facility  ──►  (Ward, if departmental)  ──►  a page of that unit
```

- **Home** = the facility list at `/`. It stays the app's start page
  (`start_url: "/"`, unchanged).
- **Facility** = the ward list, for a departmental facility only. A combined
  facility has no separate level: it *is* its unit.
- **Unit** = a ward, or a combined facility. This is where the bar lives.

### 2. Home

- Top bar as today (brand, EN/AF), but **Account becomes a real button**: a
  bordered pill with a person icon and the word "Account", at least 44px tall.
- The page says it is Home: a small "Home" label above the existing
  "Welcome back." heading, and the browser/tab title becomes
  "Home — Off-On Duty".
- No bottom bar on Home — no unit has been chosen yet, so there is nothing for
  its tabs to point at.

### 3. Departmental facility (ward list)

- The **unit header** (§4) with ‹ Home and the facility's name.
- The ward cards and "Add department" as today. No bottom bar (no ward chosen).

### 4. Unit pages — the unit header

On every page of a unit, the site top bar is **replaced** by a unit header
(not sticky — the register's dates row already owns the top edge):

```
┌────────────────────────────────┐
│ ‹ Home                         │  ← "up" button, 44px, says where it goes
│ Aranos Health Centre           │  ← the unit, large: "you are in Aranos"
└────────────────────────────────┘
  Settings                          ← the page's own h1, as today
```

- The up button names its target: **"‹ Home"** for a combined facility,
  **"‹ <Facility name>"** for a ward (to its ward list). On a sub-page (Edit
  team, one saved week, Last days off, any delete confirmation) it points to
  that page's section instead: "‹ Team", "‹ Past weeks", "‹ Register".
- A ward shows "Facility / Ward" using the existing `unit_name` crumb.
- Each page keeps its own `<h1>`. The existing standalone "Back" links
  (`.back-link`) on unit pages are removed — the up button replaces them.
- Language (EN/AF) and Account move into the Menu on unit pages.
- Not printed.

### 5. The bar

Four items, each an icon **with its word underneath** (never icon-only):

| Item | Goes to | Lit on |
|---|---|---|
| **Register** | the unit's sheet | sheet, Last days off |
| **Team** | team page | team, edit team, team delete |
| **Past weeks** | saved weeks list | weeks, single week, week deletes, Month |
| **Menu** | the unit's menu page | menu, settings, department/facility delete |

- **Phone (narrow screens):** fixed to the bottom, 56px plus the home-indicator
  safe area, full width, each item at least 48px wide and tall. The current
  item is lit (primary colour + a pill behind the icon) and carries
  `aria-current="page"`.
- **Wider screens:** the same four items as a row of tabs directly under the
  unit header, scrolling with the page. Same lit state.
- Wrapped in `<nav aria-label="…">`. Hidden in print.
- **Stacking:** on a phone, the sticky bars (`.sheet-bar`, `.bulk-bar`) sit
  *on top of* the nav bar — their `bottom` offset becomes the nav bar's height
  — and the page gets bottom padding so the last grid row and the footer clear
  both. The leave-type sheet (z-index 50) still covers everything.

### 6. The Menu page

A server-rendered page at `/d/<id>/menu` — the "More" tab pattern of phone
apps. A page rather than a pop-up because it needs no JavaScript, works on
every phone browser, and the back gesture behaves as expected. Rows are full
width, at least 48px, icon + label + chevron, grouped under small headings:

```
 This ward / This facility
   ⚙  Settings                      ›
   📅  Month view          (only when the monthly view is on)
   🕘  Last days off answers   (only when the register offers it today:
                                 some nurse has never been rostered)
 Switch
   🏠  All facilities (Home)         ›
   🏥  Other wards in <Facility>     ›   (departmental only)
 You
   👤  Account                       ›
   🌐  Language   [English | Afrikaans]
   📄  Privacy · Terms
   ↪  Sign out
```

Settings sits first — it is the page that started this.

### 7. Removed or changed in existing pages

- `sheet.html`: the bottom `sheet-nav` row (Team · Edit team · Past weeks ·
  Settings) is removed; the bar replaces it. "Edit team" is reached from the
  Team page, as it already is there.
- The unit pages' `.back-link` "Back" links are removed (§4 replaces them).
- The Month button in the register's header stays — it belongs to that week's
  context and is what the monthly nudge points at.
- Base template: a block lets unit pages swap the site top bar for the unit
  header and add the bar; all other pages are untouched.

### 8. Accessibility and language

- Text labels always visible; icons `aria-hidden`. Tap targets ≥ 44px (bar
  items ≥ 48px). Visible focus ring. `forced-colors` keeps the lit state
  visible (border, not just colour).
- New strings in EN with Afrikaans first drafts flagged `# review`, as the
  catalog already does.

### 9. Tests

- Every unit page renders the bar with exactly one item lit, and the right one.
- The up button points to the right place: Home for a combined facility, the
  ward list for a ward, the section page from a sub-page.
- `/d/<id>/menu`: renders for the owner; another owner's id is 404 (same
  owner-scoping as every unit route). Month row only when the monthly view is
  on; "Other wards" only for a departmental facility.
- Home shows the "Home" label and the Account button; no bar.
- The register no longer renders the old `sheet-nav` row.
- Print stylesheet hides the unit header and the bar (asserted on the class).
- Phone walk-through at 360px (the existing harness): register with the action
  bar, team in select mode, menu page, settings — nothing covered.

## Calls made by Claude (check these)

- The first tab is labelled **Register**, matching the page's own title "Off
  Duty Register", not "Roster".
- Account, the facility-new and department-new pages keep the site top bar —
  they are not inside a unit.
- The register keeps its "Change the last days off answers" link where it is;
  the menu adds a second way in, under the same condition.

## Left to the builder

- Exact icons (Lucide, added to `_icons.html`; no emoji), colours from existing
  tokens, the breakpoint for bar-vs-tabs (match the existing 480px/768px usage).
- Copy for the new strings, within the words above.
- Whether the menu page reuses an existing card/list style or gets its own.
