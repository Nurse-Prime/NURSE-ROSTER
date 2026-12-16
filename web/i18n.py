"""Lightweight, dependency-free internationalisation for the web interface.

The brief notes that the nurses "read little English", so the UI text is
translatable. The visual grid already carries meaning through colour tags; this
covers the *words* (buttons, labels, messages, day names, shift tags).

One catalog, ``key -> {lang_code: text}``, with English as the always-present
fallback. Templates call ``t('key')`` (bound to the request's language by a
context processor in :mod:`web`); views call :func:`translate` directly. Adding a
language = filling in its column here — no code change elsewhere.

The Afrikaans below is a FIRST DRAFT for the nurse-in-charge to correct (the
agreed "I draft, you correct" flow). Terms flagged ``# review`` are the ones most
worth a second look (clinical/leave vocabulary). Domain shorthand that should NOT
be translated — rank codes (SRN/RN/EN), shift codes (7-7, D(r)), the 4-7 tag —
deliberately has no key.
"""

import datetime
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # Type-only: this module stays runtime-dependency-free (engine and the
    # app service layer included).
    from app.service import NurseRotationSummary
    from engine.model import InfeasibleResult

DEFAULT_LANG = "en"
# Display name of each supported language, shown in the language toggle.
LANGUAGES: dict[str, str] = {"en": "English", "af": "Afrikaans"}

# Short day names, Sunday-first (the roster week runs Sun–Sat).
_DAY_NAMES: dict[str, tuple[str, ...]] = {
    "en": ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"),
    "af": ("Son", "Maa", "Din", "Woe", "Don", "Vry", "Sat"),
}

_CATALOG: dict[str, dict[str, str]] = {
    # --- chrome / navigation ---
    "nav.brand": {"en": "Off-On Duty", "af": "Off-On Duty"},
    "lang.label": {"en": "Language", "af": "Taal"},
    "nav.account": {"en": "Account", "af": "Rekening"},
    "nav.home": {"en": "Home", "af": "Tuis"},  # review
    "nav.label": {"en": "Roster pages", "af": "Roosterbladsye"},  # review
    "nav.register": {"en": "Register", "af": "Register"},  # review
    "nav.menu": {"en": "Menu", "af": "Kieslys"},  # review
    "menu.title": {"en": "Menu", "af": "Kieslys"},  # review
    "menu.this_department": {"en": "This department", "af": "Hierdie afdeling"},
    "menu.this_facility": {"en": "This facility", "af": "Hierdie fasiliteit"},
    "menu.switch": {"en": "Switch", "af": "Wissel"},  # review
    "menu.you": {"en": "You", "af": "Jy"},
    "menu.all_facilities": {
        "en": "All facilities (Home)",
        "af": "Alle fasiliteite (Tuis)",
    },  # review
    "menu.other_departments": {
        "en": "Other departments in {facility}",
        "af": "Ander afdelings in {facility}",
    },
    "menu.language": {"en": "Language", "af": "Taal"},
    # --- SEO defaults (the <title> + meta description on pages that don't set
    # their own; the brand name itself is not translated). ---
    "meta.title": {
        "en": "Off-On Duty — fair, legal nurse rosters in minutes",
        "af": "Off-On Duty — billike, wettige verpleegroosters in minute",
    },
    "meta.description": {
        "en": (
            "Generate fair, legally compliant nurse rosters for your Namibian "
            "health facility in minutes — Labour-Act safe, with a registered "
            "nurse on every shift."
        ),
        "af": (
            "Skep billike, wetlik-voldoenende verpleegroosters vir jou Namibiese "
            "gesondheidsfasiliteit in minute — voldoen aan die Arbeidswet, met 'n "
            "geregistreerde verpleegkundige op elke skof."
        ),
    },
    # --- public landing page (Afrikaans is a first draft to be corrected) ---
    # The display headline breaks per sentence part (one .line span each), and
    # the break point differs between languages — hence two keys, not one.
    "landing.hero.title.line1": {
        "en": "The weekend arguments",
        "af": "Die naweek-rusies",
    },
    "landing.hero.title.line2": {
        "en": "end here.",
        "af": "eindig hier.",
    },
    "landing.hero.subtitle": {
        "en": (
            "Off-On Duty draws your ward's weekly off-duty roster for you — "
            "sharing weekends, Sundays and hours evenly, keeping every shift "
            "legal, and handing you a finished week in minutes instead of hours."
        ),
        "af": (
            "Off-On Duty stel jou saal se weeklikse afdiensrooster vir jou op — "
            "versprei naweke, Sondae en ure eweredig, hou elke skof wettig, en gee "
            "jou 'n voltooide week in minute in plaas van ure."  # review
        ),
    },
    "landing.cta.create": {
        "en": "Create your free account",
        "af": "Skep jou gratis rekening",
    },
    "landing.cta.nocard": {
        "en": "No card needed. Set up your team once — then it's one tap a week.",
        "af": (
            "Geen kaart nodig nie. Stel jou span een keer op — daarna is dit een "
            "tik per week."
        ),
    },
    "landing.hero.note": {
        "en": "For nurses-in-charge at Namibian MoHSS facilities",
        "af": "Vir verpleegkundiges-in-beheer by Namibiese MoHSS-fasiliteite",
    },
    # --- short section labels for the masthead's anchor links ---
    "landing.nav.rules": {"en": "The rules", "af": "Die reëls"},
    "landing.nav.faq": {"en": "Questions", "af": "Vrae"},
    # Landmark names announced by screen readers, never drawn on screen.
    "landing.nav.label": {"en": "Main menu", "af": "Hoofkieslys"},  # review
    "landing.footer.nav.label": {"en": "Legal", "af": "Regsinligting"},  # review
    # --- hero fact strip (the social-proof line: real law, real ward) ---
    "landing.fact.law": {
        "en": "Namibian Labour Act 11 of 2007",
        "af": "Namibiese Arbeidswet 11 van 2007",
    },
    "landing.fact.ward": {
        "en": "Built inside a working MoHSS ward",
        "af": "Gebou binne 'n werkende MoHSS-saal",  # review
    },
    "landing.fact.lang": {
        "en": "English & Afrikaans",
        "af": "Engels & Afrikaans",
    },
    "landing.fact.phone": {
        "en": "Works on any phone",
        "af": "Werk op enige foon",
    },
    # --- the rules ledger (replaces the old three-claim band) ---
    "landing.rules.kicker": {"en": "The guarantees", "af": "Die waarborge"},
    "landing.rules.title": {
        "en": "The rules it never breaks",
        "af": "Die reëls wat dit nooit breek nie",
    },
    "landing.rules.intro": {
        "en": (
            "Every roster is checked against the law before you ever see it. "
            "These aren't promises — they're mathematics."
        ),
        "af": (
            "Elke rooster word teen die wet gekontroleer voordat jy dit ooit "
            "sien. Dit is nie beloftes nie — dit is wiskunde."  # review
        ),
    },
    "landing.rules.r1.title": {
        "en": "Never more than six days in a row",
        "af": "Nooit meer as ses dae aanmekaar nie",
    },
    "landing.rules.r1.body": {
        "en": (
            "Checked across the join between weeks — exactly where hand-drawn "
            "rosters quietly slip to eight or nine."
        ),
        "af": (
            "Gekontroleer oor die naat tussen weke — presies waar handgetekende "
            "roosters stilweg na agt of nege gly."  # review
        ),
    },
    "landing.rules.r2.title": {
        "en": "A registered nurse on every shift",
        "af": "'n Geregistreerde verpleegkundige op elke skof",
    },
    "landing.rules.r2.body": {
        "en": (
            "Morning and afternoon, every day of the week — weekends included, "
            "no exceptions."
        ),
        "af": (
            "Oggend en middag, elke dag van die week — naweke ingesluit, geen "
            "uitsonderings nie."
        ),
    },
    "landing.rules.r3.title": {
        "en": "Rest days come together",
        "af": "Rusdae kom saam",
    },
    "landing.rules.r3.body": {
        "en": (
            "Days off form one proper break — never lonely single days "
            "scattered through the week."
        ),
        "af": (
            "Afdae vorm een behoorlike breek — nooit enkele los dae deur die "
            "week gestrooi nie."  # review
        ),
    },
    "landing.rules.r4.title": {
        "en": "Sundays take turns",
        "af": "Sondae maak beurte",
    },
    "landing.rules.r4.body": {
        "en": (
            "The Sunday premium rotates through the whole team. Everyone gets "
            "a share; nobody carries them all."
        ),
        "af": (
            "Die Sondag-premie roteer deur die hele span. Almal kry 'n deel; "
            "niemand dra almal nie."  # review
        ),
    },
    "landing.rules.r5.title": {
        "en": "It never bluffs",
        "af": "Dit bluf nooit nie",
    },
    "landing.rules.r5.chip": {
        "en": "Thursday can't be staffed legally",
        "af": "Donderdag kan nie wettig beman word nie",
    },
    "landing.rules.r5.body": {
        "en": (
            "If a week truly can't be staffed legally, it names the day and "
            "the rule — it will not hand you a broken roster."
        ),
        "af": (
            "As 'n week werklik nie wettig beman kan word nie, noem dit die dag "
            "en die reël — dit sal jou nooit 'n gebroke rooster gee nie."
        ),
    },
    # --- FAQ ---
    "landing.faq.kicker": {"en": "Before you join", "af": "Voor jy aansluit"},
    "landing.faq.title": {
        "en": "Questions, answered",
        "af": "Vrae, beantwoord",
    },
    "landing.faq.q1": {
        "en": "Does it work on my phone?",
        "af": "Werk dit op my foon?",
    },
    "landing.faq.a1": {
        "en": (
            "Yes. It runs in the browser on any phone and installs to your home "
            "screen like an app — built for weak hospital Wi-Fi from day one."
        ),
        "af": (
            "Ja. Dit loop in die blaaier op enige foon en installeer op jou "
            "tuisskerm soos 'n app — van dag een af gebou vir swak "
            "hospitaal-Wi-Fi."  # review
        ),
    },
    "landing.faq.q2": {
        "en": "What does it cost?",
        "af": "Wat kos dit?",
    },
    "landing.faq.a2": {
        "en": (
            "Nothing while we're in early access. Pricing will be about N$50 a "
            "month when it arrives — and early users hear first."
        ),
        "af": (
            "Niks terwyl ons in vroeë toegang is nie. Pryse sal sowat N$50 per "
            "maand wees wanneer dit kom — en vroeë gebruikers hoor eerste."
        ),
    },
    "landing.faq.q3": {
        "en": "What happens if a week can't be staffed?",
        "af": "Wat gebeur as 'n week nie beman kan word nie?",
    },
    "landing.faq.a3": {
        "en": (
            "The app tells you which day fails and which rule it breaks, so you "
            "can escalate early — it never quietly hands you an illegal roster."
        ),
        "af": (
            "Die app sê vir jou watter dag faal en watter reël dit breek, sodat "
            "jy vroeg kan eskaleer — dit gee nooit stilweg 'n onwettige rooster "
            "nie."
        ),
    },
    "landing.faq.q4": {
        "en": "Who can see my team?",
        "af": "Wie kan my span sien?",
    },
    "landing.faq.a4": {
        "en": (
            "Only you. Your facility, your team and every roster are private to "
            "your account."
        ),
        "af": (
            "Net jy. Jou fasiliteit, jou span en elke rooster is privaat tot jou "
            "rekening."
        ),
    },
    "landing.grid.caption": {
        "en": (
            "A neat, hand-filled off-duty roster form — fair, legal, ready " "to share."
        ),
        "af": (
            "'n Netjiese, met die hand ingevulde afdiensvorm — billik, "
            "wettig, gereed om te deel."  # review
        ),
    },
    # --- the hero's proof: labels on the hand-filled register form ---
    "landing.form.org": {
        "en": "Off-On Duty · MoHSS off-duty register",
        "af": "Off-On Duty · MoHSS afdiensregister",
    },
    "landing.form.title": {
        "en": "Weekly off-duty roster",
        "af": "Weeklikse afdiensrooster",
    },
    "landing.form.facility": {"en": "Facility", "af": "Fasiliteit"},
    "landing.form.ward": {"en": "Ward", "af": "Saal"},
    "landing.form.week_ending": {"en": "Week ending", "af": "Week eindig"},
    # The handwriting's values, translated like their labels ("Aranos H.C."
    # and the signature stay as proper nouns).
    "landing.form.no": {"en": "Form OD·7", "af": "Vorm OD·7"},  # review
    "landing.form.ward_value": {"en": "General", "af": "Algemeen"},  # review
    "landing.form.week_value": {"en": "13 Jun", "af": "13 Jun"},
    "landing.form.act": {"en": "Act 11/2007", "af": "Wet 11/2007"},  # review
    "landing.form.checked": {
        "en": "Checked against the Labour Act 11 of 2007",
        "af": "Nagegaan teen die Arbeidswet 11 van 2007",
    },
    "landing.form.sig_label": {"en": "Sister i/c", "af": "Suster in beheer"},
    "landing.form.stamp": {"en": "Complies", "af": "Voldoen"},
    "landing.how.kicker": {"en": "Three steps", "af": "Drie stappe"},
    "landing.how.title": {"en": "How it works", "af": "Hoe dit werk"},
    "landing.how.s1.title": {
        "en": "Add your team — once",
        "af": "Voeg jou span by — een keer",
    },
    "landing.how.s1.body": {
        "en": "Names, ranks, who's a midwife. You only do this once.",
        "af": "Name, range, wie 'n vroedvrou is. Jy doen dit net een keer.",
    },
    "landing.how.s2.title": {"en": "Mark who's off", "af": "Merk wie af is"},
    "landing.how.s2.body": {
        "en": "Tap in requested days off and leave for the week.",
        "af": "Tik versoekte afdae en verlof vir die week in.",
    },
    "landing.how.s3.title": {"en": "Press generate", "af": "Druk skep"},
    "landing.how.s3.body": {
        "en": "A complete, legal, fair roster in seconds — print or share.",
        "af": "'n Volledige, wettige, billike rooster in sekondes — druk of deel.",
    },
    "landing.cred.kicker": {
        "en": "Why it can be trusted",
        "af": "Hoekom dit vertrou kan word",
    },
    "landing.cred.title": {
        "en": "Built on the law, not guesswork",
        "af": "Gebou op die wet, nie raaiwerk nie",
    },
    "landing.cred.credit": {
        "en": "Healthcare, held to the law",
        "af": "Gesondheidsorg gemeet teen die wet",
    },
    "landing.cred.emblem_alt": {
        "en": (
            "An emblem: the scales of justice crowned with a health cross — "
            "healthcare held to the law"
        ),
        "af": (
            "'n Embleem: die skaal van geregtigheid gekroon met 'n "
            "gesondheidskruis — gesondheidsorg gemeet teen die wet"  # review
        ),
    },
    "landing.cred.body": {
        "en": (
            "Off-On Duty is built directly on the Namibian Labour Act (Act 11 of "
            "2007) and the real off-duty practices at MoHSS facilities like Aranos "
            "Health Centre. Every roster it produces is mathematically checked "
            "against the law — and if a week genuinely can't be staffed legally, "
            "it tells you which day fails instead of quietly handing you a broken "
            "roster. You and your matron always have the final say: it supports "
            "your judgment, it never replaces it."
        ),
        "af": (
            "Off-On Duty is direk gebou op die Namibiese Arbeidswet (Wet 11 van "
            "2007) en die werklike afdienspraktyke by MoHSS-fasiliteite soos "
            "Aranos-gesondheidsentrum. Elke rooster wat dit maak, word wiskundig "
            "teen die wet gekontroleer — en as 'n week werklik nie wettig beman "
            "kan word nie, sê dit vir jou watter dag faal in plaas daarvan om "
            "stilweg 'n gebroke rooster te gee. Jy en jou matrone het altyd die "
            "finale sê: dit ondersteun jou oordeel, dit vervang dit nooit nie."
        ),
    },
    "landing.cred.builtby": {
        "en": "Made in Namibia, for Namibian nurses.",
        "af": "In Namibië gemaak, vir Namibiese verpleegkundiges.",
    },
    "landing.final.title": {
        "en": "Get your weekends back.",
        "af": "Kry jou naweke terug.",
    },
    # --- facilities list ---
    "facilities.title": {"en": "Facilities", "af": "Fasiliteite"},
    "facilities.empty": {"en": "No facilities yet.", "af": "Nog geen fasiliteite nie."},
    "facilities.welcome": {"en": "Welcome back.", "af": "Welkom terug."},
    "facilities.welcome_lead": {
        "en": "Which facility are we managing today?",
        "af": "Watter fasiliteit bestuur ons vandag?",  # review
    },
    "facilities.staff": {"en": "Team of {n}", "af": "Span van {n}"},  # review
    "facilities.departments": {
        "en": "Departments: {n}",
        "af": "Afdelings: {n}",  # review
    },
    # The card's pill (decision 041): ready = the coming week is planned.
    "facilities.status.ready": {"en": "Roster ready", "af": "Rooster gereed"},  # review
    "facilities.status.needs_planning": {
        "en": "Needs planning",
        "af": "Moet beplan word",  # review
    },
    "facilities.status.no_team": {
        "en": "Add your team",
        "af": "Voeg jou span by",  # review
    },
    "action.add_facility": {"en": "Add facility", "af": "Voeg fasiliteit by"},
    # --- one facility ---
    "team.heading": {"en": "Team", "af": "Span"},
    "team.edit": {"en": "Edit team", "af": "Wysig span"},
    "team.staff": {"en": "staff", "af": "personeel"},
    "team.rotation_intro": {
        "en": (
            "How Sunday, public-holiday and weekend duty has been shared out "
            "recently."
        ),
        "af": (  # review
            "Hoe Sondag-, openbare-vakansiedag- en naweekdiens onlangs " "versprei is."
        ),
    },
    "holiday.tag": {"en": "PH", "af": "OV"},  # review
    "holiday.tag_title": {"en": "Public holiday", "af": "Openbare vakansiedag"},
    "holiday.panel_title": {
        "en": "Public holidays this week",
        "af": "Openbare vakansiedae hierdie week",  # review
    },
    "holiday.hint": {
        "en": (
            "Paid double, like Sunday, and shared out fairly across the team. "
            "Tap a day to mark it a public holiday, or tap again to undo."
        ),
        "af": (  # review
            "Dubbel betaal, soos Sondag, en regverdig oor die span versprei. "
            "Tik op 'n dag om dit as 'n openbare vakansiedag te merk, of tik "
            "weer om dit te herstel."
        ),
    },
    "holiday.hint_planned": {
        "en": (
            "Shifts already planned stay as they are; everyone's Sunday and "
            "public-holiday totals are recounted."
        ),
        "af": (  # review
            "Skofte wat reeds beplan is, bly soos hulle is; almal se Sondag- en "
            "openbare-vakansiedag-totale word herbereken."
        ),
    },
    "team.rotation.double_pay_line_one": {
        "en": "Sunday and public-holiday hours (1 week on the team): {hours}h",
        "af": (  # review
            "Sondag- en openbare-vakansiedag-ure (1 week in die span): {hours}h"
        ),
    },
    "team.rotation.double_pay_line": {
        "en": "Sunday and public-holiday hours ({weeks} weeks on the team): {hours}h",
        "af": (  # review
            "Sondag- en openbare-vakansiedag-ure ({weeks} weke in die span): {hours}h"
        ),
    },
    "team.rotation.double_pay_behind": {
        "en": (
            "{hours}h behind this team's fair share of Sunday and public-holiday "
            "hours — the next ones go to whoever is furthest behind."
        ),
        "af": (  # review
            "{hours}h agter hierdie span se regverdige deel van Sondag- en "
            "openbare-vakansiedag-ure — die volgende gaan na wie die verste agter is."
        ),
    },
    "team.rotation.weekend_line": {
        "en": "Full weekends off (last 6 months): {n}",
        "af": "Volle naweke af (laaste 6 maande): {n}",  # review
    },
    "team.rotation.weekend_teed_up": {
        "en": (
            "Resting this Friday and Saturday — if the week allows, also off "
            "next Sunday and Monday, completing a full weekend."
        ),
        "af": (  # review
            "Rus hierdie Vrydag en Saterdag — as die week dit toelaat, ook "
            "volgende Sondag en Maandag af, wat 'n volle naweek voltooi."
        ),
    },
    "team.rotation.weekend_overdue": {
        "en": (
            "Hasn't had a full weekend off in {weeks} weeks — most nurses "
            "on this team get one about every {cycle} weeks."
        ),
        "af": (  # review
            "Het nie in {weeks} weke 'n volle naweek af gehad nie — die "
            "meeste verpleegkundiges in hierdie span kry een omtrent elke "
            "{cycle} weke."
        ),
    },
    "team.empty": {
        "en": "No nurses yet.",
        "af": "Nog geen verpleegkundiges nie.",
    },
    "team.select": {"en": "Select", "af": "Kies"},  # review
    "team.select_all": {"en": "Select all", "af": "Kies almal"},  # review
    "team.clear_all": {"en": "Clear all", "af": "Ontkies almal"},  # review
    "team.remove_selected": {
        "en": "Remove selected…",
        "af": "Verwyder gekose…",  # review
    },
    "saved_weeks.heading": {
        "en": "Past weeks",
        "af": "Vorige weke",  # review
    },
    "saved_weeks.empty": {
        "en": "No rosters saved yet.",
        "af": "Nog geen roosters gestoor nie.",
    },
    "saved_weeks.select": {"en": "Select", "af": "Kies"},  # review
    "saved_weeks.select_all": {"en": "Select all", "af": "Kies almal"},  # review
    "saved_weeks.clear_all": {"en": "Clear all", "af": "Ontkies almal"},  # review
    "saved_weeks.delete_selected": {
        "en": "Delete selected…",
        "af": "Skrap gekose…",  # review
    },
    "week.of": {"en": "Week of", "af": "Week van"},
    # --- new facility form ---
    "new_facility.title": {"en": "New facility", "af": "Nuwe fasiliteit"},
    "field.facility_name": {"en": "Facility name", "af": "Fasiliteit se naam"},
    "new_facility.name_hint": {
        "en": "Start typing and pick yours from the list, or enter your own name.",
        "af": "Begin tik en kies joune uit die lys, of voer jou eie naam in.",
    },
    # --- combined vs departmental facility type. All Afrikaans below are
    # first drafts awaiting Primus's review. ---
    "new_facility.kind.legend": {
        "en": "Whose off duty do you write?",
        "af": "Wie se afdiensrooster skryf jy?",  # review
    },
    "new_facility.kind.combined": {
        "en": "One team",
        "af": "Een span",  # review
    },
    "new_facility.kind.combined_hint": {
        "en": "Your own ward or clinic — most people choose this.",
        "af": "Jou eie saal of kliniek — die meeste mense kies dit.",  # review
    },
    "new_facility.kind.departmental": {
        "en": "Several wards",
        "af": "Verskeie sale",  # review
    },
    "new_facility.kind.departmental_hint": {
        "en": (
            "Only if you write the off duty for more than one ward or " "department."
        ),
        "af": (
            "Slegs as jy die afdiensrooster vir meer as een saal of afdeling " "skryf."
        ),  # review
    },
    "field.department_name": {"en": "Department name", "af": "Afdeling se naam"},
    "department_new.title": {"en": "New department", "af": "Nuwe afdeling"},
    "department_new.hint": {
        "en": "e.g. ICU, Male Ward, Maternity, Outpatient.",
        "af": "bv. ICU, Manssaal, Kraamsaal, Buitepasiënt.",
    },
    "action.add_department": {"en": "Add department", "af": "Voeg afdeling by"},
    "action.create_department": {"en": "Create department", "af": "Skep afdeling"},
    "departments.heading": {"en": "Departments", "af": "Afdelings"},
    "departments.lead": {
        "en": "The departments in this facility — each rostered on its own.",
        "af": "Die afdelings in hierdie fasiliteit — elk apart geskeduleer.",
    },
    "departments.empty": {
        "en": "No departments yet",
        "af": "Nog geen afdelings nie",
    },
    "departments.empty_lead": {
        "en": "Add your first department — a ward like ICU or Maternity.",
        "af": "Voeg jou eerste afdeling by — 'n saal soos ICU of Kraamsaal.",
    },
    "error.enter_department_name": {
        "en": "Please enter a department name.",
        "af": "Voer asseblief 'n afdeling se naam in.",
    },
    "new_facility.legal_note": {
        "en": (
            "The legal limits (maximum hours and maximum days in a row) are "
            "fixed by law and can't be changed here."
        ),
        "af": (
            "Die wetlike perke (maksimum ure en maksimum dae agtereenvolgens) "
            "word deur die wet bepaal en kan nie hier verander word nie."  # review
        ),
    },
    "action.create_facility": {"en": "Create facility", "af": "Skep fasiliteit"},
    "error.enter_name": {
        "en": "Please enter a facility name.",
        "af": "Voer asseblief 'n fasiliteit se naam in.",
    },
    "error.later_week_stored": {
        "en": (
            "The week of {latest} is already planned, and weeks are planned in "
            "order so each carries the one before it forward. The next week you "
            "can plan is {next}, so we've switched to it below. To change an "
            "earlier week, delete it — every week after it is deleted with it."
        ),
        "af": (
            "Die week van {latest} is reeds beplan, en weke word in volgorde "
            "beplan sodat elkeen die een daarvoor oordra. Die volgende week wat "
            "jy kan beplan, is {next}, so ons het hieronder daarna oorgeskakel. "
            "Om 'n vroeër week te verander, skrap dit — elke week daarna word "
            "saam geskrap."
        ),  # review
    },
    "error.carry_over_gap": {
        "en": (
            "Rosters are built week by week so each one carries last week's duty "
            "forward — this stops anyone being scheduled past the legal 6 days in "
            "a row. The next week to roster is {week}, so we've switched to it "
            "below. Generate it first, then you can move on to later weeks."
        ),
        "af": (
            "Roosters word week vir week gebou sodat elkeen verlede week se diens "
            "oordra — dit keer dat iemand verby die wetlike 6 dae agtereen "
            "geskeduleer word. Die volgende week om te skeduleer is {week}, so ons "
            "het daarheen oorgeskakel. Skep dit eers, dan kan jy latere weke doen."
        ),
    },
    # --- the facilities list, printing, and the warnings section ---
    "facilities.empty_lead": {
        "en": "Add your facility once; after that, every week is one tap.",
        "af": "Voeg jou fasiliteit een keer by; daarna is elke week een tik.",
    },
    "action.print_share": {
        "en": "Print or save as PDF",
        "af": "Druk of stoor as PDF",  # review
    },
    # The warning lines themselves come from the engine in English (names,
    # hours, and day codes — largely language-neutral); only the frame is
    # translated for now.
    "warnings.heading": {"en": "Worth checking", "af": "Om na te kyk"},
    "warnings.note": {
        "en": "Read these before you sign.",
        "af": "Lees dit voordat jy teken.",  # review
    },
    # --- sign in / sign up (P3) ---
    "auth.login.title": {"en": "Sign in", "af": "Meld aan"},
    "auth.signup.title": {"en": "Create account", "af": "Skep rekening"},
    "auth.signup.lead": {
        "en": "Your account keeps your facilities and rosters private to you.",
        "af": "Jou rekening hou jou fasiliteite en roosters privaat vir jou.",
    },
    "field.email": {"en": "Email", "af": "E-pos"},
    "field.password": {"en": "Password", "af": "Wagwoord"},
    "action.login": {"en": "Sign in", "af": "Meld aan"},
    "action.signup": {"en": "Create account", "af": "Skep rekening"},
    "action.logout": {"en": "Sign out", "af": "Meld af"},
    "auth.continue_google": {
        "en": "Continue with Google",
        "af": "Gaan voort met Google",  # review
    },
    "auth.or": {"en": "or", "af": "of"},
    "auth.no_account": {"en": "New here?", "af": "Nuut hier?"},
    "auth.have_account": {
        "en": "Already have an account?",
        "af": "Het jy reeds 'n rekening?",
    },
    "auth.confirm_email": {
        "en": "Almost done — open the email we sent you to confirm, then sign in.",
        "af": (  # review
            "Amper klaar — maak die e-pos oop wat ons gestuur het om te "
            "bevestig, en meld dan aan."
        ),
    },
    "error.auth.missing_fields": {
        "en": "Please enter your email and password.",
        "af": "Voer asseblief jou e-pos en wagwoord in.",
    },
    "error.auth.bad_credentials": {
        "en": "That email or password is not right. Try again.",
        "af": "Daardie e-pos of wagwoord is nie reg nie. Probeer weer.",
    },
    "error.auth.email_exists": {
        "en": "An account with this email already exists — sign in instead.",
        "af": "'n Rekening met hierdie e-pos bestaan reeds — meld eerder aan.",
    },
    "error.auth.weak_password": {
        "en": "That password is too short — use at least 6 characters.",
        "af": "Daardie wagwoord is te kort — gebruik ten minste 6 karakters.",
    },
    "error.auth.invalid_email": {
        "en": "That doesn't look like an email address.",
        "af": "Dit lyk nie soos 'n e-posadres nie.",
    },
    "error.auth.rate_limited": {
        "en": "Too many tries — wait a minute, then try again.",
        "af": "Te veel probeerslae — wag 'n minuut en probeer weer.",
    },
    "error.auth.unreachable": {
        "en": (
            "Could not reach the sign-in service. Check your connection and " "retry."
        ),
        "af": (
            "Kon nie die aanmelddiens bereik nie. Kontroleer jou verbinding "
            "en probeer weer."
        ),
    },
    "error.auth.failed": {
        "en": "Sign-in didn't work. Try again.",
        "af": "Aanmelding het nie gewerk nie. Probeer weer.",
    },
    "error.auth.oauth_failed": {
        "en": "Google sign-in didn't complete. Please try again.",
        "af": (  # review
            "Google-aanmelding het nie voltooi nie. Probeer asseblief weer."
        ),
    },
    # --- nurse add / edit ---
    "field.name": {"en": "Name", "af": "Naam"},
    "field.enter_name": {
        "en": "Full name, e.g. N. Shikongo…",
        "af": "Volle naam, bv. N. Shikongo…",  # review
    },
    "field.rank": {"en": "Rank", "af": "Rang"},
    "field.midwife": {"en": "Practises midwifery", "af": "Beoefen verloskunde"},
    "field.last_off": {
        "en": "When was {name} last off?",
        "af": "Wanneer was {name} laas af?",  # review
    },
    "error.choose_rank": {
        "en": "Please choose a rank.",
        "af": "Kies asseblief 'n rang.",
    },
    "error.team_empty": {
        "en": "Enter at least one team member's name and rank before saving.",
        "af": "Voer minstens een spanlid se naam en rang in voordat jy stoor.",
    },
    "team_edit.title": {"en": "Edit team", "af": "Wysig span"},
    "team_edit.intro": {
        "en": (
            "Change names, ranks or midwife details, or use a blank row to add staff. "
            "Mark anyone leaving the team for review before saving."
        ),
        "af": (
            "Verander name, range of vroedvroubesonderhede, of gebruik 'n leë ry om "
            "personeel by te voeg. Merk enigiemand wat die span verlaat om dit na te "
            "gaan voordat jy stoor."
        ),
    },
    "team_edit.remove": {
        "en": "Remove from current team",
        "af": "Verwyder uit huidige span",
    },
    "team_edit.review": {"en": "Review changes", "af": "Gaan veranderinge na"},
    "team_edit.confirm_title": {
        "en": "Review team changes",
        "af": "Gaan spanveranderinge na",
    },
    "team_edit.confirm_note": {
        "en": (
            "Check the changes before saving. A new name shows on past weeks "
            "too; removing someone keeps their past weeks as they were. New "
            "nurses are asked when they were last off, on the Last days off "
            "page."
        ),
        "af": (
            "Gaan die veranderinge na voordat jy stoor. 'n Nuwe naam wys ook op "
            "vorige weke; as jy iemand verwyder, bly hul vorige weke soos "
            "hulle was. Nuwe verpleegsters word op die Laaste afdae-bladsy "
            "gevra wanneer hulle laas af was."
        ),  # review
    },
    "team_edit.added_prefix": {"en": "Add:", "af": "Voeg by:"},
    "team_edit.removing_heading": {
        "en": "Will be removed from the current team",
        "af": "Word uit die huidige span verwyder",
    },
    "team_edit.no_rn_left": {
        "en": (
            "These changes leave no Registered Nurse on the team. The roster engine "
            "will refuse to generate a week until an RN is on the team."
        ),
        "af": (
            "Hierdie veranderinge laat geen geregistreerde verpleegkundige in die span "
            "nie. Die rooster-enjin sal weier om 'n week te skep totdat 'n "
            "geregistreerde verpleegkundige deel van die span is."
        ),
    },
    "team_edit.back_to_edit": {"en": "Back to editing", "af": "Terug na wysiging"},
    "team_edit.save": {"en": "Save team changes", "af": "Stoor spanveranderinge"},
    # --- generate flow ---
    "generate.title": {
        "en": "Make the roster",
        "af": "Maak die rooster",  # review
    },
    # v1 scope, said plainly: nothing else on the page says the tool builds the
    # 07:00–19:00 day roster, and an in-charge marking up a night team's week
    # found the capacity banner baffling without it. Night duty is v2.
    "generate.day_scope": {
        "en": ("Day duty only (07:00–19:00). Night duty is not in the app yet."),
        "af": (
            "Slegs dagdiens (07:00–19:00). Nagdiens is nog nie in die app nie."
        ),  # review
    },
    "generate.already_done": {
        "en": "This week is already made. To change it, tap Redo this week.",
        "af": (
            "Hierdie week is reeds gemaak. Om dit te verander, tik Doen hierdie "
            "week oor."
        ),  # review
    },
    # --- carry-over: the last-off chips on the sheet's cards (spec §10) ---
    "carry.longer_ago": {"en": "Longer ago", "af": "Langer gelede"},  # review
    "action.back": {"en": "Back", "af": "Terug"},
    "action.cancel": {"en": "Cancel", "af": "Kanselleer"},
    # --- success confirmations (shown briefly after an action) ---
    "flash.team_saved": {
        "en": (
            "Team saved — {n} on the register. You can change it later with "
            "Edit team."
        ),
        "af": (
            "Span gestoor — {n} op die register. Jy kan dit later met Wysig "
            "span verander."
        ),  # review
    },
    "flash.nurses_added": {
        "en": "Added to the team: {n}.",
        "af": "By die span gevoeg: {n}.",  # review
    },
    "flash.team_updated": {
        "en": "Team updated: {added} added, {updated} changed, {removed} removed.",
        "af": (
            "Span bygewerk: {added} bygevoeg, {updated} verander, "
            "{removed} verwyder."
        ),
    },
    "flash.facility_created": {"en": "Facility created.", "af": "Fasiliteit geskep."},
    "flash.department_created": {"en": "Department created.", "af": "Afdeling geskep."},
    "flash.department_deleted": {
        "en": "Department deleted.",
        "af": "Afdeling geskrap.",
    },
    "flash.facility_deleted": {
        "en": "Facility deleted.",
        "af": "Fasiliteit geskrap.",
    },
    # --- settings ---
    "settings.title": {"en": "Settings", "af": "Instellings"},
    # The team-facts card: read-only, since the floor is fixed law and there is
    # no coverage target (decision 026).
    "settings.team_fact": {
        "en": (
            "Your team of {n} nurses ({rn} RNs) staffs about {s} per shift on "
            "standard 40-hour weeks. A ward needs at least {min} nurses, "
            "including at least 2 RNs."
        ),
        "af": (  # review
            "Jou span van {n} verpleegsters ({rn} GVs) beman ongeveer {s} per "
            "skof op standaard 40-uur weke. 'n Saal benodig minstens {min} "
            "verpleegsters, insluitend minstens 2 GVs."
        ),
    },
    # --- short-staffed mode (decision 027): a standing settings-page
    # declaration, never a default and never a per-week button.
    "month.label": {"en": "Month", "af": "Maand"},  # review
    "month.link": {"en": "Month", "af": "Maand"},  # review
    "month.nav": {"en": "Other months", "af": "Ander maande"},  # review
    "month.empty": {
        "en": "No weeks planned in {month} yet.",
        "af": "Nog geen weke in {month} beplan nie.",  # review
    },
    "month.to_register": {
        "en": "Go to the register",
        "af": "Gaan na die register",  # review
    },
    "month.totals": {"en": "Month totals", "af": "Maandtotale"},  # review
    "month.so_far": {"en": "so far", "af": "tot dusver"},  # review
    "month.legend": {
        "en": "What the codes mean",
        "af": "Wat die kodes beteken",
    },  # review
    "month.weekend_off": {
        "en": "Weekend off (Fri to Mon)",
        "af": "Naweek af (Vry tot Ma)",  # review
    },
    "month.week_of": {"en": "Week of {day}", "af": "Week van {day}"},  # review
    "month.not_planned": {
        "en": "not planned yet",
        "af": "nog nie beplan nie",
    },  # review
    "month.col.hours": {"en": "Hrs", "af": "Ure"},  # review
    "month.col.premium": {"en": "Sun/PH", "af": "Son/VD"},  # review
    "month.col.weekends": {"en": "W/E off", "af": "Nw af"},  # review
    "month.col.hours_full": {
        "en": "Hours this month",
        "af": "Ure hierdie maand",  # review
    },
    "month.col.premium_full": {
        "en": "Hours worked on Sundays and public holidays",
        "af": "Ure gewerk op Sondae en openbare vakansiedae",  # review
    },
    "month.col.weekends_full": {
        "en": "Weekends off this month",
        "af": "Naweke af hierdie maand",  # review
    },
    "month.totals_note": {
        "en": (
            "Totals count only the 1st to the last day of the month. Sun/PH "
            "is hours worked on Sundays and public holidays."
        ),
        "af": (  # review
            "Totale tel slegs die 1ste tot die laaste dag van die maand. "
            "Son/VD is ure gewerk op Sondae en openbare vakansiedae."
        ),
    },
    "month.print": {
        "en": "Print or save as PDF",
        "af": "Druk of stoor as PDF",  # review
    },
    "monthly.nudge": {
        "en": (
            "See the whole month as one roster — each nurse's hours, Sunday "
            "and holiday duty, and weekends off, added up for the month."
        ),
        "af": (  # review
            "Sien die hele maand as een rooster — elke verpleegkundige se "
            "ure, Sondag- en vakansiedagdiens, en naweke af, opgetel vir die "
            "maand."
        ),
    },
    "monthly.turn_on": {"en": "Turn on", "af": "Skakel aan"},  # review
    "monthly.not_now": {"en": "Not now", "af": "Nie nou nie"},  # review
    "monthly_view.title": {
        "en": "Monthly view",
        "af": "Maandaansig",
    },  # review
    "monthly_view.explain": {
        "en": (
            "See the whole month as one roster — each nurse's hours, Sunday "
            "and holiday duty, and weekends off, added up for the month. "
            "Weeks are still planned one at a time."
        ),
        "af": (  # review
            "Sien die hele maand as een rooster — elke verpleegkundige se "
            "ure, Sondag- en vakansiedagdiens, en naweke af, opgetel vir die "
            "maand. Weke word steeds een op 'n slag beplan."
        ),
    },
    "monthly_view.state_on": {
        "en": "Monthly view is on for this facility.",
        "af": "Maandaansig is aan vir hierdie fasiliteit.",  # review
    },
    "monthly_view.turn_on": {
        "en": "Turn on monthly view",
        "af": "Skakel maandaansig aan",  # review
    },
    "monthly_view.turn_off": {
        "en": "Turn off monthly view",
        "af": "Skakel maandaansig af",  # review
    },
    "flash.monthly_view_on": {
        "en": "Monthly view is on.",
        "af": "Maandaansig is aan.",  # review
    },
    "flash.monthly_view_off": {
        "en": "Monthly view is off.",
        "af": "Maandaansig is af.",  # review
    },
    "short_staffed.title": {
        "en": "Short-staffed mode",
        "af": "Onderbeman-modus",
    },  # review
    "short_staffed.nudge": {
        "en": (
            "This team is too small to meet the legal minimum of 3 staff "
            "and a registered nurse on every shift. If your ward truly "
            "runs short-staffed, this mode is for you."
        ),
        "af": (  # review
            "Hierdie span is te klein om die wetlike minimum van 3 "
            "personeel en 'n geregistreerde verpleegkundige op elke skof "
            "te haal. As jou saal werklik onderbeman is, is hierdie modus "
            "vir jou."
        ),
    },
    "short_staffed.explain": {
        "en": (
            "For wards that cannot staff the legal minimums. The roster "
            "generates with as few gaps as legally possible, and every "
            "shift below 3 staff or without a registered nurse is clearly "
            "marked — on screen and on the printed sheet."
        ),
        "af": (  # review
            "Vir sale wat nie die wetlike minimums kan beman nie. Die "
            "rooster genereer met so min gapings as wetlik moontlik, en "
            "elke skof onder 3 personeel of sonder 'n geregistreerde "
            "verpleegkundige word duidelik gemerk — op die skerm en op die "
            "gedrukte blad."
        ),
    },
    "short_staffed.condition": {
        "en": (
            "You must make sure a registered nurse is in indirect "
            "supervision of every marked shift — on call, the matron, or a "
            "senior RN nearby."
        ),
        "af": (  # review
            "Jy moet seker maak 'n geregistreerde verpleegkundige hou "
            "indirekte toesig oor elke gemerkte skof — op bystand, die "
            "matrone, of 'n senior GV naby."
        ),
    },
    "short_staffed.state_on": {
        "en": "Short-staffed mode is ON for this facility.",
        "af": "Onderbeman-modus is AAN vir hierdie fasiliteit.",  # review
    },
    "short_staffed.turn_on": {
        "en": "Turn on short-staffed mode",
        "af": "Skakel onderbeman-modus aan",  # review
    },
    "short_staffed.turn_off": {
        "en": "Turn off short-staffed mode",
        "af": "Skakel onderbeman-modus af",  # review
    },
    "flash.short_staffed_on": {
        "en": (
            "Short-staffed mode is on — every marked shift needs a "
            "registered nurse in indirect supervision."
        ),
        "af": (  # review
            "Onderbeman-modus is aan — elke gemerkte skof benodig 'n "
            "geregistreerde verpleegkundige in indirekte toesig."
        ),
    },
    "flash.short_staffed_off": {
        "en": "Short-staffed mode is off.",
        "af": "Onderbeman-modus is af.",  # review
    },
    "generate.working": {"en": "Generating roster…", "af": "Rooster word geskep…"},
    "generate.working_hint": {
        "en": "This can take up to a minute. Please keep this page open.",
        "af": "Dit kan tot 'n minuut neem. Hou asseblief hierdie bladsy oop.",
    },
    "off.short": {
        "en": "D(r)",
        "af": "D(r)",
    },
    # --- leave types (review: clinical/leave vocabulary) ---
    "leave.prompt": {
        "en": "What kind of day off?",
        "af": "Watter soort afdag?",  # review
    },
    "leave.annual": {"en": "Annual leave", "af": "Jaarlikse verlof"},
    "leave.vacation": {"en": "Vacation", "af": "Vakansie"},
    "leave.sick": {"en": "Sick leave", "af": "Siekverlof"},
    "leave.compassionate": {
        "en": "Compassionate",
        # review: BCEA term may be "gesinsverantwoordelikheidsverlof"
        "af": "Medelye-verlof",
    },
    "leave.workshop": {"en": "Workshop", "af": "Werkswinkel"},
    # The short codes a Leave day shows on the register and the printed sheet
    # (Primus's codes: Ann, Sick, Vac, Comp, Wksp — decision 039).
    "leave.code.annual": {"en": "Ann", "af": "Jaar"},  # review
    "leave.code.vacation": {"en": "Vac", "af": "Vak"},  # review
    "leave.code.sick": {"en": "Sick", "af": "Siek"},  # review
    "leave.code.compassionate": {"en": "Comp", "af": "Med"},  # review
    "leave.code.workshop": {"en": "Wksp", "af": "Wksw"},  # review
    "leave.key_heading": {"en": "Leave codes", "af": "Verlofkodes"},  # review
    "leave.remove": {
        "en": "Clear — works this day",
        "af": "Maak skoon — werk hierdie dag",  # review
    },
    "leave.requested_off": {
        "en": "D(r) — asked for this day off",
        "af": "D(r) — het vir hierdie dag af gevra",  # review
    },
    # --- selecting several days at once on the off-grid ---
    "bulk.select_row": {
        "en": "Select the whole week for {name}",
        "af": "Kies die hele week vir {name}",  # review
    },
    # --- the refusal, rendered on the sheet (spec §5) ---
    "infeasible.short_staffed_hint": {
        "en": (
            "If your facility genuinely runs short-staffed, you can turn on "
            "short-staffed mode — the roster will then generate with every "
            "gap clearly marked:"
        ),
        "af": (  # review
            "As jou fasiliteit werklik onderbeman is, kan jy onderbeman-"
            "modus aanskakel — die rooster genereer dan met elke gaping "
            "duidelik gemerk:"
        ),
    },
    # --- refusal reasons (engine reason_key -> nurse-facing copy) ---
    # EN mirrors the engine's own reason for the same key (the engine string is
    # the fallback, so the pair must tell the same story); AF is a draft for
    # owner review like the rest of this file. {day} is pre-formatted by
    # infeasible_reason(); solo_collision has no entry on purpose — its story
    # is composed clause-by-clause in the engine and falls back to English.
    "infeasible.reason.team_too_small": {
        "en": (
            "A ward legally needs at least {floor} staff on every shift, "
            "morning and afternoon — that takes a team of at least {min_team} "
            "nurses on standard weeks. This unit has {team_size}. "
            "Understaffing is an HR problem the roster cannot absorb: "
            "escalate to your matron."
        ),
        "af": (  # review
            "'n Saal benodig regtens minstens {floor} personeellede op elke "
            "skof, oggend en middag — dit verg 'n span van minstens "
            "{min_team} verpleegkundiges in standaardweke. Hierdie eenheid "
            "het {team_size}. Onderbemanning is 'n MH-probleem wat die "
            "rooster nie kan opvang nie: eskaleer na jou matrone."
        ),
    },
    "infeasible.reason.too_few_rns": {
        "en": (
            "Every shift legally needs a Registered Nurse, morning and "
            "afternoon — covering all 14 shift-blocks takes at least 2 RNs. "
            "This team has {rn_count}."
        ),
        "af": (  # review
            "Elke skof benodig regtens 'n Geregistreerde Verpleegkundige "
            "(RN), oggend en middag — om al 14 skofblokke te dek verg "
            "minstens 2 RN's. Hierdie span het {rn_count}."
        ),
    },
    "infeasible.reason.rn_supply_short": {
        "en": (
            "After this week's leave, the RNs can cover only {rn_supply} of "
            "the 14 shift-blocks that each need a Registered Nurse. The week "
            "cannot be staffed legally without another RN."
        ),
        "af": (  # review
            "Ná hierdie week se verlof kan die RN's slegs {rn_supply} van "
            "die 14 skofblokke dek wat elk 'n Geregistreerde Verpleegkundige "
            "benodig. Die week kan nie wettig beman word sonder nog 'n RN nie."
        ),
    },
    "infeasible.reason.supply_short": {
        "en": (
            "Too much leave this week: the team can staff {supply} of the "
            "{required} shift-slots the legal minimum of {floor} per shift "
            "requires. Escalate: borrow staff or refer."
        ),
        "af": (  # review
            "Te veel verlof hierdie week: die span kan {supply} van die "
            "{required} skofplekke beman wat die wetlike minimum van {floor} "
            "per skof vereis. Eskaleer: leen personeel of verwys."
        ),
    },
    "infeasible.reason.no_rn_on_team": {
        "en": (
            "Even in short-staffed mode, the roster needs at least one "
            "Registered Nurse on the team — an all-EN ward cannot be "
            "rostered. Escalate to your matron."
        ),
        "af": (  # review
            "Selfs in onderbeman-modus benodig die rooster minstens een "
            "geregistreerde verpleegkundige in die span — 'n saal met net "
            "ingeskrewe verpleegkundiges kan nie geroosterd word nie. "
            "Verwys na jou matrone."
        ),
    },
    "infeasible.reason.supply_short_declared": {
        "en": (
            "Even at one nurse per shift, the team can staff only {supply} "
            "of the 14 half-day blocks in a week. The ward cannot open "
            "every day: escalate."
        ),
        "af": (  # review
            "Selfs met een verpleegkundige per skof kan die span net "
            "{supply} van die 14 halfdag-blokke in 'n week beman. Die saal "
            "kan nie elke dag oopmaak nie: eskaleer."
        ),
    },
    "infeasible.reason.no_rn_on_day": {
        "en": (
            "No Registered Nurse can work on {day}, and every shift needs at "
            "least one by law. Check Registered Nurses' leave and requested "
            "days off for this day."
        ),
        "af": (  # review
            "Geen Geregistreerde Verpleegkundige kan op {day} werk nie, en "
            "elke skof benodig regtens minstens een. Kontroleer Geregistreerde "
            "Verpleegkundiges se verlof en aangevraagde afdae vir hierdie dag."
        ),
    },
    "infeasible.reason.no_rn_on_day_carry": {
        "en": (
            "No Registered Nurse can work on {day}: {nurses} came into this "
            "week having already worked 6 days in a row, and the law (at most 6 "
            "days in a row — everyone is owed 36 unbroken hours of rest each "
            "week) makes them rest first. If that is wrong, change their answer "
            "on the Last days off page, or redo last week if they were on it. "
            "If it is right, this day needs a Registered Nurse from elsewhere."
        ),
        "af": (
            "Geen Geregistreerde Verpleegkundige kan op {day} werk nie: "
            "{nurses} het hierdie week begin nadat hulle reeds 6 dae aaneen "
            "gewerk het, en die wet (hoogstens 6 dae aaneen — elkeen kom 36 "
            "aaneenlopende uur rus per week toe) dwing hulle om eers te rus. As "
            "dit verkeerd is, verander hul antwoord op die Laaste afdae-bladsy, "
            "of doen verlede week oor as hulle daarop was. As dit reg is, "
            "benodig hierdie dag 'n Geregistreerde Verpleegkundige van elders."
        ),  # review
    },
    "infeasible.reason.floor_short_on_day": {
        "en": (
            "Only {available} nurse(s) can work on {day}, but every shift "
            "legally needs at least {floor}. Check leave and requested days "
            "off for this day."
        ),
        "af": (  # review
            "Slegs {available} verpleegkundige(s) kan op {day} werk, maar "
            "elke skof benodig regtens minstens {floor}. Kontroleer verlof "
            "en aangevraagde afdae vir hierdie dag."
        ),
    },
    "infeasible.reason.floor_short_on_day_carry": {
        "en": (
            "Only {available} nurse(s) can work on {day}, but every shift "
            "legally needs at least {floor}: {nurses} came into this week "
            "having already worked 6 days in a row and must legally rest first. "
            "If that is wrong, change their answer on the Last days off page, "
            "or redo last week if they were on it."
        ),
        "af": (
            "Slegs {available} verpleegkundige(s) kan op {day} werk, maar elke "
            "skof benodig regtens minstens {floor}: {nurses} het hierdie week "
            "begin nadat hulle reeds 6 dae aaneen gewerk het en moet regtens "
            "eers rus. As dit verkeerd is, verander hul antwoord op die Laaste "
            "afdae-bladsy, of doen verlede week oor as hulle daarop was."
        ),  # review
    },
    "infeasible.reason.generic": {
        "en": (
            "No legal arrangement exists for this week, even though the team's "
            "numbers add up. This usually means several nurses' runs of days "
            "worked, requested days off and leave collide with the rest rules "
            "(at most 6 days in a row; rest days together; no back-to-back full "
            "days). Check the Last days off answers, move a requested day "
            "off, or escalate to borrow staff."
        ),
        "af": (
            "Geen wettige indeling bestaan vir hierdie week nie, al klop die "
            "span se getalle. Dit beteken gewoonlik dat verskeie "
            "verpleegkundiges se reekse werkdae, aangevraagde afdae en verlof "
            "bots met die rusreëls (hoogstens 6 dae aaneen; rusdae bymekaar; "
            "geen opeenvolgende voldae nie). Kontroleer die Laaste "
            "afdae-antwoorde, skuif 'n aangevraagde afdag, of eskaleer om "
            "personeel te leen."
        ),  # review
    },
    # --- the sheet: the off-duty register as the interface (decision 005) ---
    "sheet.title": {"en": "Off Duty Register", "af": "Afdiensregister"},  # review
    "sheet.institution": {"en": "Institution", "af": "Instelling"},  # review
    "sheet.branch": {"en": "Branch", "af": "Tak"},  # review
    "sheet.week_ending": {"en": "Week ending", "af": "Week eindig"},  # review
    "col.name_and_rank": {"en": "Name and Rank", "af": "Naam en Rang"},  # review
    "sheet.add_staff": {
        "en": "Save team",
        "af": "Stoor span",  # review
    },
    "sheet.team_entry_instruction": {
        "en": (
            "Type each nurse's name and tap the rank. A new line opens as you "
            "type. You can change the team later."
        ),
        "af": (
            "Tik elke verpleegster se naam en tik die rang. 'n Nuwe reël "
            "verskyn soos jy tik. Jy kan die span later verander."
        ),  # review
    },
    "sheet.team_entry_title": {
        "en": "Who works on your ward?",
        "af": "Wie werk in jou saal?",  # review
    },
    "sheet.slide_hint": {
        "en": "Slide along a nurse's row to mark several days at once.",
        # review
        "af": (
            "Skuif langs 'n verpleegkundige se ry om 'n paar dae op een slag "
            "te merk."
        ),
    },
    "warn.assumed_fresh": {
        "en": (
            "Not answered yet: {names}. The roster treats them as off on "
            "Saturday — answer for them on the Last days off page."
        ),
        "af": (
            "Nog nie beantwoord nie: {names}. Die rooster neem aan hulle was "
            "Saterdag af — beantwoord vir hulle op die Laaste afdae-bladsy."
        ),  # review
    },
    "carry.of": {"en": "of", "af": "van"},  # review
    # --- the last-off page and the first-setup steps (spec §5) ---
    "carry.new_or_leave": {
        "en": "New here, or on leave",
        "af": "Nuut hier, of met verlof",  # review
    },
    "carry.back_link": {"en": "‹ Back", "af": "‹ Terug"},  # review
    "carry.save": {
        "en": "Save and continue",
        "af": "Stoor en gaan voort",  # review
    },
    "step.team": {
        "en": "Step 1 of 3 · Your team",
        "af": "Stap 1 van 3 · Jou span",  # review
    },
    "step.last_off": {
        "en": "Step 2 of 3 · Last days off",
        "af": "Stap 2 van 3 · Laaste afdae",  # review
    },
    "step.next_week": {
        "en": "Step 3 of 3 · Next week",
        "af": "Stap 3 van 3 · Volgende week",  # review
    },
    "last_off.title": {"en": "Last days off", "af": "Laaste afdae"},  # review
    "last_off.before_first": {
        "en": "Before your first roster",
        "af": "Voor jou eerste rooster",  # review
    },
    "last_off.up_to": {
        "en": "Up to Saturday {date}",
        "af": "Tot Saterdag {date}",  # review
    },
    "sheet.planning_heading": {
        "en": "Next week · {range} — tap a day if someone must be off.",
        "af": "Volgende week · {range} — tik 'n dag as iemand af moet wees.",  # review
    },
    "flash.last_off_saved": {
        "en": "Saved. Now mark next week's days off and leave.",
        "af": "Gestoor. Merk nou volgende week se afdae en verlof.",  # review
    },
    "sheet.say_more_needed": {
        "en": (
            "Add {n} more — every shift needs {floor} on duty, and the SRN is "
            "not counted."
        ),
        "af": (
            "Voeg nog {n} by — elke skof het {floor} aan diens nodig, en die "
            "SRN tel nie."
        ),  # review
    },
    "sheet.say_generate": {
        "en": (
            "Tap a day to mark who asked for it off, then make the roster for "
            "the week ending {date}."
        ),
        "af": (
            "Tik 'n dag om te merk wie daarvoor af gevra het, en maak dan die "
            "rooster vir die week wat eindig op {date}."
        ),  # review
    },
    "sheet.say_share": {
        "en": ("Ready. Read the notes below, then print it for the matron to sign."),
        "af": (
            "Gereed. Lees die notas hieronder en druk dit dan vir die matrone "
            "om te teken."
        ),  # review
    },
    "sheet.say_type_names": {
        "en": "Type each name and tap the rank.",
        "af": "Tik elke naam en tik die rang.",  # review
    },
    "sheet.redo_week": {
        "en": "Redo this week",
        "af": "Doen hierdie week oor",  # review
    },
    "sheet.add_nurse": {
        "en": "Add a nurse",
        "af": "Voeg 'n verpleegster by",  # review
    },
    "sheet.save_new_nurses": {
        "en": "Save new nurses",
        "af": "Stoor nuwe verpleegsters",  # review
    },
    "sheet.say_save_new_first": {
        "en": "Save the new nurses first, then make the roster.",
        "af": "Stoor eers die nuwe verpleegsters, en maak dan die rooster.",  # review
    },
    "sheet.prev_week": {
        "en": "Previous week",
        "af": "Vorige week",  # review
    },
    "sheet.next_week": {
        "en": "Next week",
        "af": "Volgende week",  # review
    },
    "sheet.week_nav": {
        "en": "Change week",
        "af": "Verander week",  # review
    },
    "sheet.change_answers": {
        "en": "Change the Last days off answers",
        "af": "Verander die Laaste afdae-antwoorde",  # review
    },
    "sheet.cell_not_marked": {
        "en": "not marked",
        "af": "nie gemerk nie",  # review
    },
    "col.hrs": {"en": "Hrs", "af": "Ure"},
    "hours.office": {"en": "office", "af": "kantoor"},
    # --- shift tags + descriptions (web/display.py keys these) ---
    "shift.am.label": {"en": "AM", "af": "VM"},
    "shift.am.title": {
        "en": "Morning shift (07:00–13:00)",
        "af": "Oggendskof (07:00–13:00)",
    },
    "shift.pm.label": {"en": "PM", "af": "NM"},
    "shift.pm.title": {
        "en": "Afternoon shift (13:00–19:00)",
        "af": "Middagskof (13:00–19:00)",
    },
    "shift.full.label": {
        "en": "7-7",
        "af": "7-7",
    },
    "shift.full.title": {"en": "Full day (07:00–19:00)", "af": "Voldag (07:00–19:00)"},
    "shift.office.label": {"en": "4–7", "af": "4–7"},
    "shift.office.title": {
        "en": "Office hours (07:00–16:00)",
        "af": "Kantoorure (07:00–16:00)",
    },
    "shift.rest.label": {
        "en": "D",
        "af": "D",
    },
    "shift.rest.title": {"en": "Rest day", "af": "Rusdag"},
    "shift.rest_req.label": {
        "en": "D(r)",
        "af": "D(r)",
    },
    "shift.rest_req.title": {"en": "Requested rest day", "af": "Versoekte rusdag"},
    "shift.leave.label": {"en": "Leave", "af": "Verlof"},
    "shift.leave.title": {"en": "On leave", "af": "Met verlof"},
    # --- offline (PWA) ---
    "offline.title": {"en": "You're offline", "af": "Jy is vanlyn"},
    "offline.body": {
        "en": (
            "This app needs an internet connection to build or open rosters — the "
            "schedule is worked out on the server."
        ),
        "af": (
            "Hierdie program benodig 'n internetverbinding om roosters te skep of "
            "oop te maak — die rooster word op die bediener uitgewerk."
        ),
    },
    "offline.reconnect": {
        "en": "Reconnect, then try again.",
        "af": "Herverbind, en probeer dan weer.",
    },
    "action.try_again": {"en": "Try again", "af": "Probeer weer"},
    # --- friendly error pages (P6, §7/§11: plain language, never a stack trace) ---
    "error.page.home": {"en": "Go home", "af": "Gaan tuis"},
    "error.page.reference": {
        "en": "Reference:",
        "af": "Verwysing:",  # review
    },
    # 404 — a page/roster/facility that isn't there.
    "error.page.not_found": {
        "en": "We couldn't find that page. It may have been moved or removed.",
        "af": (  # review
            "Ons kon nie daardie bladsy vind nie. Dit is dalk geskuif of verwyder."
        ),
    },
    "error.page.not_found.title": {
        "en": "Page not found",
        "af": "Bladsy nie gevind nie",  # review
    },
    # 403 — signed in, but not allowed to see this (e.g. another owner's data).
    "error.page.forbidden": {
        "en": "You don't have permission to view this. It isn't yours to open.",
        "af": (  # review
            "Jy het nie toestemming om dit te sien nie. Dit is nie joune om oop "
            "te maak nie."
        ),
    },
    "error.page.forbidden.title": {
        "en": "Not allowed",
        "af": "Nie toegelaat nie",  # review
    },
    # 500 / uncaught — reassure: their data is safe, just try again.
    "error.page.server": {
        "en": (
            "Something went wrong on our side — not on yours. Your team and saved "
            "weeks are safe. Please try again in a moment."
        ),
        "af": (  # review
            "Iets het aan ons kant verkeerd geloop — nie aan joune nie. Jou span "
            "en gestoorde weke is veilig. Probeer asseblief weer oor 'n oomblik."
        ),
    },
    "error.page.server.title": {
        "en": "Something went wrong",
        "af": "Iets het verkeerd geloop",  # review
    },
    # --- legal pages + footer (checklist §6/§14) ---
    "footer.privacy": {"en": "Privacy", "af": "Privaatheid"},
    "footer.terms": {"en": "Terms", "af": "Bepalings"},
    "privacy.title": {"en": "Privacy Policy", "af": "Privaatheidsbeleid"},
    "terms.title": {"en": "Terms of Service", "af": "Diensbepalings"},
    # --- account data rights: export + delete (checklist §6/§13) ---
    "account.heading": {"en": "Your account", "af": "Jou rekening"},
    "account.export.title": {"en": "Download your data", "af": "Laai jou data af"},
    "account.export.note": {
        "en": (
            "Download everything stored under your account — your facilities, "
            "teams and saved rosters — as a single file."
        ),
        "af": (
            "Laai alles af wat onder jou rekening gestoor is — jou fasiliteite, "
            "spanne en gestoorde roosters — as een lêer."
        ),
    },
    "account.export.action": {"en": "Download my data", "af": "Laai my data af"},
    "account.delete.title": {"en": "Delete your account", "af": "Skrap jou rekening"},
    "account.delete.note": {
        "en": (
            "Permanently delete your account and all of your data. This cannot be "
            "undone."
        ),
        "af": (
            "Skrap jou rekening en al jou data permanent. Dit kan nie ongedaan "
            "gemaak word nie."
        ),
    },
    "account.delete.action": {"en": "Delete my account", "af": "Skrap my rekening"},
    "account.signout.title": {"en": "Sign out", "af": "Meld af"},
    "account.signout.note": {
        "en": "Sign out of your account on this device.",
        "af": "Meld af van jou rekening op hierdie toestel.",
    },
    # --- delete ONE facility (team + saved weeks) — distinct from account delete ---
    "facility_delete.title": {
        "en": "Delete this facility",
        "af": "Skrap hierdie fasiliteit",
    },
    "facility_delete.action": {
        "en": "Delete this facility",
        "af": "Skrap hierdie fasiliteit",
    },
    "facility_delete.note": {
        "en": (
            "Permanently delete this facility, its team and every saved roster. "
            "This affects only this facility and cannot be undone."
        ),
        "af": (
            "Skrap hierdie fasiliteit, sy span en elke gestoorde rooster permanent. "
            "Dit raak net hierdie fasiliteit en kan nie ongedaan gemaak word nie."
        ),
    },
    "facility_delete.warning": {
        "en": (
            "This permanently deletes this facility and everything stored under it — "
            "its whole team and every saved roster. It cannot be undone. Your other "
            "facilities are not affected."
        ),
        "af": (
            "Dit skrap hierdie fasiliteit permanent en alles wat daaronder gestoor "
            "is — sy hele span en elke gestoorde rooster. Dit kan nie ongedaan "
            "gemaak word nie. Jou ander fasiliteite word nie geraak nie."
        ),
    },
    "facility_delete.confirm_prompt": {
        "en": "To confirm, type this facility's name below:",
        "af": "Om te bevestig, tik hierdie fasiliteit se naam hieronder:",
    },
    "facility_delete.confirm_button": {
        "en": "Permanently delete this facility",
        "af": "Skrap hierdie fasiliteit permanent",
    },
    "error.facility_delete.mismatch": {
        "en": "That doesn't match the facility name — nothing was deleted.",
        "af": (
            "Dit stem nie ooreen met die fasiliteit se naam nie — niks is geskrap "
            "nie."
        ),
    },
    # --- delete ONE department of a departmental facility (its team + saved weeks) ---
    # AF values are first drafts — flag for review.
    "department_delete.title": {
        "en": "Delete this department",
        "af": "Skrap hierdie afdeling",
    },
    "department_delete.action": {
        "en": "Delete this department",
        "af": "Skrap hierdie afdeling",
    },
    "department_delete.note": {
        "en": (
            "Permanently delete this department, its team and every saved roster. "
            "The rest of the facility is not affected and this cannot be undone."
        ),
        "af": (
            "Skrap hierdie afdeling, sy span en elke gestoorde rooster permanent. "
            "Die res van die fasiliteit word nie geraak nie en dit kan nie ongedaan "
            "gemaak word nie."
        ),
    },
    "department_delete.warning": {
        "en": (
            "This permanently deletes this department and everything stored under "
            "it — its whole team and every saved roster. It cannot be undone. The "
            "facility's other departments are not affected."
        ),
        "af": (
            "Dit skrap hierdie afdeling permanent en alles wat daaronder gestoor "
            "is — sy hele span en elke gestoorde rooster. Dit kan nie ongedaan "
            "gemaak word nie. Die fasiliteit se ander afdelings word nie geraak nie."
        ),
    },
    "department_delete.confirm_prompt": {
        "en": "To confirm, type this department's name below:",
        "af": "Om te bevestig, tik hierdie afdeling se naam hieronder:",
    },
    "department_delete.confirm_button": {
        "en": "Permanently delete this department",
        "af": "Skrap hierdie afdeling permanent",
    },
    "error.department_delete.mismatch": {
        "en": "That doesn't match the department name — nothing was deleted.",
        "af": (
            "Dit stem nie ooreen met die afdeling se naam nie — niks is geskrap " "nie."
        ),
    },
    # --- delete one saved week (redo a roster) ---
    "week_delete.title": {
        "en": "Delete this week",
        "af": "Skrap hierdie week",
    },
    "week_delete.warning": {
        "en": (
            "This removes the saved roster for this week so you can generate it "
            "again. This cannot be undone."
        ),
        "af": (
            "Dit verwyder die gestoorde rooster vir hierdie week sodat jy dit "
            "weer kan skep. Dit kan nie ontdoen word nie."
        ),
    },
    "week_delete.seam_note": {
        "en": (
            "Weeks are planned in order, each carrying the week before it forward "
            "— that is what stops anyone working past the legal 6 days in a row. "
            "So deleting a week also deletes every week after it: they were "
            "planned from this one. When you regenerate, the tool uses the week "
            "before it for carry-over — or, if this was your first week, the "
            "answers from your team setup."
        ),
        "af": (
            "Weke word in volgorde beplan, elkeen dra die week daarvoor oor — dit "
            "keer dat iemand verby die wetlike 6 dae agtereen werk. Om 'n week te "
            "skrap, skrap dus ook elke week daarna: hulle is uit hierdie een "
            "beplan. Wanneer jy weer skep, gebruik die instrument die week "
            "daarvoor vir oordrag — of, as dit jou eerste week was, die antwoorde "
            "van jou spanopstelling."
        ),  # review
    },
    "week_redo.title": {
        "en": "Redo this week",
        "af": "Doen hierdie week oor",  # review
    },
    "week_redo.explain": {
        "en": (
            "This clears the roster for this week. The days off and leave you "
            "marked come back on the register, so you can change them and make "
            "the roster again."
        ),
        "af": (
            "Dit maak die rooster vir hierdie week skoon. Die afdae en verlof "
            "wat jy gemerk het, kom terug op die register, sodat jy dit kan "
            "verander en die rooster weer kan maak."
        ),  # review
    },
    "week_redo.confirm_button": {
        "en": "Clear and redo",
        "af": "Maak skoon en doen oor",  # review
    },
    "week_delete.also_deleted": {
        "en": "These later weeks will be deleted too:",
        "af": "Hierdie latere weke sal ook geskrap word:",  # review
    },
    "week_delete.confirm_button": {
        "en": "Delete this week's roster",
        "af": "Skrap hierdie week se rooster",
    },
    "flash.week_deleted": {
        "en": "Week deleted. You can generate it again whenever you're ready.",
        "af": "Week geskrap. Jy kan dit weer skep wanneer jy gereed is.",
    },
    "flash.roster_made": {
        "en": "Roster made — week ending {date}.",
        "af": "Rooster gemaak — week eindig op {date}.",  # review
    },
    "flash.week_redo": {
        "en": ("Cleared. Change the days off below, then make the roster again."),
        "af": (
            "Skoongemaak. Verander die afdae hieronder en maak dan die rooster " "weer."
        ),  # review
    },
    # --- bulk-delete saved weeks (selection mode on the weeks list) ---
    "weeks_delete.title": {
        "en": "Delete selected weeks",
        "af": "Skrap gekose weke",  # review
    },
    "weeks_delete.warning": {
        "en": (
            "This removes the saved rosters for the weeks below so you can "
            "generate them again. This cannot be undone."
        ),
        "af": (
            "Dit verwyder die gestoorde roosters vir die weke hieronder sodat "
            "jy hulle weer kan skep. Dit kan nie ontdoen word nie."
        ),  # review
    },
    "weeks_delete.seam_note": {
        "en": (
            "Weeks are planned in order, each carrying the week before it "
            "forward. So every week after the earliest one you picked is deleted "
            "too — they were planned from it. When you regenerate, each week "
            "uses the week before it for carry-over."
        ),
        "af": (
            "Weke word in volgorde beplan, elkeen dra die week daarvoor oor. Elke "
            "week ná die vroegste een wat jy gekies het, word dus ook geskrap — "
            "hulle is daaruit beplan. Wanneer jy weer skep, gebruik elke week die "
            "week daarvoor vir oordrag."
        ),  # review
    },
    "weeks_delete.added_marker": {
        "en": "comes after a week you picked",
        "af": "kom ná 'n week wat jy gekies het",  # review
    },
    "weeks_delete.confirm_button_one": {
        "en": "Delete 1 week",
        "af": "Skrap 1 week",  # review
    },
    "weeks_delete.confirm_button": {
        "en": "Delete {n} weeks",
        "af": "Skrap {n} weke",  # review
    },
    # --- bulk remove staff (selection mode on the team page) ---
    "team_delete.title": {
        "en": "Remove selected staff",
        "af": "Verwyder gekose personeel",  # review
    },
    "team_delete.warning": {
        "en": (
            "This removes the people below from your team. This cannot be "
            "undone — you would have to add them again."
        ),
        "af": (
            "Dit verwyder die mense hieronder uit jou span. Dit kan nie "
            "ontdoen word nie — jy sal hulle weer moet byvoeg."
        ),  # review
    },
    "team_delete.rosters_note": {
        "en": (
            "Rosters you have already generated keep their names, so past "
            "weeks stay an accurate record of who worked."
        ),
        "af": (
            "Roosters wat jy reeds geskep het behou hul name, so vorige weke "
            "bly 'n akkurate rekord van wie gewerk het."
        ),  # review
    },
    "team_delete.carry_note": {
        "en": (
            "Removing someone clears the carry-over they were set up with. "
            "Once you have generated weeks, the days-in-a-row count is matched "
            "by name — so if you add them back, use exactly the same spelling, "
            "or it starts at zero. To correct a name, edit it instead of "
            "removing the nurse and adding them again."
        ),
        "af": (
            "Om iemand te verwyder wis die oordrag waarmee hulle opgestel is. "
            "Sodra jy weke geskep het, word die telling van dae "
            "agtereenvolgens volgens naam gepas — as jy hulle dus terugvoeg, "
            "gebruik presies dieselfde spelling, anders begin dit by nul. Om "
            "'n naam reg te stel, wysig dit eerder as om die verpleegster te "
            "verwyder en weer by te voeg."
        ),  # review
    },
    "team_delete.no_rn_left": {
        "en": (
            "This leaves no Registered Nurse on the team. A week cannot be "
            "generated without at least one — the senior in-charge (SRN) does "
            "not count, because the SRN works office hours outside the floor."
        ),
        "af": (
            "Dit laat geen Geregistreerde Verpleegkundige in die span nie. 'n "
            "Week kan nie geskep word sonder ten minste een nie — die senior "
            "in bevel (SRN) tel nie, want die SRN werk kantoorure buite die "
            "vloer."
        ),  # review
    },
    "team_delete.confirm_button_one": {
        "en": "Remove 1 person",
        "af": "Verwyder 1 persoon",  # review
    },
    "team_delete.confirm_button": {
        "en": "Remove {n} people",
        "af": "Verwyder {n} mense",  # review
    },
    "flash.nurses_removed_one": {
        "en": "1 person removed from the team.",
        "af": "1 persoon uit die span verwyder.",  # review
    },
    "flash.nurses_removed": {
        "en": "{n} people removed from the team.",
        "af": "{n} mense uit die span verwyder.",  # review
    },
    "flash.no_nurses_selected": {
        "en": "Nobody was selected.",
        "af": "Niemand is gekies nie.",  # review
    },
    "flash.weeks_deleted_one": {
        "en": "1 week deleted. You can generate it again whenever you're ready.",
        "af": "1 week geskrap. Jy kan dit weer skep wanneer jy gereed is.",  # review
    },
    "flash.weeks_deleted": {
        "en": (
            "{n} weeks deleted. You can generate them again whenever " "you're ready."
        ),
        "af": (
            "{n} weke geskrap. Jy kan hulle weer skep wanneer jy gereed is."
        ),  # review
    },
    "flash.no_weeks_selected": {
        "en": "No weeks selected.",
        "af": "Geen weke gekies nie.",  # review
    },
    "delete.title": {"en": "Delete your account", "af": "Skrap jou rekening"},
    "delete.warning": {
        "en": (
            "This permanently deletes your account and everything stored under it — "
            "all your facilities, teams and saved rosters. It cannot be undone."
        ),
        "af": (
            "Dit skrap jou rekening permanent en alles wat daaronder gestoor is — "
            "al jou fasiliteite, spanne en gestoorde roosters. Dit kan nie ongedaan "
            "gemaak word nie."
        ),
    },
    "delete.confirm_prompt": {
        "en": "To confirm, type your account email below:",
        "af": "Om te bevestig, tik jou rekening se e-pos hieronder:",
    },
    "delete.confirm_button": {
        "en": "Permanently delete my account",
        "af": "Skrap my rekening permanent",
    },
    "error.delete.confirm_mismatch": {
        "en": "That doesn't match your account email — nothing was deleted.",
        "af": (
            "Dit stem nie ooreen met jou rekening se e-pos nie — niks is geskrap "
            "nie."
        ),
    },
    "error.delete.failed": {
        "en": (
            "Your data was removed but the account couldn't be fully deleted just "
            "now. Please try again."
        ),
        "af": (
            "Jou data is verwyder, maar die rekening kon nie nou ten volle geskrap "
            "word nie. Probeer asseblief weer."
        ),
    },
    "error.auth.delete_failed": {
        "en": "Could not delete the account. Please try again.",
        "af": "Kon nie die rekening skrap nie. Probeer asseblief weer.",
    },
    "deleted.title": {"en": "Account deleted", "af": "Rekening geskrap"},
    "deleted.body": {
        "en": "Your account and all of your data have been deleted.",
        "af": "Jou rekening en al jou data is geskrap.",
    },
    "deleted.home": {"en": "Back to home", "af": "Terug na tuis"},
    # --- public deletion-info page (checklist §13) ---
    "delete_info.title": {
        "en": "How to delete your account",
        "af": "Hoe om jou rekening te skrap",
    },
    "delete_info.what_deleted_title": {
        "en": "What is deleted",
        "af": "Wat geskrap word",
    },
    "delete_info.what_deleted_body": {
        "en": (
            "Everything: your sign-in account, your facilities, your teams (nurse "
            "names, ranks and midwife flags) and every roster you have saved."
        ),
        "af": (
            "Alles: jou aanmeldrekening, jou fasiliteite, jou spanne "
            "(verpleegkundiges se name, range en vroedvrou-vlae) en elke rooster "
            "wat jy gestoor het."
        ),
    },
    "delete_info.retained_title": {
        "en": "What is kept",
        "af": "Wat behou word",
    },
    "delete_info.retained_body": {
        "en": (
            "Nothing tied to you is kept after deletion. Routine server logs may "
            "hold a short-lived technical record (no roster data) for security, "
            "and are rotated automatically."
        ),
        "af": (
            "Niks wat aan jou gekoppel is, word na skrapping behou nie. Roetine- "
            "bedienerlogs kan 'n kortstondige tegniese rekord hou (geen "
            "roosterdata nie) vir sekuriteit, en word outomaties uitgevee."
        ),
    },
    "delete_info.how_long_title": {
        "en": "How long it takes",
        "af": "Hoe lank dit neem",
    },
    "delete_info.how_long_body": {
        "en": "Deletion happens immediately when you confirm it.",
        "af": "Skrapping gebeur dadelik wanneer jy dit bevestig.",
    },
    "delete_info.how_to_title": {
        "en": "How to start",
        "af": "Hoe om te begin",
    },
    "delete_info.how_to_body": {
        "en": (
            "Sign in, open your account settings, and choose Delete your account. "
            "You will be asked to confirm before anything is removed."
        ),
        "af": (
            "Meld aan, maak jou rekeninginstellings oop en kies Skrap jou rekening. "
            "Jy sal gevra word om te bevestig voordat iets verwyder word."
        ),
    },
    "delete_info.cta": {"en": "Sign in to delete", "af": "Meld aan om te skrap"},
}


def normalise_lang(lang: str | None) -> str:
    """Return ``lang`` if it is a supported code, else the default (English)."""
    return lang if lang in LANGUAGES else DEFAULT_LANG


def translate(key: str, lang: str) -> str:
    """Look up ``key`` in ``lang``, falling back to English, then to the key itself.

    Returning the key (never a blank) makes a missing translation visible rather
    than silently rendering nothing.
    """
    entry = _CATALOG.get(key)
    if entry is None:
        return key
    return entry.get(lang) or entry.get(DEFAULT_LANG) or key


def day_names(lang: str) -> tuple[str, ...]:
    """The seven short day names (Sun–Sat) for a language, English as fallback."""
    return _DAY_NAMES.get(lang, _DAY_NAMES[DEFAULT_LANG])


def format_day(date: datetime.date, lang: str) -> str:
    """A date with its day name in the reader's language.

    Month abbreviations stay English strftime for now — that is the app-wide
    date convention (every template's strftime); localising months is a
    separate, whole-app decision.
    """
    # weekday() is Monday-first; the roster grid (and _DAY_NAMES) is Sun-first.
    day_name = day_names(lang)[(date.weekday() + 1) % 7]
    return f"{day_name} {date.strftime('%d %b %Y')}"


def infeasible_reason(result: "InfeasibleResult", lang: str) -> str:
    """The refusal reason in the reader's language, engine English as fallback.

    The engine composes ``reason`` in English only (it is UI-agnostic); this
    re-renders known ``reason_key``s from the catalog. Any gap — a key without
    an entry (solo_collision, by design), or a params mismatch — falls back to
    the engine string, so the nurse always gets a reason (checklist §7: no
    operation fails silently).
    """
    entry = _CATALOG.get(f"infeasible.reason.{result.reason_key}")
    template = (entry.get(lang) or entry.get(DEFAULT_LANG)) if entry else None
    if template is None:
        return result.reason
    params = dict(result.reason_params)
    nurses = params.get("nurses")
    if isinstance(nurses, list):
        params["nurses"] = ", ".join(str(n) for n in nurses)
    if result.failing_day is not None:
        params["day"] = format_day(result.failing_day, lang)
    try:
        return template.format(**params)
    except KeyError, IndexError:
        return result.reason


@dataclass(frozen=True)
class RotationSummaryText:
    """The Team page's per-nurse rotation sentences in one reader's language."""

    double_pay_line: str
    double_pay_note: str | None
    weekend_line: str
    weekend_note: str | None


def rotation_summary_text(
    summary: "NurseRotationSummary", lang: str
) -> RotationSummaryText:
    """Render one nurse's double-pay and weekend-off facts in the reader's language.

    ``app.service.rotation_summary_for`` hands back facts, not sentences, so
    this module owns the words (decision 010), the same split
    :func:`infeasible_reason` uses for the engine's ``InfeasibleResult``.
    """
    line_key = (
        "team.rotation.double_pay_line_one"
        if summary.double_pay_weeks == 1
        else "team.rotation.double_pay_line"
    )
    double_pay_line = translate(line_key, lang).format(
        weeks=summary.double_pay_weeks, hours=summary.double_pay_hours
    )
    double_pay_note: str | None = None
    if summary.double_pay_behind_hours is not None:
        double_pay_note = translate("team.rotation.double_pay_behind", lang).format(
            hours=summary.double_pay_behind_hours
        )
    weekend_line = translate("team.rotation.weekend_line", lang).format(
        n=summary.weekend_count
    )
    weekend_note: str | None = None
    if (
        summary.weekend_overdue_weeks is not None
        and summary.weekend_cycle_weeks is not None
    ):
        if summary.weekend_teed_up:
            weekend_note = translate("team.rotation.weekend_teed_up", lang)
        else:
            weekend_note = translate("team.rotation.weekend_overdue", lang).format(
                weeks=summary.weekend_overdue_weeks, cycle=summary.weekend_cycle_weeks
            )
    return RotationSummaryText(
        double_pay_line, double_pay_note, weekend_line, weekend_note
    )
