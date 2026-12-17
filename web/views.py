"""Pages for the web interface.

The register (the sheet) is the interface (decision 005): one screen per roster
unit that enters the team, takes the week's marks, and calls
:func:`app.service.generate_week` to fill itself in place. The carry-over
question ("When was <name> last off?") has a page of its own that the register
sends her to first (spec §5). Around them sit the team page and its editor, the
saved-weeks list, settings, and the facility and department forms, all wrapping
the existing :mod:`app.store` functions. Each handler is thin — load/act via
:mod:`app`, hand the data to a template; no SQL and no scheduling logic live
here, exactly as in :mod:`app.cli`. An unknown facility or a bad date becomes a
clean 404 — never a stack trace.
"""

import datetime
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import psycopg
from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from flask.typing import ResponseReturnValue

from app import service, store
from app.holidays import (
    effective_holidays,
    namibian_public_holidays,
    week_holiday_indexes,
)
from app.last_off import LastOff, is_current, seam_before
from app.month import (
    MonthView,
    RowKey,
    build_month_view,
    month_week_starts,
    parse_month,
)
from engine import (
    STATUTORY_LIMITS,
    DayOffRequest,
    InvalidRosterInput,
    LeaveEntry,
    LeaveType,
    Nurse,
    Rank,
    RosterOutput,
    ShiftState,
    SolverTimedOut,
    WeekHistory,
    coverage_summary,
    generate_warnings,
    team_summary,
)
from web import assets, auth, directory, i18n
from web.db import get_connection, ping_database
from web.display import (
    CellStyle,
    NurseRow,
    cell_style,
    group_by_rank,
    order_by_rank,
    roster_rows,
)
from web.logging_config import (
    log_audit,
    log_db_unreachable,
    log_infeasible,
    log_solve,
    log_solve_timeout,
)

bp = Blueprint("pages", __name__)

_RANKS: tuple[Rank, ...] = tuple(Rank)
_LANG_COOKIE = "lang"


@dataclass(frozen=True)
class ResolvedUnit:
    """A roster unit (department) resolved together with its parent facility.

    Handlers work with this instead of a bare :class:`store.StoredDepartment` so
    they can build correct links and name the unit without a second lookup:
    ``.url_kwargs`` addresses the unit by its department id (decision 018), and
    ``.parent`` exposes the building itself, whose id is the one
    :func:`store.delete_facility` needs. The roster-unit fields templates use
    (``id``/``name``/``nurses``) delegate to the department.
    """

    department: store.StoredDepartment
    parent: store.StoredFacility

    # The three fields below delegate to the department on purpose: a roster is
    # always a *department's* roster, so "the unit's id/name/team" is never the
    # parent building's. Delegating (rather than copying) means templates
    # written against a bare StoredDepartment keep working unchanged.

    @property
    def id(self) -> int:
        """The **department** id — what every store call for a roster expects.

        Not the facility id: those are two independent sequences, and passing
        the wrong one would silently address a different unit. Facility-scoped
        calls take ``.parent.id`` explicitly (see :func:`facility_delete`).
        """
        return self.department.id

    @property
    def name(self) -> str:
        """The department's own name (the ward), not the building's."""
        return self.department.name

    @property
    def nurses(self) -> list[Nurse]:
        """The team rostered on this unit — each department has its own."""
        return self.department.nurses

    @property
    def is_departmental(self) -> bool:
        """Whether this unit is one ward of a departmental facility (vs a clinic)."""
        return self.parent.kind == store.FACILITY_KIND_DEPARTMENTAL

    @property
    def url_kwargs(self) -> dict[str, int]:
        """The ``url_for`` kwargs addressing this unit: its department id.

        Ids are addresses and names are data (decision 018): a rename never
        moves a page, and two owners' same-named wards never collide.
        """
        return {"department_id": self.department.id}

    @property
    def full_name(self) -> str:
        """The unit's unambiguous plain-text name, for ``<title>`` blocks.

        Plain-text twin of the ``_unit_header.html`` crumb (spec Phase 4): a ward
        is "Facility / Ward" so browser tabs for two ICUs stay distinguishable; a
        combined facility keeps its bare name.
        """
        if self.is_departmental:
            return f"{self.parent.name} / {self.name}"
        return self.name


def _unit_url(endpoint: str, unit: ResolvedUnit, **values: str) -> str:
    """``url_for`` for a unit view, addressed flat or nested by the unit's kind.

    Templates unpack ``**facility.url_kwargs`` directly; Python handlers go through
    here so the unpack is typed in one place — mypy cannot tell that a plain
    ``dict`` unpacked into ``url_for`` never lands on its ``_external`` keyword, so
    the merged mapping is widened to ``dict[str, Any]`` here and nowhere else.
    """
    merged: dict[str, Any] = {**unit.url_kwargs, **values}
    return url_for(endpoint, **merged)


@bp.route("/")
def home() -> str:
    """Public landing for logged-out visitors; the facility list once signed in.

    Registered public (the login wall lets ``/`` through), so off-on-duty.com is a
    real, indexable page for first-time visitors and search engines instead of an
    instant bounce to the sign-in screen. A signed-in nurse still lands straight on
    her own facilities.

    Owner resolution covers both run modes: the login hook sets ``g.owner_id`` when
    LOGIN_DISABLED (tests) or when a normal gated request ran first; for a real
    public hit it is unset, so we read the session via ``auth.current_owner()``.
    No owner either way → the public landing page; otherwise her facilities.
    """
    owner = getattr(g, "owner_id", None) or auth.current_owner()
    if owner is None:
        return render_template(
            "landing.html",
            current_year=datetime.date.today().year,
            day_initials=[name[0] for name in i18n.day_names(g.lang)],
        )
    g.owner_id = owner
    coming_week = _upcoming_sunday(_today())
    return render_template(
        "facilities.html",
        facilities=[
            (summary, _planning_status(summary, coming_week))
            for summary in store.list_facility_summaries(get_connection(), owner)
        ],
    )


def _planning_status(summary: store.FacilitySummary, coming_week: datetime.date) -> str:
    """The facility card's pill: ``no_team``, ``ready`` or ``needs_planning``.

    Ready means every department has stored the week starting ``coming_week``
    or a later one (see docs/decisions/041-*.md).
    """
    if summary.staff == 0:
        return "no_team"
    if summary.planned_week is not None and summary.planned_week >= coming_week:
        return "ready"
    return "needs_planning"


@bp.route("/healthz")
def healthz() -> tuple[dict[str, str], int]:
    """Public health endpoint for deployment probes and uptime monitoring."""
    return {"status": "ok"}, 200


@bp.route("/healthz/db")
def healthz_db() -> tuple[dict[str, str], int]:
    """Public keep-alive probe: one real database round trip (decision 036).

    Opened twice a day by ``.github/workflows/keep-alive.yml`` so the free-plan
    database never looks idle, and failed loudly there when it is unreachable.
    Says only ok or unavailable; the reason goes to the log.
    """
    try:
        ping_database()
    except psycopg.Error as exc:
        log_db_unreachable(error_type=type(exc).__name__)
        return {"status": "unavailable"}, 503
    return {"status": "ok"}, 200


# --- W4: PWA assets (served from "/" so the service worker controls the app) ---


@bp.route("/sw.js")
def service_worker() -> ResponseReturnValue:
    """Serve the service worker from the root scope.

    A service worker only controls URLs beneath its own path, so it must live at
    ``/sw.js`` (not Flask's ``/static/…``) to control the whole app. Served
    ``no-cache`` so a deployed worker update is revalidated and reaches browsers
    promptly rather than being pinned by an intermediary cache. Rendered, not a
    static file: its shell list carries versioned URLs and its cache name is
    derived from the assets it caches (:mod:`web.assets`).
    """
    static = current_app.static_folder
    if static is None:  # never None for a normal app; a plain abort beats an assert
        abort(500)  # (asserts are stripped under `python -O`, leaving a TypeError)
    templates = Path(current_app.root_path) / (
        current_app.template_folder or "templates"
    )
    shell = [
        url_for("static", filename="style.css"),
        url_for("static", filename="fonts/source-serif-4-latin.woff2"),
        url_for("pages.manifest"),
        url_for("static", filename="icons/icon-192.png"),
        url_for("static", filename="icons/icon-512.png"),
        url_for("pages.offline"),
    ]
    resp = Response(
        render_template(
            "sw.js",
            shell=shell,
            cache_version=assets.worker_cache_version(Path(static), templates),
        ),
        mimetype="text/javascript",
    )
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@bp.route("/manifest.webmanifest")
def manifest() -> ResponseReturnValue:
    """Serve the web app manifest with its correct media type."""
    static = current_app.static_folder
    if static is None:
        abort(500)
    return send_from_directory(
        static, "manifest.webmanifest", mimetype="application/manifest+json"
    )


@bp.route("/offline")
def offline() -> str:
    """The fallback page the service worker shows when there is no network."""
    return render_template("offline.html")


# --- SEO: crawler directives (the custom-domain / Google-listing work) --------


@bp.route("/robots.txt")
def robots_txt() -> ResponseReturnValue:
    """Tell crawlers to index the public pages but skip the private app routes.

    Rendered (not a static file) so the ``Sitemap:`` line carries the canonical
    host from the same ``site_url`` every template uses — one source of truth.
    """
    return Response(render_template("robots.txt"), mimetype="text/plain")


@bp.route("/sitemap.xml")
def sitemap_xml() -> ResponseReturnValue:
    """List the public, indexable URLs for search engines (just the landing page
    today; private app pages live behind the login wall and are not listed)."""
    return Response(render_template("sitemap.xml"), mimetype="application/xml")


@bp.route("/language/<code>")
def set_language(code: str) -> ResponseReturnValue:
    """Set the UI language (a cookie) and return to the page the user came from.

    Only a supported code is stored. The redirect target is restricted to this
    host (never an off-site Referer) to avoid an open redirect.
    """
    ref = request.referrer
    if ref and urlsplit(ref).netloc == request.host:
        target = ref
    else:
        target = url_for("pages.home")
    response = redirect(target)
    response.set_cookie(
        _LANG_COOKIE,
        i18n.normalise_lang(code),
        max_age=31_536_000,  # remember the choice for a year
        samesite="Lax",
        httponly=True,
        # HTTPS-only in production, same switch as the session cookie — a
        # language choice is not a secret, but no cookie should invite a
        # plain-http request to carry the rest.
        secure=current_app.config["SESSION_COOKIE_SECURE"],
    )
    return response


@bp.route("/f/<int:facility_id>")
def facility(facility_id: int) -> ResponseReturnValue:
    """A facility's front door.

    A **departmental** facility shows the departments landing — the list of
    wards plus an "add department" action. A **combined** facility (a clinic) is
    its one roster unit and opens straight on its register: the sheet is the hub
    (decision 005).
    """
    conn = get_connection()
    facility_row = _load_facility_or_404(facility_id)
    if facility_row.kind == store.FACILITY_KIND_DEPARTMENTAL:
        return render_template(
            "facility_departments.html",
            facility=facility_row,
            departments=store.list_departments(conn, facility_row.id),
        )
    departments = store.list_departments(conn, facility_row.id)
    if not departments:  # a combined facility always has its one department
        abort(404, f"No department in facility {facility_row.name!r}.")
    return redirect(url_for("pages.sheet", department_id=departments[0][0]))


@bp.route("/facility/<name>")
@bp.route("/facility/<name>/<path:rest>")
@bp.route("/facility/<name>/d/<department>")
@bp.route("/facility/<name>/d/<department>/<path:rest>")
def legacy_facility(
    name: str, department: str | None = None, rest: str = ""
) -> ResponseReturnValue:
    """The name-keyed URLs of earlier releases, kept one release as redirects.

    A bookmark or printed link from before decision 018 lands on the unit's
    register (or a hospital's departments landing); the page it named within
    the unit is not preserved. Owner-scoped like every lookup, so another
    owner's same-named facility is a 404, never a redirect.
    """
    conn = get_connection()
    try:
        facility_row = store.load_facility_by_name(conn, _owner(), name)
    except KeyError:
        abort(404, f"No facility named {name!r}.")
    departments = store.list_departments(conn, facility_row.id)
    if department is None:
        if facility_row.kind == store.FACILITY_KIND_DEPARTMENTAL:
            return redirect(
                url_for("pages.facility", facility_id=facility_row.id), code=301
            )
        if not departments:
            abort(404, f"No department in facility {name!r}.")
        return redirect(
            url_for("pages.sheet", department_id=departments[0][0]), code=301
        )
    for dept_id, dept_name in departments:
        if dept_name == department:
            return redirect(url_for("pages.sheet", department_id=dept_id), code=301)
    abort(404, f"No department named {department!r} in facility {name!r}.")


# A large ward's worth of empty name lines; sheet.js shows one more as each
# fills, and the form parser reads however many actually come back. A ward
# needs at least seven people (six on the floor plus the SRN), so the first
# screen must never run out of lines before the team is in.
_BLANK_NAME_LINES = 30

# Lines for nurses joining a team that already has a register, behind
# "Add a nurse"; more appear after each save.
_ADD_NAME_LINES = 10


def _team_edit_lines_from_form(form: Mapping[str, str]) -> list[_TeamEditLine]:
    """Read the existing-member and blank-addition rows in display order."""
    indexes = sorted(
        int(key.removeprefix("edit-name-"))
        for key in form
        if key.startswith("edit-name-") and key.removeprefix("edit-name-").isdigit()
    )
    return [
        _TeamEditLine(
            index=i,
            original_name=form.get(f"edit-original-{i}", ""),
            name=form.get(f"edit-name-{i}", "").strip(),
            rank=_parse_rank(form.get(f"edit-rank-{i}", "")),
            is_midwife=form.get(f"edit-midwife-{i}") == "on",
            remove=form.get(f"edit-remove-{i}") == "on",
        )
        for i in indexes
    ]


def _team_changes_from_form(
    fac: ResolvedUnit, lines: list[_TeamEditLine]
) -> tuple[list[tuple[str, Nurse]], list[Nurse], list[str]]:
    """Validate the submitted rows and build updates, additions, and removals."""
    current = {n.name: n for n in fac.nurses}
    updates: list[tuple[str, Nurse]] = []
    additions: list[Nurse] = []
    removals: list[str] = []
    seen_originals: set[str] = set()

    for line in lines:
        if line.original_name:
            if line.original_name in seen_originals:
                raise ValueError("A team member appears more than once.")
            seen_originals.add(line.original_name)
            if line.original_name not in current:
                raise ValueError(
                    "The team changed while you were editing. Reload and try again."
                )
            if line.remove:
                removals.append(line.original_name)
                continue
        elif line.remove:
            raise ValueError("A new team row cannot be marked for removal.")

        if not line.name:
            if line.original_name:
                raise ValueError(
                    f"Enter a name for {line.original_name}, "
                    "or mark the row for removal."
                )
            continue
        if line.rank is None:
            raise ValueError(f"Choose a rank for {line.name}.")

        nurse = Nurse(
            name=line.name,
            rank=line.rank,
            is_midwife=line.is_midwife,
        )
        if line.original_name:
            updates.append((line.original_name, nurse))
        else:
            additions.append(nurse)

    update_sources = {old_name for old_name, _ in updates}
    final_names = [
        n.name
        for n in fac.nurses
        if n.name not in update_sources and n.name not in removals
    ]
    final_names.extend(nurse.name for _, nurse in updates)
    final_names.extend(nurse.name for nurse in additions)
    if len(final_names) != len(set(final_names)):
        raise ValueError("Each team member must have a different name.")

    return updates, additions, removals


@bp.route("/d/<int:department_id>/sheet", methods=["GET", "POST"])
def sheet(department_id: int) -> ResponseReturnValue:
    """The register: one screen, four states (decision 005).

    The state is derived from stored data alone, never from a wizard step held
    in session, so an in-charge interrupted mid-task returns to exactly where
    her ward is. POST is the single team submit: every name line at once,
    all-or-nothing.
    """
    conn = get_connection()
    fac = _resolve_department_or_404(department_id)

    if request.method == "POST":
        lines = _team_lines_from_form(request.form)
        # A typed name with no rank is a half-finished line, never a nurse to
        # drop: re-show the sheet with her typing intact and say what is missing.
        if any(line.name and line.rank is None for line in lines):
            return render_template(
                "sheet.html",
                **_sheet_context(
                    fac,
                    error=i18n.translate("error.choose_rank", g.lang),
                    entered=lines,
                ),
            )
        nurses = [
            Nurse(name=line.name, rank=line.rank)
            for line in lines
            if line.name and line.rank is not None
        ]
        if not nurses:
            return render_template(
                "sheet.html",
                **_sheet_context(
                    fac,
                    error=i18n.translate("error.team_empty", g.lang),
                    entered=lines,
                ),
            )
        joining_a_team = bool(fac.nurses)
        try:
            store.add_nurses(conn, fac.id, nurses)
        except ValueError as exc:
            return render_template(
                "sheet.html", **_sheet_context(fac, error=str(exc), entered=lines)
            )
        _audit("nurse.add", fac.id)
        saved_key = "flash.nurses_added" if joining_a_team else "flash.team_saved"
        flash(i18n.translate(saved_key, g.lang).format(n=len(nurses)), "success")
        # POST-redirect-GET, matching generate(): a refresh must never re-post
        # the team.
        return redirect(_unit_url("pages.sheet", fac))

    context = _sheet_context(fac)
    # Compulsory (spec §5.1): the week being planned waits for every asked
    # nurse's answer. Only state "team" ever has anyone asked.
    if context["asked"]:
        return redirect(_unit_url("pages.last_off", fac))
    return render_template("sheet.html", **context)


@bp.route("/d/<int:department_id>/last-off", methods=["GET", "POST"])
def last_off(department_id: int) -> ResponseReturnValue:
    """The "When was <name> last off?" question, on a page of its own (spec §5.2).

    The register sends her here while anyone is asked, and this page sends her
    back once nobody is; both decide through :func:`_asked_nurses` on the same
    seam, so they can never disagree and loop. ``?change=1`` reopens every
    nurse the tool has never rostered, current answers pre-ticked (spec §5.3).
    """
    conn = get_connection()
    fac = _resolve_department_or_404(department_id)
    seam = _planned_seam(conn, fac.id)
    answers = store.load_last_off(conn, fac.id)
    rostered = store.names_ever_rostered(conn, fac.id)
    if request.method == "POST":
        return _save_last_off(fac, seam, answers, rostered)

    change = request.args.get("change") == "1"
    shown = (
        [n for n in fac.nurses if n.name not in rostered]
        if change
        else _asked_nurses(fac, answers, rostered, seam)
    )
    if not shown:
        return redirect(_unit_url("pages.sheet", fac))
    return render_template(
        "last_off.html",
        facility=fac,
        seam=seam,
        change=change,
        up_to=i18n.translate("last_off.up_to", g.lang).format(date=_day_month(seam)),
        before_first_roster=not change and not store.list_roster_weeks(conn, fac.id),
        cards=[
            {"nurse": n, "chips": _last_off_chips(seam, answers.get(n.name), g.lang)}
            for n in shown
        ],
    )


def _save_last_off(
    fac: ResolvedUnit,
    seam: datetime.date,
    answers: dict[str, LastOff],
    rostered: set[str],
) -> ResponseReturnValue:
    """Store the posted answers, then go where the answers now point.

    A nurse a stored week holds is dropped rather than trusted: her streak is
    derived from that week, and a hand answer must never overwrite it
    (decision 008). A partial post stores what it carries and comes back for
    the rest — fewer cards each visit, so never a loop (spec §5.2).
    """
    posted = _last_off_from_form(fac, request.form, seam)
    kept = {name: a for name, a in posted.items() if name not in rostered}
    store.set_last_off(get_connection(), fac.id, kept)
    if request.form.get("change") == "1":
        return redirect(_unit_url("pages.sheet", fac))
    if _asked_nurses(fac, {**answers, **kept}, rostered, seam):
        return redirect(_unit_url("pages.last_off", fac))
    flash(i18n.translate("flash.last_off_saved", g.lang), "success")
    return redirect(_unit_url("pages.sheet", fac))


@bp.route("/d/<int:department_id>/sheet/carry-over", methods=["POST"])
def sheet_carry_over(department_id: int) -> ResponseReturnValue:
    """The retired card-stack POST: writes nothing, lands on the last-off page.

    A tab open from before the question moved posts a bare streak, which
    names no Saturday; the page it lands on asks again (spec §6).
    """
    fac = _resolve_department_or_404(department_id)
    return redirect(_unit_url("pages.last_off", fac))


@bp.route("/d/<int:department_id>/sheet/holiday", methods=["POST"])
def sheet_holiday(department_id: int) -> ResponseReturnValue:
    """Flip one day between holiday and ordinary day for the facility (decision 042).

    A day the in-charge already marked goes back to the calendar; otherwise a
    built-in holiday is unmarked and an ordinary day becomes a holiday. So
    each tap flips what the page shows. Marks live on the facility, because
    holidays are national; a planned week keeps its shifts.
    """
    fac = _resolve_department_or_404(department_id)
    day = _parse_week_or_404(request.form.get("day", ""))
    facility_id = fac.department.facility_id
    conn = get_connection()
    if day in store.load_holiday_marks(conn, facility_id):
        store.clear_holiday_mark(conn, facility_id, day)
    else:
        built_in = day in namibian_public_holidays(day.year)
        store.set_holiday_mark(conn, facility_id, day, not built_in)
    week = day - datetime.timedelta(days=(day.weekday() + 1) % 7)
    return redirect(_unit_url("pages.sheet", fac, week=week.isoformat()))


@bp.route("/d/<int:department_id>/sheet/generate", methods=["POST"])
def sheet_generate(department_id: int) -> ResponseReturnValue:
    """Fill the register in place, state 3 to 4 (decision 005).

    The engine call itself, with its logging and refusal handling, lives in
    :func:`_run_generate`; this handler only maps the outcome onto the sheet.
    """
    fac = _resolve_department_or_404(department_id)
    week = _parse_week_or_404(request.form.get("week", ""))
    off_values = request.form.getlist("off")
    requests, leave = _parse_off_entries(off_values)

    outcome = _run_generate(fac, week, requests, leave)
    if outcome.saved:
        # POST-redirect-GET onto the sheet for the week just generated, so a
        # refresh re-reads the stored week instead of re-solving it.
        return redirect(_unit_url("pages.sheet", fac, week=week.isoformat()))

    # Every non-success outcome re-shows a sheet she already marked up — the
    # marks live only in the page until submit, so the render must stamp them
    # back (off_map) or she re-enters the grid. off_map is keyed by date, so
    # when the outcome moved the week her marks simply won't match the moved
    # week's cells — correctly so.
    return render_template(
        "sheet.html",
        **_sheet_context(
            fac,
            week=outcome.week,
            off_map=_off_map(off_values),
            error=outcome.error,
            already_exists=outcome.already_exists,
            failing_day_text=outcome.failing_day_text,
            show_short_staffed_hint=outcome.show_short_staffed_hint,
        ),
    )


@dataclass(frozen=True)
class _GenerateOutcome:
    """What one generate attempt came to, for the sheet to act on.

    ``saved`` means a roster was persisted and the sheet should redirect to it.
    Otherwise the sheet re-renders for ``week`` — which may differ from the week
    asked for, when the service pointed at the one week that can be planned —
    with the message and flags below.
    """

    week: datetime.date
    saved: bool = False
    error: str | None = None
    already_exists: bool = False
    failing_day_text: str | None = None
    show_short_staffed_hint: bool = False


def _run_generate(
    fac: ResolvedUnit,
    week: datetime.date,
    requests: list[DayOffRequest],
    leave: list[LeaveEntry],
) -> _GenerateOutcome:
    """Generate ``week`` for ``fac`` and classify what came back.

    The one place the web layer calls the engine: every outcome the service can
    produce is mapped here, with the solve, refusal and timeout logging (§8)
    and the audit line, so no page can reach the engine without them.
    """
    try:
        result = service.generate_week(
            get_connection(),
            fac.id,
            week,
            requests,
            leave,
            # The configured solver: the real engine with this host's worker
            # cap bound in (web.create_app), or a test's fake.
            solve=current_app.config["SOLVE_WEEK"],
        )
    except store.RosterExistsError:  # this week is already generated
        return _GenerateOutcome(week, already_exists=True)
    except service.CarryOverGapError as exc:
        # Weeks must be rostered in order so each carries the last week's duty
        # forward (spec H7); a skipped week leaves the stored streak stale.
        # Point the sheet at the next week that *is* contiguous and say why.
        contiguous = exc.last_stored_week + datetime.timedelta(days=7)
        message = i18n.translate("error.carry_over_gap", g.lang).format(
            week=contiguous.strftime("%a %d %b")
        )
        return _GenerateOutcome(contiguous, error=message)
    except service.LaterWeekStoredError as exc:
        # Weeks are planned strictly forward (decision 013): a later stored
        # week was planned against this one's ending. Point the sheet at the
        # one week that can be planned and say how to change an earlier one.
        plannable = exc.latest_stored_week + datetime.timedelta(days=7)
        return _GenerateOutcome(plannable, error=_later_week_message(exc))
    except SolverTimedOut as exc:
        # A timeout is not a refusal (the week may be solvable), but a host that
        # times out repeatedly is decaying — make it queryable (§8).
        log_solve_timeout(facility_id=fac.id, week=week.isoformat())
        return _GenerateOutcome(week, error=str(exc))
    except InvalidRosterInput as exc:
        # A ValueError too, so it MUST be caught here and not further up —
        # otherwise a real validation error is mis-shown as "already done".
        return _GenerateOutcome(week, error=str(exc))

    if isinstance(result, RosterOutput):
        # Audit only the path that actually persisted a roster (§8 [T2]).
        _audit("roster.generate", fac.id, week)
        if result.solve_stats is not None:
            # One line per solve: whether this host searches to optimal is only
            # knowable from production, so it must be queryable there (§8,
            # decision 028).
            log_solve(
                facility_id=fac.id,
                week=week.isoformat(),
                phase_a_status=result.solve_stats.phase_a_status,
                phase_b_status=result.solve_stats.phase_b_status,
                objective=result.solve_stats.objective,
                best_bound=result.solve_stats.best_bound,
                wall_time_s=result.solve_stats.wall_time_s,
                team_size=len(result.grid),
            )
        week_end = week + datetime.timedelta(days=6)
        flash(
            i18n.translate("flash.roster_made", g.lang).format(
                date=week_end.strftime("%a %d %b")
            ),
            "success",
        )
        if result.quality_note:
            # About the solve run, not the roster — not derivable from the
            # stored grid, so it must ride the redirect or be lost (spec §7).
            flash(result.quality_note, "warning")
        return _GenerateOutcome(week, saved=True)

    # One structured line per refusal (§8): the first external refusal arrived
    # as a screenshot because only successful solves were logged.
    log_infeasible(
        facility_id=fac.id,
        week=week.isoformat(),
        failing_constraint=result.failing_constraint,
        reason_key=result.reason_key,
        failing_day=(
            result.failing_day.isoformat() if result.failing_day is not None else None
        ),
    )
    return _GenerateOutcome(
        week,
        # The engine's reason is English-only (it is UI-agnostic); known
        # reason_keys re-render in the reader's language here (spec §5).
        error=i18n.infeasible_reason(result, g.lang),
        failing_day_text=(
            i18n.format_day(result.failing_day, g.lang)
            if result.failing_day is not None
            else None
        ),
        # The discovery hint (decision 027): only at the moment of need, an
        # H3/H4 refusal, and only for a facility that has not declared yet.
        show_short_staffed_hint=(
            result.failing_constraint in ("H3", "H4")
            and not fac.parent.short_staffed
            # Zero-RN wards are refused even declared: never dangle the mode
            # where it cannot help.
            and any(n.rank is Rank.RN for n in fac.nurses)
        ),
    )


@dataclass(frozen=True)
class _TeamLine:
    """One row of the sheet's name-entry column, as submitted."""

    name: str
    rank: Rank | None


@dataclass(frozen=True)
class _TeamEditLine:
    """One existing or new member row submitted by the bulk team editor."""

    index: int
    original_name: str
    name: str
    rank: Rank | None
    is_midwife: bool
    remove: bool


def _team_lines_from_form(form: Mapping[str, str]) -> list[_TeamLine]:
    """Every ``name-<i>`` / ``rank-<i>`` pair the sheet posted, in line order.

    Blank lines are kept rather than filtered so a re-render can repaint exactly
    what she typed — dropping them here is how typed names get silently lost.
    """
    indexes = sorted(
        int(key.removeprefix("name-"))
        for key in form
        if key.startswith("name-") and key.removeprefix("name-").isdigit()
    )
    return [
        _TeamLine(
            name=form.get(f"name-{i}", "").strip(),
            rank=_parse_rank(form.get(f"rank-{i}", "")),
        )
        for i in indexes
    ]


def _sheet_context(
    fac: ResolvedUnit, *, week: datetime.date | None = None, **extra: object
) -> dict[str, object]:
    """Everything sheet.html renders, for both the GET and the POST re-renders.

    One builder so an error re-render can never drift from the happy path. The
    state is read off the selected week, not off whether the ward was ever
    rostered (decision 006).
    """
    conn = get_connection()
    if week is None:
        week = _selected_week(conn, fac.id)
    stored = _stored_roster_or_none(conn, fac.id, week)
    if not fac.nurses:
        state = "empty"
    else:
        state = "roster" if stored is not None else "team"

    rows = (
        roster_rows(
            stored.grid,
            stored.weekly_hours,
            _team_in(fac, stored),
            stored.leave_kinds,
        )
        if stored is not None
        else []
    )

    # The last-off question belongs to the week being planned only: a stored
    # week was planned already, and an empty ward has nobody to ask.
    never_rostered: list[Nurse] = []
    asked: list[Nurse] = []
    if state == "team":
        rostered = store.names_ever_rostered(conn, fac.id)
        never_rostered = _never_rostered(fac, rostered)
        asked = _asked_nurses(
            fac,
            store.load_last_off(conn, fac.id),
            rostered,
            _planned_seam(conn, fac.id),
        )
    stored_weeks = set(store.list_roster_weeks(conn, fac.id))
    previous = week - datetime.timedelta(days=7)
    marks = store.load_holiday_marks(conn, fac.parent.id)
    week_holidays = service.week_holidays(conn, fac.department, week, marks=marks)

    return {
        "facility": fac,
        "state": state,
        "ranks": _RANKS,
        "bands": _sheet_bands(fac, rows),
        "days": _sheet_days(week),
        "holiday_days": _holiday_isos(week, week_holidays),
        "week": week,
        "week_end": week + datetime.timedelta(days=6),
        "blank_lines": _BLANK_NAME_LINES,
        "add_lines": _ADD_NAME_LINES,
        "floor": STATUTORY_LIMITS.coverage_floor,
        "bar_message": _bar_message(fac, state, week),
        "more_needed": state == "team" and _more_nurses_needed(fac) > 0,
        # The steps of a first setup are labelled until a week is stored
        # (spec §5.4); the planning heading names the week the grid is for.
        "before_first_roster": not stored_weeks,
        "planning_heading": (
            i18n.translate("sheet.planning_heading", g.lang).format(
                range=_week_range(week, g.lang)
            )
            if state == "team"
            else None
        ),
        # The answers stay changeable for every nurse the tool has never
        # rostered — the same set the last-off POST accepts (decision 008).
        "change_answers": bool(never_rostered),
        # Only reached when the redirect was bypassed (a POST re-render, a
        # stale tab): the safety net names whoever is still asked (spec §6).
        "asked": asked,
        "carry_warning": _assumed_fresh_warning(asked),
        # Weeks are planned strictly forward (decision 013): a made week leads
        # on to the next, which is either made too or the one to plan.
        "prev_week": previous if previous in stored_weeks else None,
        "next_week": week + datetime.timedelta(days=7) if stored is not None else None,
        # Explicit Nones rather than absent keys: an undefined in Jinja is
        # silently falsy, which hides a typo in a template that must never
        # quietly drop a nurse's typing.
        "error": None,
        "entered": [],  # the typed-but-unsaved name lines, empty on a plain GET
        "off_map": None,
        "already_exists": False,
        "failing_day_text": None,
        "show_short_staffed_hint": False,
        "show_monthly_nudge": _show_monthly_nudge(
            fac.parent, len(stored_weeks), _today()
        ),
        # State 4: the engine's own answer, styled through the one display path
        # (web.display), so the grid can never disagree with the stored week.
        "cells_for": {row.name: row.cells for row in rows} or None,
        "hours_for": {row.name: row.hours_label for row in rows} or None,
        "warnings": (
            _week_warnings(
                conn,
                fac,
                stored,
                holidays=week_holidays,
                marks=marks,
            )
            if stored is not None
            else []
        ),
        # The kinds of leave this week shows, so the sheet can spell out each
        # code once for the matron (decision 039).
        "leave_key": _leave_key(stored),
        **extra,
    }


def _leave_key(stored: store.StoredRoster | None) -> list[str]:
    """The leave kinds a stored week shows, in their usual order."""
    if stored is None:
        return []
    shown = {kind for days in stored.leave_kinds.values() for kind in days.values()}
    return [kind.value for kind in LeaveType if kind in shown]


def _team_in(fac: ResolvedUnit, stored: store.StoredRoster) -> list[Nurse]:
    """The current team members this stored week actually holds.

    Matched on the nurse's row id (decision 020): a departed nurse's week keeps
    her row in the label-less band even when a current member now bears her
    name — her week is a record of *her*, not of the namesake.
    """
    return [
        m.as_nurse()
        for m in fac.department.members
        if m.active and stored.nurse_ids.get(m.name) == m.id
    ]


def _sheet_bands(
    fac: ResolvedUnit, rows: list[NurseRow]
) -> list[tuple[str, list[str]]]:
    """The register's rank bands as ``(rank label, names)``, top rank first.

    A week being entered or marked shows the current team. A stored week shows
    the names its grid actually holds, in the order :func:`roster_rows` put
    them — including a nurse who has since left the team, whose historical row
    sits in a label-less band after the current ranks: the week she worked is a
    record, never rewritten by a later team change.
    """
    if not rows:
        return [
            (rank, [nurse.name for nurse in members])
            for rank, members in group_by_rank(fac.nurses)
        ]
    bands: list[tuple[str, list[str]]] = []
    for row in rows:
        if row.group_start or not bands:
            bands.append((row.rank, []))
        bands[-1][1].append(row.name)
    return bands


def _bar_message(fac: ResolvedUnit, state: str, week: datetime.date) -> str:
    """The one sentence in the sticky bar, the "what do I do now" mechanism.

    Derived from stored state, never from a wizard step (decision 005), and
    respecting the short-staffed declaration (decision 007).
    """
    if state == "empty":
        return i18n.translate("sheet.say_type_names", g.lang)
    if state == "roster":
        return i18n.translate("sheet.say_share", g.lang)
    needed = _more_nurses_needed(fac)
    if needed:
        return i18n.translate("sheet.say_more_needed", g.lang).format(
            n=needed, floor=STATUTORY_LIMITS.coverage_floor
        )
    return i18n.translate("sheet.say_generate", g.lang).format(
        date=(week + datetime.timedelta(days=6)).strftime("%a %d %b")
    )


def _more_nurses_needed(fac: ResolvedUnit) -> int:
    """How many more floor nurses the precheck will insist on, or 0.

    Mirrors :func:`engine.capacity.precheck_week`'s arithmetic only: the bar
    must never promise a team size the precheck refuses, nor withhold generate
    from a team it accepts. The SRN sits outside the floor count (spec §1). A
    declared facility is prechecked on the lower certainty of one RN and 14
    block-presences (decisions 007 and 027).
    """
    floor_nurses = [n for n in fac.nurses if n.rank is not Rank.SRN]
    if fac.parent.short_staffed:
        # 7 block-presences per nurse on a standard week, 14 blocks in a week.
        needed = max(0, 2 - len(floor_nurses))
        if not any(n.rank is Rank.RN for n in floor_nurses):
            needed = max(needed, 1)  # an all-EN ward is refused, declared or not
        return needed
    return max(0, 2 * STATUTORY_LIMITS.coverage_floor - len(floor_nurses))


def _asked_nurses(
    fac: ResolvedUnit,
    answers: dict[str, LastOff],
    rostered: set[str],
    seam: datetime.date,
) -> list[Nurse]:
    """The nurses "When was <name> last off?" must still be asked (spec §6).

    Never rostered — a rostered nurse's streak comes from the grid the tool
    itself produced (decision 008) — and with no answer about this ``seam``.
    The one definition both redirects use, so they can never disagree.
    """
    return [
        n
        for n in fac.nurses
        if n.name not in rostered and not is_current(answers.get(n.name), seam)
    ]


def _assumed_fresh_warning(asked: list[Nurse]) -> str | None:
    """Name every nurse whose last-off is still unanswered (decision 008).

    An unanswered nurse reads as streak 0, the most permissive assumption,
    which left silent re-opens the over-6-day run H7 exists to prevent.
    """
    if not asked:
        return None
    return i18n.translate("warn.assumed_fresh", g.lang).format(
        names=", ".join(n.name for n in asked)
    )


def _week_warnings(
    conn: store.Connection,
    fac: ResolvedUnit,
    stored: store.StoredRoster,
    *,
    history: WeekHistory | None = None,
    holidays: frozenset[int] | None = None,
    marks: Mapping[datetime.date, bool] | None = None,
) -> list[str]:
    """The engine's advisory warnings for a stored week (spec §7).

    Recomputed from the stored grid on every view, never persisted, so the
    display can never disagree with the grid; the facts not in the grid alone
    come from the same :func:`service.week_history_for` generation used
    (decision 019).
    """
    rn_names = {n.name for n in fac.nurses if n.rank == Rank.RN}
    srn_name = next((n.name for n in fac.nurses if n.rank == Rank.SRN), "")
    coverage = coverage_summary(
        stored.grid, rn_names, srn_name, STATUTORY_LIMITS.coverage_floor
    )
    resolved_history = (
        history
        if history is not None
        else service.week_history_for(
            conn, fac.department, stored.week_start, marks=marks
        )
    )
    resolved_holidays = (
        holidays
        if holidays is not None
        else service.week_holidays(conn, fac.department, stored.week_start, marks=marks)
    )
    return generate_warnings(
        stored.grid,
        stored.weekly_hours,
        coverage,
        srn_name,
        rn_names,
        history=resolved_history,
        holidays=resolved_holidays,
    )


def _stored_roster_or_none(
    conn: store.Connection, department_id: int, week: datetime.date
) -> store.StoredRoster | None:
    """The saved roster for this week, or ``None`` when it has not been generated."""
    try:
        return store.load_roster(conn, department_id, week)
    except KeyError:
        return None


def _holiday_isos(
    week: datetime.date, holiday_indexes: frozenset[int]
) -> frozenset[str]:
    """ISO dates of the week's public holidays, for the PH tags (decision 042)."""
    return frozenset(
        (week + datetime.timedelta(days=i)).isoformat() for i in holiday_indexes
    )


def _sheet_days(week: datetime.date) -> list[tuple[str, int, str]]:
    """(day name, date number, ISO date) for the register's seven columns.

    The ISO date is what a marked cell posts in its ``off`` value, so
    :func:`_parse_off_entries` is the only parser the marks ever need.
    """
    day_names = i18n.day_names(g.lang)
    return [
        (
            day_names[i],
            (week + datetime.timedelta(days=i)).day,
            (week + datetime.timedelta(days=i)).isoformat(),
        )
        for i in range(len(day_names))
    ]


@bp.route("/d/<int:department_id>/team")
def team(department_id: int) -> str:
    """The team on its own page, rank-grouped, with the rotation summary.

    ``?select=1`` re-renders the list in selection mode and ``&all=1`` renders
    every box pre-checked: server-rendered selection, no JavaScript, so it
    works on any phone (checklist §11, decision 004).
    """
    conn = get_connection()
    fac = _resolve_department_or_404(department_id)
    preselect_all = request.args.get("all") == "1"
    weeks = store.list_roster_weeks(conn, fac.id)
    latest = store.load_roster(conn, fac.id, weeks[0]) if weeks else None
    facts = service.rotation_summary_for(conn, fac.department, latest)
    return render_template(
        "team.html",
        facility=fac,
        team_groups=group_by_rank(fac.nurses),
        select_mode=request.args.get("select") == "1" or preselect_all,
        preselect_all=preselect_all,
        rotation={
            name: i18n.rotation_summary_text(summary, g.lang)
            for name, summary in facts.items()
        },
    )


@bp.route("/d/<int:department_id>/team/edit", methods=["GET", "POST"])
def team_edit(department_id: int) -> ResponseReturnValue:
    """Edit, add, and explicitly remove team members in one reviewed save."""
    conn = get_connection()
    fac = _resolve_department_or_404(department_id)

    if request.method == "GET":
        lines = [
            _TeamEditLine(
                index=i,
                original_name=nurse.name,
                name=nurse.name,
                rank=nurse.rank,
                is_midwife=nurse.is_midwife,
                remove=False,
            )
            for i, nurse in enumerate(order_by_rank(fac.nurses))
        ]
        lines.extend(
            _TeamEditLine(
                index=i,
                original_name="",
                name="",
                rank=None,
                is_midwife=True,
                remove=False,
            )
            for i in range(len(lines), len(lines) + 6)
        )
        return render_template(
            "team_edit.html",
            facility=fac,
            lines=lines,
            ranks=_RANKS,
            error=None,
        )

    lines = _team_edit_lines_from_form(request.form)
    try:
        updates, additions, removals = _team_changes_from_form(fac, lines)
    except ValueError as exc:
        return render_template(
            "team_edit.html",
            facility=fac,
            lines=lines,
            ranks=_RANKS,
            error=str(exc),
        )

    phase = request.form.get("phase")
    if phase in ("review", "edit"):
        if phase == "edit":
            return render_template(
                "team_edit.html",
                facility=fac,
                lines=lines,
                ranks=_RANKS,
                error=None,
            )

        removed_members = [n for n in fac.nurses if n.name in removals]
        replaced_names = {old_name for old_name, _ in updates}
        current_by_name = {n.name: n for n in fac.nurses}
        changed_updates = [
            (old_name, nurse)
            for old_name, nurse in updates
            if current_by_name[old_name] != nurse
        ]
        remaining = [
            n
            for n in fac.nurses
            if n.name not in removals and n.name not in replaced_names
        ]
        remaining.extend(nurse for _, nurse in updates)
        remaining.extend(additions)
        leaves_no_rn = not any(n.rank is Rank.RN for n in remaining)
        return render_template(
            "team_edit_confirm.html",
            facility=fac,
            lines=lines,
            ranks=_RANKS,
            updates=changed_updates,
            additions=additions,
            removals=removed_members,
            leaves_no_rn=leaves_no_rn,
        )

    if phase != "save":
        abort(400, "Unknown team edit action.")

    try:
        summary = store.save_team_changes(
            conn,
            fac.id,
            updates,
            additions,
            removals,
        )
    except (KeyError, ValueError) as exc:
        return render_template(
            "team_edit.html",
            facility=fac,
            lines=lines,
            ranks=_RANKS,
            error=str(exc),
        )

    _audit("nurse.team_update", fac.id)
    flash(
        i18n.translate("flash.team_updated", g.lang).format(
            added=summary.added,
            updated=summary.updated,
            removed=summary.removed,
        ),
        "success",
    )
    # Back to the register, the hub (decision 005), where any nurse just added
    # is asked "When was <name> last off?" before the next roster.
    return redirect(_unit_url("pages.sheet", fac))


@bp.route("/d/<int:department_id>/team/delete", methods=["GET", "POST"])
def team_delete(department_id: int) -> ResponseReturnValue:
    """Remove several nurses from the team at once, after one confirm page.

    The same GET-confirm, POST-commit shape as :func:`weeks_delete` (decision
    004): stale names are dropped rather than erroring, an empty selection
    bounces back with a flash, and the flash counts what the database reports
    removed. The confirm page also says when the removal would leave no RN
    for the H3 precheck.
    """
    conn = get_connection()
    fac = _resolve_department_or_404(department_id)
    raw = (
        request.form.getlist("nurses")
        if request.method == "POST"
        else request.args.getlist("nurses")
    )
    selected = set(raw)
    # Rank order, not selection order: the confirm page must read like the
    # grouped list she selected from (the weeks page's newest-first reasoning).
    existing = [n for n in order_by_rank(fac.nurses) if n.name in selected]

    if request.method != "POST":
        if not existing:
            flash(i18n.translate("flash.no_nurses_selected", g.lang), "warning")
            return redirect(_unit_url("pages.team", fac, select="1"))
        # H3's hard remnant is "at least one RN on the team", checked at
        # precheck before the solver runs; the SRN is deliberately excluded
        # (she works 4-7 outside the floor) — same expression as the refusal
        # hint in :func:`generate`.
        going = {n.name for n in existing}
        leaves_no_rn = not any(
            n.rank is Rank.RN for n in fac.nurses if n.name not in going
        )
        return render_template(
            "team_delete.html",
            facility=fac,
            nurses=existing,
            leaves_no_rn=leaves_no_rn,
            confirm_label=_team_confirm_label(len(existing)),
        )

    removed = store.remove_nurses(conn, fac.id, [n.name for n in existing])
    if not removed:
        flash(i18n.translate("flash.no_nurses_selected", g.lang), "warning")
        return redirect(_unit_url("pages.team", fac))
    for _name in removed:
        _audit("nurse.remove", fac.id)  # the name itself is never logged
    key = "flash.nurses_removed_one" if len(removed) == 1 else "flash.nurses_removed"
    flash(i18n.translate(key, g.lang).format(n=len(removed)), "success")
    return redirect(_unit_url("pages.team", fac))


def _team_confirm_label(n: int) -> str:
    """The confirm button copy — the catalog has no plural machinery, so the
    singular is its own key (mirrors :func:`_bulk_confirm_label`)."""
    if n == 1:
        return i18n.translate("team_delete.confirm_button_one", g.lang)
    return i18n.translate("team_delete.confirm_button", g.lang).format(n=n)


@bp.route("/d/<int:department_id>/weeks")
def weeks(department_id: int) -> str:
    """Every saved week for a unit, on its own page.

    ``?select=1`` re-renders the list in selection mode and ``&all=1`` renders
    every box pre-checked: server-rendered selection, no JavaScript, so it
    works on any phone (checklist §11, decision 004).
    """
    conn = get_connection()
    fac = _resolve_department_or_404(department_id)
    preselect_all = request.args.get("all") == "1"
    return render_template(
        "weeks.html",
        facility=fac,
        weeks=store.list_roster_weeks(conn, fac.id),
        select_mode=request.args.get("select") == "1" or preselect_all,
        preselect_all=preselect_all,
    )


@bp.route("/d/<int:department_id>/week/<week>")
def roster(department_id: int, week: str) -> ResponseReturnValue:
    """The old per-week roster page: now the sheet opened on that week.

    Kept routed, as a permanent redirect, so a bookmark or a printed link to a
    saved week still lands on it. A malformed date is still a clean 404.
    """
    fac = _resolve_department_or_404(department_id)
    week_start = _parse_week_or_404(week)
    return redirect(
        _unit_url("pages.sheet", fac, week=week_start.isoformat()), code=301
    )


@bp.route("/d/<int:department_id>/week/<week>/delete", methods=["GET", "POST"])
def roster_delete(department_id: int, week: str) -> ResponseReturnValue:
    """Delete one saved week, and every week after it, after a confirm page.

    Weeks are planned strictly forward (decision 013), and the confirm page
    lists the later weeks that go with it. Weeks are regenerable, so a confirm
    page plus CSRF is enough; no typed-name ritual.

    ``redo`` is the same delete reached from "Redo this week" (decision 031):
    the page explains it as a redo and lands back on that week, where sheet.js
    brings her days off and leave back.
    """
    conn = get_connection()
    fac = _resolve_department_or_404(department_id)
    week_start = _parse_week_or_404(week)
    redo = (request.form if request.method == "POST" else request.args).get(
        "redo"
    ) == "1"
    try:
        store.load_roster(conn, fac.id, week_start)
    except KeyError:
        abort(404, f"No saved roster for the week of {week}.")

    if request.method != "POST":
        later_weeks = [
            w
            for w in service.weeks_deleted_with(conn, fac.id, week_start)
            if w != week_start
        ]
        return render_template(
            "week_delete.html",
            facility=fac,
            week=week,
            week_start=week_start,
            later_weeks=later_weeks,
            redo=redo,
        )

    deleted = service.delete_week_and_later(conn, fac.id, week_start)
    for deleted_week in deleted:
        _audit("roster.delete", fac.id, deleted_week)
    if redo:
        flash(i18n.translate("flash.week_redo", g.lang), "success")
    elif len(deleted) == 1:
        flash(i18n.translate("flash.week_deleted", g.lang), "success")
    else:
        message = i18n.translate("flash.weeks_deleted", g.lang)
        flash(message.format(n=len(deleted)), "success")
    if redo:
        return redirect(_unit_url("pages.sheet", fac, week=week_start.isoformat()))
    # The sheet opens on the next week to plan, which the delete just moved back.
    return redirect(_unit_url("pages.sheet", fac))


@bp.route("/d/<int:department_id>/weeks/delete", methods=["GET", "POST"])
def weeks_delete(department_id: int) -> ResponseReturnValue:
    """Delete several saved weeks at once, after one confirm page (decision 004).

    Malformed dates 404; weeks that no longer exist are dropped rather than
    erroring; an empty surviving selection bounces back with a flash. Every
    week after the earliest pick is deleted too (decision 013): the confirm
    page marks the ones she did not pick, and the POST re-derives the set from
    the earliest pick rather than trusting the form.
    """
    conn = get_connection()
    fac = _resolve_department_or_404(department_id)
    raw = (
        request.form.getlist("weeks")
        if request.method == "POST"
        else request.args.getlist("weeks")
    )
    # Newest-first: mirrors the order of the list the nurse selected from
    # (list_roster_weeks is ORDER BY week_start DESC).
    selected = sorted({_parse_week_or_404(v) for v in raw}, reverse=True)
    saved = set(store.list_roster_weeks(conn, fac.id))
    existing = [w for w in selected if w in saved]

    if request.method != "POST":
        if not existing:
            flash(i18n.translate("flash.no_weeks_selected", g.lang), "warning")
            return redirect(_unit_url("pages.weeks", fac, select="1"))
        to_delete = service.weeks_deleted_with(conn, fac.id, min(existing))
        return render_template(
            "weeks_delete.html",
            facility=fac,
            week_starts=sorted(to_delete, reverse=True),
            added_weeks=set(to_delete) - set(existing),
            confirm_label=_bulk_confirm_label(len(to_delete)),
        )

    deleted = (
        service.delete_week_and_later(conn, fac.id, min(existing)) if existing else []
    )
    if not deleted:
        flash(i18n.translate("flash.no_weeks_selected", g.lang), "warning")
        return redirect(_unit_url("pages.weeks", fac))
    for week_start in deleted:
        _audit("roster.delete", fac.id, week_start)
    key = "flash.weeks_deleted_one" if len(deleted) == 1 else "flash.weeks_deleted"
    flash(i18n.translate(key, g.lang).format(n=len(deleted)), "success")
    return redirect(_unit_url("pages.weeks", fac))


def _bulk_confirm_label(n: int) -> str:
    """The confirm button copy — the catalog has no plural machinery, so the
    singular is its own key (a "(s)" suffix fails the plain-language bar)."""
    if n == 1:
        return i18n.translate("weeks_delete.confirm_button_one", g.lang)
    return i18n.translate("weeks_delete.confirm_button", g.lang).format(n=n)


def _later_week_message(exc: service.LaterWeekStoredError) -> str:
    """The plain-language refusal for planning a week out of order (decision 013)."""
    plannable = exc.latest_stored_week + datetime.timedelta(days=7)
    return i18n.translate("error.later_week_stored", g.lang).format(
        latest=exc.latest_stored_week.strftime("%a %d %b"),
        next=plannable.strftime("%a %d %b"),
    )


# --- P3: sign in / sign up / sign out ---------------------------------------


@bp.route("/login", methods=["GET", "POST"])
def login() -> ResponseReturnValue:
    """Sign in with the email and password of a Supabase Auth account.

    Password checking happens entirely at Supabase (never here); success stores
    the session in the signed cookie and returns the nurse to where she was
    heading (``next`` — same-site paths only, no open redirect).
    """
    if request.method != "POST":
        return render_template("login.html", next=_safe_next(request.args.get("next")))

    email = request.form.get("email", "").strip()
    password = request.form.get("password", "")
    next_path = _safe_next(request.form.get("next"))
    if not email or not password:
        return render_template(
            "login.html",
            error_key="error.auth.missing_fields",
            email=email,
            next=next_path,
        )
    try:
        signed_in = auth.client_from_config().sign_in(email, password)
    except auth.AuthError as exc:
        return render_template(
            "login.html", error_key=exc.key, email=email, next=next_path
        )
    auth.login_session(signed_in)
    return redirect(next_path or url_for("pages.home"))


@bp.route("/signup", methods=["GET", "POST"])
def signup() -> ResponseReturnValue:
    """Create a Supabase Auth account (then sign straight in, or ask the user
    to confirm their email first when the project requires confirmation)."""
    if request.method != "POST":
        return render_template("signup.html")

    email = request.form.get("email", "").strip()
    password = request.form.get("password", "")
    if not email or not password:
        return render_template(
            "signup.html", error_key="error.auth.missing_fields", email=email
        )
    try:
        result = auth.client_from_config().sign_up(email, password)
    except auth.AuthError as exc:
        return render_template("signup.html", error_key=exc.key, email=email)
    if result.session is None:  # confirmations on (production): no session yet
        return render_template("login.html", notice_key="auth.confirm_email")
    auth.login_session(result.session)
    return redirect(url_for("pages.home"))


@bp.route("/login/google")
def login_google() -> ResponseReturnValue:
    """Start a Google sign-in (Supabase OAuth, PKCE).

    We stash a one-time verifier in the session and redirect to Supabase, which
    runs the Google handshake and returns the user to :func:`auth_callback`.
    Public (no account yet) and a no-op to replay — it only mints a fresh nonce.
    ``next`` (same-site only) is remembered so she lands where she was heading.
    """
    next_path = _safe_next(request.args.get("next"))
    challenge = auth.begin_oauth(next_path)
    redirect_to = _external_url(url_for("pages.auth_callback"))
    url = auth.client_from_config().oauth_authorize_url(
        "google", redirect_to, challenge
    )
    return redirect(url)


@bp.route("/auth/callback")
def auth_callback() -> ResponseReturnValue:
    """Return leg of the OAuth handshake: exchange the code for a session.

    A provider error, a missing code, or a stale/forged verifier all land on the
    sign-in page with a friendly message — never a stack trace. Google accounts
    arrive pre-verified, so there is no email-confirmation step here.
    """
    verifier, next_path = auth.take_oauth_verifier()
    code = request.args.get("code")
    if request.args.get("error") or not code or not verifier:
        return render_template("login.html", error_key="error.auth.oauth_failed")
    try:
        signed_in = auth.client_from_config().exchange_code(code, verifier)
    except auth.AuthError as exc:
        return render_template("login.html", error_key=exc.key)
    auth.login_session(signed_in)
    # Re-checked here too: a ``next`` stored before a stricter check shipped
    # must never be followed off-site.
    return redirect(_safe_next(next_path) or url_for("pages.home"))


@bp.route("/logout", methods=["POST"])
def logout() -> ResponseReturnValue:
    """Sign out (POST-only and CSRF-protected like every other mutation)."""
    auth.logout_session()
    return redirect(url_for("pages.login"))


# --- Legal pages + account data rights (checklist §6 / §13 / §14) -----------


@bp.route("/privacy")
def privacy() -> str:
    """The Privacy Policy, public so anyone can read it before signing up.

    Its last-updated date is a literal in the template and moves only when the
    text does (checklist §6, §14).
    """
    return render_template("privacy.html")


@bp.route("/terms")
def terms() -> str:
    """The Terms of Service — public (checklist §14). States plainly that the tool
    produces a *suggested* roster and the in-charge + matron stay responsible."""
    return render_template("terms.html")


@bp.route("/account/delete-info")
def delete_info() -> str:
    """Public account-deletion information page (checklist §13).

    Reachable WITHOUT login — Google Play requires a public URL that explains what
    deletion removes, what is retained and why, and how long it takes, and links to
    start the deletion. The actual destructive action lives behind the login wall
    (``account_delete``); this page only explains and links to it.
    """
    return render_template("delete_info.html")


@bp.route("/account")
def account() -> str:
    """The signed-in owner's account home: data rights and sign-out.

    Account-wide actions live here rather than inside one facility's settings.
    """
    return render_template("account.html")


@bp.route("/account/export")
def account_export() -> ResponseReturnValue:
    """Download all of the signed-in owner's data as a JSON file (checklist §6).

    Data portability: the export is scoped strictly to ``_owner()`` (the
    single authorization funnel), so it can only ever contain the caller's own
    facilities, team, settings, and saved rosters — never another owner's.
    Served as an attachment so the browser saves a file rather than rendering it.
    """
    data = store.export_owner_data(get_connection(), _owner())
    body = json.dumps(data, indent=2, ensure_ascii=False)
    response = Response(body, mimetype="application/json")
    response.headers["Content-Disposition"] = (
        'attachment; filename="off-on-duty-export.json"'
    )
    return response


@bp.route("/account/delete", methods=["GET", "POST"])
def account_delete() -> ResponseReturnValue:
    """Irreversibly delete the signed-in owner's account and all her data (§6, §13).

    POST runs only when the owner has typed her own account email on top of
    the CSRF token. The app data is deleted first, then the auth user; if the
    auth delete fails the session is kept and she is told to retry, never
    left believing the account is gone.
    """
    email = auth.current_email()
    if request.method != "POST":
        return render_template("account_delete.html", account_email=email)

    typed = request.form.get("confirm_email", "").strip()
    # Case-insensitive: emails are not case-sensitive in practice, and the nurse
    # re-typing her own address shouldn't fail on capitalisation.
    if not email or typed.lower() != email.lower():
        return render_template(
            "account_delete.html",
            account_email=email,
            error=i18n.translate("error.delete.confirm_mismatch", g.lang),
        )

    owner = _owner()
    store.delete_all_owner_data(get_connection(), owner)
    try:
        auth.admin_client_from_config().delete_user(owner)
    except auth.AuthError:
        # The app data is gone but the auth account row remains; tell the nurse to
        # retry rather than pretend the account is deleted. Keep her signed in.
        return render_template(
            "account_delete.html",
            account_email=email,
            error=i18n.translate("error.delete.failed", g.lang),
        )
    auth.logout_session()
    # Clear the per-request owner before rendering so the confirmation page's
    # chrome reflects the logged-out state immediately.
    g.pop("owner_id", None)
    return render_template("account_deleted.html")


def _safe_next(value: str | None) -> str | None:
    """A same-site path to return to after login, or None.

    Only a relative path beginning with a single ``/`` is accepted — anything
    else (absolute URLs, protocol-relative ``//evil``) is dropped, so the
    ``next`` parameter can never become an open redirect. Backslashes and
    control characters are refused outright: browsers read ``/\\`` as ``//``,
    and Werkzeug strips a tab while building the ``Location`` header, turning
    ``/<tab>/evil`` into ``//evil`` on the wire.
    """
    if not value or not value.startswith("/") or value.startswith("//"):
        return None
    if "\\" in value or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        return None
    parts = urlsplit(value)
    if parts.scheme or parts.netloc:
        return None
    return value


def _external_url(path: str) -> str:
    """An absolute URL for a local ``path``.

    In production this is ``https://`` on the canonical host, so it matches the
    redirect URL allow-listed in Supabase; locally and on preview deploys it is
    the request's own root. Mirrors the canonical-base logic in :mod:`web`.
    """
    canonical = current_app.config.get("CANONICAL_HOST")
    base = f"https://{canonical}" if canonical else request.url_root.rstrip("/")
    return base + path


# --- W3: team management --------------------------------------------------


@bp.route("/facility/new", methods=["GET", "POST"])
def facility_new() -> ResponseReturnValue:
    """Create a facility, then go to its page.

    The user chooses how it is rostered: one combined roster (a clinic, whose
    single department is created with it) or separate departments (a hospital,
    created empty, departments added next). Nothing else is configurable: the
    legal limits are fixed in code (decision 026).
    """
    if request.method != "POST":
        return render_template(
            "facility_new.html", directory=directory.all_facilities()
        )

    name = request.form.get("name", "").strip()
    kind = request.form.get("kind", store.FACILITY_KIND_COMBINED)

    def reshow(error: str) -> str:
        """Re-render the form with an error and the values the user typed.

        Fields are passed explicitly (never ``**request.form``): a form key that
        collides with a keyword like ``error`` would otherwise crash the handler.
        """
        return render_template(
            "facility_new.html",
            error=error,
            name=name,
            kind=kind,
            directory=directory.all_facilities(),
        )

    if not name:
        return reshow(i18n.translate("error.enter_name", g.lang))

    try:
        if kind == store.FACILITY_KIND_DEPARTMENTAL:
            # A hospital: create the empty facility; its departments are added
            # next, from the departments landing.
            facility_id = store.save_facility(
                get_connection(),
                _owner(),
                name,
                kind=store.FACILITY_KIND_DEPARTMENTAL,
            )
            destination = url_for("pages.facility", facility_id=facility_id)
        else:
            # A clinic: the facility and its single department, created together,
            # and she lands straight on its register.
            facility_id, department_id = store.save_combined_facility(
                get_connection(), _owner(), name, []
            )
            destination = url_for("pages.sheet", department_id=department_id)
    except ValueError as exc:  # duplicate facility name / unknown owner
        return reshow(str(exc))

    _audit("facility.create", facility_id)
    flash(i18n.translate("flash.facility_created", g.lang), "success")
    return redirect(destination)


@bp.route("/f/<int:facility_id>/departments/new", methods=["GET", "POST"])
def department_new(facility_id: int) -> ResponseReturnValue:
    """Add a department (a roster unit) to a departmental facility.

    A combined facility is its single department, so this 404s there. Collects
    only the name: the legal limits are fixed in code (decision 026).
    """
    conn = get_connection()
    facility_row = _load_facility_or_404(facility_id)
    if facility_row.kind != store.FACILITY_KIND_DEPARTMENTAL:
        abort(404, "This facility has a single combined roster, not departments.")

    if request.method != "POST":
        return render_template("department_new.html", facility=facility_row)

    dept_name = request.form.get("name", "").strip()

    def reshow(error: str) -> str:
        """Re-render the form with an error, keeping the name already typed.

        Fields are passed explicitly rather than by splatting the form, for the
        same reason as :func:`facility_new`'s twin: a posted key colliding with
        a keyword like ``error`` would crash the handler.
        """
        return render_template(
            "department_new.html",
            facility=facility_row,
            error=error,
            name=dept_name,
        )

    if not dept_name:
        return reshow(i18n.translate("error.enter_department_name", g.lang))
    try:
        department_id = store.save_department(conn, facility_row.id, dept_name, [])
    except ValueError as exc:  # duplicate department name in this facility
        return reshow(str(exc))
    _audit("department.create", department_id)
    flash(i18n.translate("flash.department_created", g.lang), "success")
    return redirect(url_for("pages.facility", facility_id=facility_row.id))


def _never_rostered(fac: ResolvedUnit, rostered: set[str]) -> list[Nurse]:
    """The unit's nurses no stored week holds: the ones asked when last off
    (decision 008), whose answers stay changeable."""
    return [n for n in fac.nurses if n.name not in rostered]


@bp.route("/d/<int:department_id>/menu")
def menu(department_id: int) -> str:
    """Everything that is not a daily destination, in one place (decision 044)."""
    fac = _resolve_department_or_404(department_id)
    rostered = store.names_ever_rostered(get_connection(), fac.id)
    return render_template(
        "menu.html",
        facility=fac,
        monthly_view=fac.parent.monthly_view,
        change_answers=bool(_never_rostered(fac, rostered)),
    )


@bp.route("/d/<int:department_id>/settings")
def settings(department_id: int) -> str:
    """The department's standing facts, all read-only (decision 026).

    The legal envelope is fixed in code and staffing per shift follows team
    size, so nothing is editable here except the standing short-staffed
    declaration (decision 027), which has a POST route of its own.
    """
    fac = _resolve_department_or_404(department_id)
    summary = team_summary(fac.nurses, STATUTORY_LIMITS.coverage_floor)
    needs_mode = summary.team_size < summary.min_team or summary.rn_count < 2
    return render_template(
        "settings.html",
        facility=fac,
        summary=summary,
        short_staffed=fac.parent.short_staffed,
        needs_mode=needs_mode,
        monthly_view=fac.parent.monthly_view,
    )


@bp.route("/d/<int:department_id>/settings/short-staffed", methods=["POST"])
def settings_short_staffed(department_id: int) -> ResponseReturnValue:
    """Flip the standing short-staffed declaration (decision 027).

    A settings-page form, POST-only, never a per-week button. The resolver's
    owner scoping is the authorization.
    """
    conn = get_connection()
    fac = _resolve_department_or_404(department_id)
    enabled = request.form.get("enabled") == "1"
    store.set_short_staffed(conn, fac.parent.id, enabled)
    _audit(
        "facility.short_staffed_on" if enabled else "facility.short_staffed_off",
        fac.parent.id,
    )
    flash(
        i18n.translate(
            "flash.short_staffed_on" if enabled else "flash.short_staffed_off",
            g.lang,
        ),
        "success",
    )
    return redirect(_unit_url("pages.settings", fac))


@bp.route("/d/<int:department_id>/settings/monthly-view", methods=["POST"])
def settings_monthly_view(department_id: int) -> ResponseReturnValue:
    """Turn the facility's standing monthly view on or off (decision 043).

    The resolver's owner scoping is the authorization.
    """
    conn = get_connection()
    fac = _resolve_department_or_404(department_id)
    enabled = request.form.get("enabled") == "1"
    store.set_monthly_view(conn, fac.parent.id, enabled)
    _audit(
        "facility.monthly_view_on" if enabled else "facility.monthly_view_off",
        fac.parent.id,
    )
    flash(
        i18n.translate(
            "flash.monthly_view_on" if enabled else "flash.monthly_view_off",
            g.lang,
        ),
        "success",
    )
    if request.form.get("next") == "month":
        return redirect(_unit_url("pages.month", fac))
    return redirect(_unit_url("pages.settings", fac))


@bp.route("/d/<int:department_id>/monthly-nudge/dismiss", methods=["POST"])
def monthly_nudge_dismiss(department_id: int) -> ResponseReturnValue:
    """ "Not now" on the monthly-view nudge: hide it for the rest of this month."""
    conn = get_connection()
    fac = _resolve_department_or_404(department_id)
    store.set_monthly_nudge_dismissed(conn, fac.parent.id, _today())
    return redirect(_unit_url("pages.sheet", fac))


def _show_monthly_nudge(
    facility: store.StoredFacility, stored_weeks: int, today: datetime.date
) -> bool:
    """The register's monthly-view nudge (decision 043): only in the month's
    last 7 days, once there are two weeks to join, until it is answered for
    this month or the view is on."""
    if facility.monthly_view or stored_weeks < 2:
        return False
    if (today + datetime.timedelta(days=7)).month == today.month:
        return False
    dismissed = facility.monthly_nudge_dismissed
    return dismissed is None or dismissed < today.replace(day=1)


@bp.route("/d/<int:department_id>/month")
@bp.route("/d/<int:department_id>/month/<month>")
def month(department_id: int, month: str | None = None) -> str:
    """The calendar month as one joined roster, with month totals (decision 043).

    Read-only: weeks are still planned and changed on the register. Reachable
    with the setting off (a bookmark never 404s); only the links depend on it.
    """
    conn = get_connection()
    fac = _resolve_department_or_404(department_id)
    first = _month_or_404(month) if month else _default_month(conn, fac)
    starts = month_week_starts(first)
    week = datetime.timedelta(days=7)
    weeks = store.load_rosters_between(
        conn, fac.id, starts[0] - week, starts[-1] + week
    )
    marks = store.load_holiday_marks(conn, fac.parent.id)
    holidays = effective_holidays(starts[0] - week, starts[-1] + week, marks)
    bands = group_by_rank(fac.nurses)
    current_ids = {m.name: m.id for m in fac.department.members if m.active}
    view = build_month_view(
        first,
        weeks,
        holidays,
        [n.name for _, members in bands for n in members],
        current_ids,
    )
    shown = [w for w in weeks if w.week_start in starts]
    histories = service.week_histories_for(
        conn,
        fac.department,
        [w.week_start for w in shown],
        known_weeks=weeks,
        marks=marks,
    )
    return render_template(
        "month.html",
        facility=fac,
        view=view,
        title=first.strftime("%B %Y"),
        rank_of={
            (n.name, current_ids.get(n.name)): rank
            for rank, members in bands
            for n in members
        },
        cells=_month_cells(view),
        holiday_isos={d.isoformat() for d in holidays},
        day_names=i18n.day_names(g.lang),
        warnings=[
            (
                w.week_start,
                _week_warnings(
                    conn,
                    fac,
                    w,
                    history=histories[w.week_start],
                    holidays=week_holiday_indexes(w.week_start, holidays),
                ),
            )
            for w in shown
        ],
        prev_month=(first - datetime.timedelta(days=1)).replace(day=1),
        next_month=(first + datetime.timedelta(days=31)).replace(day=1),
        legend=[cell_style(state) for state in _LEGEND_STATES],
    )


_LEGEND_STATES = (
    ShiftState.FULL,
    ShiftState.AM,
    ShiftState.PM,
    ShiftState.FOUR_SEVEN,
    ShiftState.REST,
    ShiftState.REST_REQUESTED,
    ShiftState.LEAVE,
)


def _month_or_404(text: str) -> datetime.date:
    """A ``YYYY-MM`` month from the URL, or 404 on a malformed or absurd one."""
    first = parse_month(text)
    if first is None:
        abort(404, f"{text!r} is not a month (use YYYY-MM).")
    return first


def _default_month(conn: store.Connection, fac: ResolvedUnit) -> datetime.date:
    """The month the newest stored week mostly falls in (its Wednesday's);
    this month when nothing is stored yet."""
    weeks = store.list_roster_weeks(conn, fac.id)
    if not weeks:
        return _today().replace(day=1)
    return (weeks[0] + datetime.timedelta(days=3)).replace(day=1)


def _month_cells(view: MonthView) -> dict[RowKey, list[CellStyle | None]]:
    """Each row's cells as the register styles them (decision 030)."""
    return {
        row.key: [
            None if state is None else cell_style(state, kind)
            for state, kind in zip(row.states, row.kinds)
        ]
        for row in view.rows
    }


@bp.route("/f/<int:facility_id>/delete", methods=["GET", "POST"])
def facility_delete(facility_id: int) -> ResponseReturnValue:
    """Delete a whole facility and everything under it, after a typed-name confirm.

    Guarded like account deletion: POST removes it only when the owner has
    re-typed the facility's own name on top of the CSRF token. Operates on the
    facility id, never the parallel department id sequence.
    """
    facility = _load_facility_or_404(facility_id)
    if request.method != "POST":
        return render_template("facility_delete.html", facility=facility)

    # Exact match (whitespace-trimmed): names are unique per owner but case does
    # distinguish them, so an exact compare avoids deleting the wrong one. The name
    # is shown on the page for the nurse to copy.
    typed = request.form.get("confirm_name", "").strip()
    if typed != facility.name:
        return render_template(
            "facility_delete.html",
            facility=facility,
            error=i18n.translate("error.facility_delete.mismatch", g.lang),
        )
    store.delete_facility(get_connection(), _owner(), facility.id)
    _audit("facility.delete", facility.id)
    flash(i18n.translate("flash.facility_deleted", g.lang), "success")
    return redirect(url_for("pages.home"))


@bp.route("/d/<int:department_id>/delete", methods=["GET", "POST"])
def department_delete(department_id: int) -> ResponseReturnValue:
    """Delete one department of a departmental facility, after a typed-name confirm.

    A combined facility is its single department and is deleted as a facility,
    so its department 404s here, mirroring :func:`department_new`.
    """
    fac = _resolve_department_or_404(department_id)
    if not fac.is_departmental:
        abort(404, "This facility has a single combined roster, not departments.")
    if request.method != "POST":
        return render_template("department_delete.html", facility=fac)

    typed = request.form.get("confirm_name", "").strip()
    if typed != fac.name:
        return render_template(
            "department_delete.html",
            facility=fac,
            error=i18n.translate("error.department_delete.mismatch", g.lang),
        )
    store.delete_department(get_connection(), fac.id)
    _audit("department.delete", fac.id)
    flash(i18n.translate("flash.department_deleted", g.lang), "success")
    return redirect(url_for("pages.facility", facility_id=fac.parent.id))


# The "Longer ago" chip's form value: off before the seam week, so at or past
# the H7 cap.
_LONGER_AGO = "longer"


def _last_off_from_form(
    fac: ResolvedUnit, form: Mapping[str, str], seam: datetime.date
) -> dict[str, LastOff]:
    """Each answered nurse's last-off, about the server's own ``seam``.

    Only the days the chips offer are answers: a day after the Saturday would
    read as "worked 0 days", so with the database's range check this is what
    keeps a stored day from ever passing its seam. Anything else — a stale
    tab's older date, junk, an untouched card — is dropped, and she is asked
    again. Names not on the team have no field and are never read.
    """
    offered = {day.isoformat(): day for day in _last_off_days(seam)}
    answers: dict[str, LastOff] = {}
    for nurse in fac.nurses:
        value = form.get(f"last_off:{nurse.name}", "")
        if value == _LONGER_AGO:
            answers[nurse.name] = LastOff(seam, None)
        elif value in offered:
            answers[nurse.name] = LastOff(seam, offered[value])
    return answers


def _parse_rank(value: str) -> Rank | None:
    """A rank from a form value, or ``None`` if it is blank/unrecognised."""
    try:
        return Rank(value)
    except ValueError:
        return None


def _selected_week(conn: store.Connection, facility_id: int) -> datetime.date:
    """The week the form should show: an explicit ``?week=`` choice, else default."""
    chosen = request.args.get("week")
    if chosen:
        return _parse_week_or_404(chosen)
    return _default_week(conn, facility_id)


def _default_week(conn: store.Connection, facility_id: int) -> datetime.date:
    """The week after the most recent stored one, else the next upcoming Sunday."""
    weeks = store.list_roster_weeks(conn, facility_id)
    if weeks:
        return weeks[0] + datetime.timedelta(days=7)
    return _upcoming_sunday(_today())


def _today() -> datetime.date:
    """Today, from the one place the pages read the clock (tests pin it)."""
    return datetime.date.today()


def _upcoming_sunday(day: datetime.date) -> datetime.date:
    """The next Sunday on or after ``day`` (``weekday()``: Mon=0 … Sun=6)."""
    return day + datetime.timedelta(days=(6 - day.weekday()) % 7)


def _planned_seam(conn: store.Connection, facility_id: int) -> datetime.date:
    """The Saturday before the week being planned: what the question is about.

    The chips are dated from it, not from today, so the question and the
    roster always refer to the same seam (spec §6).
    """
    return seam_before(_default_week(conn, facility_id))


def _last_off_days(seam: datetime.date) -> list[datetime.date]:
    """The days a last-off chip can name, oldest first, ending on the seam.

    The cap's worth of days before the Saturday: any earlier day counts the
    cap too, which "Longer ago" already says.
    """
    cap = STATUTORY_LIMITS.max_consecutive_days
    return [seam - datetime.timedelta(days=back) for back in range(cap, -1, -1)]


def _last_off_chips(
    seam: datetime.date, current: LastOff | None, lang: str
) -> list[dict[str, object]]:
    """Chip descriptors for the last-off picker, oldest first (design §2/§4).

    Chronological left → right toward the new week: "Longer ago", then
    Sun … Sat of the seam week. A chip's value is what it posts. Her answer
    is pre-ticked only when it is about this seam — an older one says nothing
    about the run up to this Saturday.
    """
    known = current if is_current(current, seam) else None
    chips: list[dict[str, object]] = [
        {
            "value": _LONGER_AGO,
            "day": i18n.translate("carry.longer_ago", lang),
            "date": "",
            "selected": known is not None and known.day is None,
        }
    ]
    for day in _last_off_days(seam):
        chips.append(
            {
                "value": day.isoformat(),
                "day": _day_name(day, lang),
                "date": day.strftime("%d %b"),
                "selected": known is not None and known.day == day,
            }
        )
    return chips


def _day_name(day: datetime.date, lang: str) -> str:
    """The short day name in the reader's language (``weekday()`` is Mon=0)."""
    return i18n.day_names(lang)[(day.weekday() + 1) % 7]


def _day_month(day: datetime.date) -> str:
    """A day as "5 Dec", in the app's English month abbreviations (i18n.format_day)."""
    return f"{day.day} {day.strftime('%b')}"


def _week_range(week: datetime.date, lang: str) -> str:
    """The week as "Sun 6 – Sat 12 Dec", naming the first month only if it differs."""
    end = week + datetime.timedelta(days=6)
    start = _day_month(week) if week.month != end.month else str(week.day)
    return f"{_day_name(week, lang)} {start} – {_day_name(end, lang)} {_day_month(end)}"


def _parse_off_entries(
    values: list[str],
) -> tuple[list[DayOffRequest], list[LeaveEntry]]:
    """Turn the form's ``off`` values into engine pins.

    Each value is ``name|YYYY-MM-DD|kind`` where ``kind`` is ``requested`` (a
    ``D(r)`` day off) or ``leave:<type>`` (formal leave). The values come from the
    page's own grid, so a malformed one is tampering → a clean 400, never a crash.
    A leave day becomes a single-day ``LeaveEntry`` (start == end).
    """
    requests: list[DayOffRequest] = []
    leave: list[LeaveEntry] = []
    for value in values:
        parts = value.rsplit("|", 2)
        if len(parts) != 3:
            abort(400, "malformed day-off selection")
        name, iso, kind = parts
        try:
            day = datetime.date.fromisoformat(iso)
        except ValueError:
            abort(400, "malformed day-off date")
        if kind == "requested":
            requests.append(DayOffRequest(nurse_name=name, date=day))
        elif kind.startswith("leave:"):
            try:
                leave_type = LeaveType(kind.split(":", 1)[1])
            except ValueError:
                abort(400, "unknown leave type")
            leave.append(
                LeaveEntry(nurse_name=name, start=day, end=day, leave_type=leave_type)
            )
        else:
            abort(400, "unknown day-off kind")
    return requests, leave


def _off_map(values: list[str]) -> dict[str, tuple[str, str]]:
    """The submitted ``off`` values keyed for template rehydration:
    ``"name|iso" -> (state, leave_type)`` — so a re-shown form (an error,
    an already-generated week, or the refusal page's go-back link) repaints
    exactly what the nurse had marked. Values only ever come from pages this
    app rendered itself, so a malformed one is tampering → a clean 400,
    matching :func:`_parse_off_entries`.
    """
    off_map: dict[str, tuple[str, str]] = {}
    for value in values:
        parts = value.rsplit("|", 2)
        if len(parts) != 3:
            abort(400, "malformed day-off selection")
        name, iso, kind = parts
        if kind == "requested":
            off_map[f"{name}|{iso}"] = ("requested", "")
        elif kind.startswith("leave:"):
            off_map[f"{name}|{iso}"] = ("leave", kind.split(":", 1)[1])
        else:
            abort(400, "unknown day-off kind")
    return off_map


def _owner() -> uuid.UUID:
    """The signed-in account every query is scoped to.

    Set per request by the login hook in :func:`web.create_app` (the fixed dev
    owner when LOGIN_DISABLED, which tests use). This helper is the single
    authorization funnel: every store call that can cross accounts goes
    through it.
    """
    owner: uuid.UUID = g.owner_id
    return owner


def _audit(
    action: str,
    facility_id: int,
    week: datetime.date | None = None,
) -> None:
    """Emit a structured audit event for a successful mutation (§8).

    One funnel so every audited write logs the same shape: identifiers only,
    never a nurse's or a facility's name.
    """
    log_audit(
        action=action,
        owner_id=_owner(),
        facility_id=facility_id,
        week=week.isoformat() if week is not None else None,
    )


def _load_facility_or_404(facility_id: int) -> store.StoredFacility:
    """Load the parent facility (building) by id, or abort with a 404.

    Another owner's facility is a 404 too, never a 403: an id-keyed URL must not
    confirm that something exists behind it.
    """
    try:
        facility = store.load_facility(get_connection(), facility_id)
    except KeyError:
        abort(404, f"No facility with id {facility_id}.")
    if facility.owner_id != _owner():
        abort(404, f"No facility with id {facility_id}.")
    return facility


def _resolve_department_or_404(department_id: int) -> ResolvedUnit:
    """Resolve a department id to a roster unit with its parent, or 404.

    The single resolver behind every unit view, and the authorization funnel
    for id-keyed URLs: the department's parent facility must belong to the
    signed-in owner (:func:`_owner`), or the id is treated as unknown.
    """
    conn = get_connection()
    try:
        department = store.load_department(conn, department_id)
    except KeyError:
        abort(404, f"No department with id {department_id}.")
    facility = store.load_facility(conn, department.facility_id)
    if facility.owner_id != _owner():
        abort(404, f"No department with id {department_id}.")
    return ResolvedUnit(department, facility)


def _parse_week_or_404(week: str) -> datetime.date:
    """Parse an ISO date from the URL, or 404 on a malformed one."""
    try:
        return datetime.date.fromisoformat(week)
    except ValueError:
        abort(404, f"{week!r} is not a valid date (use YYYY-MM-DD).")
