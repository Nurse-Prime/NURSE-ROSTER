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
    "nav.brand": {"en": "Rosters", "af": "Roosters"},
    "lang.label": {"en": "Language", "af": "Taal"},
    # --- facilities list ---
    "facilities.title": {"en": "Facilities", "af": "Fasiliteite"},
    "facilities.empty": {"en": "No facilities yet.", "af": "Nog geen fasiliteite nie."},
    "action.add_facility": {"en": "Add facility", "af": "Voeg fasiliteit by"},
    # --- one facility ---
    "action.generate_next": {"en": "Generate next week", "af": "Skep volgende week"},
    "team.heading": {"en": "Team", "af": "Span"},
    "team.staff": {"en": "staff", "af": "personeel"},
    "team.empty": {
        "en": "No nurses yet.",
        "af": "Nog geen verpleegkundiges nie.",
    },
    "action.add_nurse": {"en": "Add nurse", "af": "Voeg verpleegkundige by"},
    "saved_weeks.heading": {"en": "Saved weeks", "af": "Gestoorde weke"},
    "saved_weeks.count": {"en": "saved", "af": "gestoor"},
    "saved_weeks.empty": {
        "en": "No rosters saved yet.",
        "af": "Nog geen roosters gestoor nie.",
    },
    "week.of": {"en": "Week of", "af": "Week van"},
    # --- new facility form ---
    "new_facility.title": {"en": "New facility", "af": "Nuwe fasiliteit"},
    "field.facility_name": {"en": "Facility name", "af": "Fasiliteit se naam"},
    "new_facility.name_hint": {
        "en": "Start typing and pick yours from the list, or enter your own name.",
        "af": "Begin tik en kies joune uit die lys, of voer jou eie naam in.",
    },
    "new_facility.staff_per_shift": {
        "en": "Staff per shift",
        "af": "Personeel per skof",
    },
    "new_facility.legal_note": {
        "en": (
            "The legal limits (most hours and most days in a row) are fixed and "
            "can't be changed here."
        ),
        "af": (
            "Die wetlike perke (maksimum ure en maksimum dae agtereenvolgens) is "
            "vas en kan nie hier verander word nie."
        ),
    },
    "field.aim_for": {"en": "Aim for", "af": "Mik vir"},
    "field.at_least": {"en": "At least", "af": "Ten minste"},
    "action.create_facility": {"en": "Create facility", "af": "Skep fasiliteit"},
    "error.enter_name": {
        "en": "Please enter a facility name.",
        "af": "Voer asseblief 'n fasiliteit se naam in.",
    },
    "error.numbers_whole": {
        "en": "Coverage numbers must be whole numbers.",
        "af": "Dekkingsgetalle moet heelgetalle wees.",
    },
    "error.floor_min": {
        "en": "The minimum staff per shift must be at least 1.",
        "af": "Die minimum personeel per skof moet ten minste 1 wees.",
    },
    "error.floor_gt_target": {
        "en": "The minimum can't be higher than the target.",
        "af": "Die minimum kan nie hoër as die teiken wees nie.",
    },
    # --- facility hub + roster page (UI elevation) ---
    "hub.latest_week": {"en": "Latest week", "af": "Jongste week"},
    "hub.open_week": {"en": "Open", "af": "Maak oop"},
    "hub.no_roster_title": {
        "en": "No roster yet",
        "af": "Nog geen rooster nie",
    },
    "hub.no_roster_lead": {
        "en": "Generate the first week below — it takes one tap.",
        "af": "Skep die eerste week hieronder — dit vat een tik.",
    },
    # --- first-run onboarding guide ---
    "onboard.title": {"en": "Get started", "af": "Kom ons begin"},
    "onboard.lead": {
        "en": "Three steps to your first roster.",
        "af": "Drie stappe na jou eerste rooster.",
    },
    "onboard.step_team": {"en": "Add your team", "af": "Voeg jou span by"},
    "onboard.step_carry": {
        "en": "Record last week's duty",
        "af": "Neem verlede week se diens op",
    },
    "onboard.step_generate": {
        "en": "Generate your first roster",
        "af": "Skep jou eerste rooster",
    },
    "onboard.edit_team": {"en": "View / edit", "af": "Bekyk / wysig"},
    "action.generate_first": {
        "en": "Generate first roster",
        "af": "Skep eerste rooster",
    },
    "facilities.empty_lead": {
        "en": "Add your facility once; after that, every week is one tap.",
        "af": "Voeg jou fasiliteit een keer by; daarna is elke week een tik.",
    },
    "coverage.heading": {"en": "Staff on duty", "af": "Personeel aan diens"},
    "coverage.note": {
        "en": "Morning and afternoon staff per day. Every week shown here already "
        "meets the legal rules.",
        "af": "Oggend- en middagpersoneel per dag. Elke week wat hier wys, voldoen "
        "reeds aan die wetlike reëls.",
    },
    "action.print_share": {"en": "Print / share", "af": "Druk / deel"},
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
    # --- nurse add / edit ---
    "field.name": {"en": "Name", "af": "Naam"},
    "field.rank": {"en": "Rank", "af": "Rang"},
    "field.choose": {"en": "Choose…", "af": "Kies…"},
    "field.midwife": {"en": "Practises midwifery", "af": "Beoefen verloskunde"},
    "action.save": {"en": "Save changes", "af": "Stoor veranderinge"},
    "action.remove_from_team": {"en": "Remove from team", "af": "Verwyder uit span"},
    "confirm.remove_nurse": {
        "en": "Remove this nurse from the team?",
        "af": "Verwyder hierdie verpleegkundige uit die span?",
    },
    "error.choose_rank": {
        "en": "Please choose a rank.",
        "af": "Kies asseblief 'n rang.",
    },
    "error.name_and_rank": {
        "en": "Please enter a name and choose a rank.",
        "af": "Voer asseblief 'n naam in en kies 'n rang.",
    },
    # --- generate flow ---
    "generate.title": {"en": "Generate roster", "af": "Skep rooster"},
    "generate.already_done": {
        "en": "This week is already done.",
        "af": "Hierdie week is reeds gedoen.",
    },
    "action.view_roster": {"en": "View the roster", "af": "Bekyk die rooster"},
    "generate.which_week": {"en": "Which week?", "af": "Watter week?"},
    "generate.sun_to_sat": {"en": "Sunday to Saturday", "af": "Sondag tot Saterdag"},
    "generate.carryover_note": {
        "en": (
            "Last week's duty carries over automatically — nobody will be "
            "scheduled too many days in a row."
        ),
        "af": (
            "Verlede week se diens dra outomaties oor — niemand sal te veel dae "
            "agtereenvolgens geskeduleer word nie."
        ),
    },
    # --- carry-over (cold-start week-one seam) ---
    "carry.title": {"en": "Last week's duty", "af": "Verlede week se diens"},
    "carry.intro": {
        "en": (
            "Before your first roster, tell the tool how many days each nurse had "
            "already worked in a row, up to last Saturday. This stops anyone being "
            "scheduled past the legal 6 days in a row in week one."
        ),
        "af": (
            "Voor jou eerste rooster, sê vir die program hoeveel dae elke "
            "verpleegkundige reeds agtereenvolgens gewerk het, tot verlede Saterdag. "
            "Dit keer dat iemand in week een verby die wetlike 6 dae "
            "agtereen geskeduleer word."
        ),
    },
    "carry.help": {
        "en": "Tap each day the nurse worked. Leave rest days untapped.",
        "af": "Tik elke dag wat die verpleegkundige gewerk het. Los rusdae oop.",
    },
    "carry.save": {"en": "Save last week's duty", "af": "Stoor verlede week se diens"},
    "carry.locked_note": {
        "en": (
            "Your first roster is done, so last week's duty is now carried over "
            "automatically each week — there's nothing to enter here anymore."
        ),
        "af": (
            "Jou eerste rooster is gedoen, so verlede week se diens word nou "
            "outomaties elke week oorgedra — daar is niks meer om hier in te voer nie."
        ),
    },
    "carry.no_team": {
        "en": "Add your team first, then record their last week's duty.",
        "af": "Voeg eers jou span by, neem dan hul verlede week se diens op.",
    },
    "action.set_carry_over": {
        "en": "Set last week's duty",
        "af": "Stel verlede week se diens",
    },
    "action.back": {"en": "Back", "af": "Terug"},
    "action.cancel": {"en": "Cancel", "af": "Kanselleer"},
    # --- success confirmations (shown briefly after an action) ---
    "flash.nurse_added": {"en": "Nurse added.", "af": "Verpleegkundige bygevoeg."},
    "flash.nurse_updated": {"en": "Changes saved.", "af": "Veranderinge gestoor."},
    "flash.nurse_removed": {
        "en": "Nurse removed from the team.",
        "af": "Verpleegkundige uit die span verwyder.",
    },
    "flash.settings_saved": {"en": "Settings saved.", "af": "Instellings gestoor."},
    "flash.carry_saved": {
        "en": "Last week's duty saved.",
        "af": "Verlede week se diens gestoor.",
    },
    "flash.facility_created": {"en": "Facility created.", "af": "Fasiliteit geskep."},
    # --- settings ---
    "settings.title": {"en": "Settings", "af": "Instellings"},
    "settings.tile_meta": {"en": "Coverage", "af": "Dekking"},
    "action.save_settings": {"en": "Save settings", "af": "Stoor instellings"},
    "generate.working": {"en": "Generating roster…", "af": "Rooster word geskep…"},
    "generate.working_hint": {
        "en": "This can take up to a minute. Please keep this page open.",
        "af": "Dit kan tot 'n minuut neem. Hou asseblief hierdie bladsy oop.",
    },
    "generate.anyone_off": {"en": "Anyone off?", "af": "Iemand af?"},
    "generate.optional": {"en": "(optional)", "af": "(opsioneel)"},
    "generate.tap_help": {
        "en": (
            "Tap a day once for a requested day off, twice for leave. "
            "Normal rest days are added for you."
        ),
        "af": (
            "Tik 'n dag een keer vir 'n versoekte afdag, twee keer vir verlof. "
            "Gewone rusdae word vir jou bygevoeg."
        ),
    },
    "off.short": {"en": "Off", "af": "Af"},
    # --- leave types (review: clinical/leave vocabulary) ---
    "leave.prompt": {"en": "What kind of leave?", "af": "Watter soort verlof?"},
    "leave.annual": {"en": "Annual leave", "af": "Jaarlikse verlof"},
    "leave.vacation": {"en": "Vacation", "af": "Vakansie"},
    "leave.sick": {"en": "Sick leave", "af": "Siekverlof"},
    "leave.compassionate": {
        "en": "Compassionate",
        # review: BCEA term may be "gesinsverantwoordelikheidsverlof"
        "af": "Medelye-verlof",
    },
    "leave.workshop": {"en": "Workshop", "af": "Werkswinkel"},
    "leave.remove": {"en": "Not off — remove", "af": "Nie af nie — verwyder"},
    "leave.short.annual": {"en": "Annual", "af": "Jaarliks"},
    "leave.short.vacation": {"en": "Vac", "af": "Vak"},
    "leave.short.sick": {"en": "Sick", "af": "Siek"},
    "leave.short.compassionate": {"en": "Comp", "af": "Med"},
    "leave.short.workshop": {"en": "Course", "af": "Kursus"},
    # --- infeasible screen ---
    "infeasible.title": {
        "en": "Couldn't make this week",
        "af": "Kon nie hierdie week opstel nie",
    },
    "infeasible.cant_staff": {
        "en": "This week can't be staffed legally.",
        "af": "Hierdie week kan nie wettig beman word nie.",
    },
    "infeasible.first_day": {"en": "First problem day:", "af": "Eerste probleemdag:"},
    "infeasible.nothing_saved": {
        "en": "Nothing was saved — your team and other weeks are untouched.",
        "af": "Niks is gestoor nie — jou span en ander weke is onaangeraak.",
    },
    "action.go_back": {"en": "Go back and adjust", "af": "Gaan terug en pas aan"},
    # --- roster grid ---
    "col.nurse": {"en": "Nurse", "af": "Verpleegkundige"},
    "col.hrs": {"en": "Hrs", "af": "Ure"},
    "legend.heading": {"en": "Key", "af": "Sleutel"},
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
    "shift.full.label": {"en": "Full", "af": "Vol"},
    "shift.full.title": {"en": "Full day (07:00–19:00)", "af": "Voldag (07:00–19:00)"},
    "shift.office.label": {"en": "4–7", "af": "4–7"},
    "shift.office.title": {
        "en": "Office hours (07:00–16:00)",
        "af": "Kantoorure (07:00–16:00)",
    },
    "shift.rest.label": {"en": "Off", "af": "Af"},
    "shift.rest.title": {"en": "Rest day", "af": "Rusdag"},
    "shift.rest_req.label": {"en": "Off", "af": "Af"},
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
