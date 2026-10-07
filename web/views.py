"""Pages for the web interface.

The register (the sheet) is the interface (decision 005): one screen per roster
unit that enters the team, asks the carry-over question, takes the week's marks,
and calls :func:`app.service.generate_week` to fill itself in place. Around it sit
the team page and its editor, the saved-weeks list, settings, and the facility and
department forms, all wrapping the existing :mod:`app.store` functions. Each
handler is thin — load/act via :mod:`app`, hand the data to a template; no SQL and no
scheduling logic live here, exactly as in :mod:`app.cli`. An unknown facility or a
bad date becomes a clean 404 — never a stack trace.
"""

import datetime
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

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
    coverage_summary,
    generate_warnings,
    team_summary,
)
from web import assets, auth, directory, i18n
from web.db import get_connection
from web.display import NurseRow, group_by_rank, order_by_rank, roster_rows
from web.logging_config import log_audit, log_infeasible, log_solve, log_solve_timeout

bp = Blueprint("pages", __name__)

_RANKS: tuple[Rank, ...] = tuple(Rank)
_LANG_COOKIE = "lang"


@dataclass(frozen=True)
class ResolvedUnit:
    """A roster unit (department) resolved together with its parent facility.

    Handlers work with this instead of a bare :class:`store.StoredDepartment` so
    they can build correct links without branching on facility kind:
    ``.url_kwargs`` yields the flat ``{"name": …}`` for a combined facility and the
    nested ``{"name": …, "department": …}`` for a departmental one. The roster-unit
    fields templates already use (``id``/``name``/``nurses``) delegate to
    the department, so existing templates keep working unchanged — only their
    ``url_for`` calls switch to ``**facility.url_kwargs``. ``.parent`` exposes the
    building itself, whose id is the one :func:`store.delete_facility` needs.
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
    def url_kwargs(self) -> dict[str, str]:
        """The ``url_for`` kwargs addressing this unit — flat or nested by kind."""
        if self.is_departmental:
            return {"name": self.parent.name, "department": self.department.name}
        return {"name": self.parent.name}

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
    here so the unpack is typed in one place — mypy cannot tell that a plain string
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
    # The kind decides where a card opens: a clinic straight on its register, a
    # hospital on its departments landing (one hop, no redirect in between).
    return render_template(
        "facilities.html",
        facilities=[
            (name, kind == store.FACILITY_KIND_COMBINED)
            for _fid, name, kind in store.list_facilities(get_connection(), owner)
        ],
    )


@bp.route("/healthz")
def healthz() -> tuple[dict[str, str], int]:
    """Public health endpoint for deployment probes and uptime monitoring."""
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


@bp.route("/facility/<name>")
@bp.route("/facility/<name>/d/<department>")
def facility(name: str, department: str | None = None) -> ResponseReturnValue:
    """A facility's front door.

    At the flat ``/facility/<name>`` URL a **departmental** facility shows the
    departments landing — the list of wards plus an "add department" action. A
    roster unit (a combined facility, or one named ward at the nested URL) opens
    straight on its register: the sheet is the hub (decision 005), and this URL
    stays routed only so the home list and old bookmarks keep working.
    """
    if department is None:
        facility_row = _load_facility_or_404(name)
        if facility_row.kind == store.FACILITY_KIND_DEPARTMENTAL:
            return render_template(
                "facility_departments.html",
                facility=facility_row,
                departments=store.list_departments(get_connection(), facility_row.id),
            )

    return redirect(
        _unit_url("pages.sheet", _resolve_department_or_404(name, department))
    )


# A starting ward's worth of empty name lines; sheet.js reveals more as they
# fill, and the form parser reads however many actually come back.
_BLANK_NAME_LINES = 6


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
    if any(nurse.name in removals for _, nurse in updates) or any(
        nurse.name in removals for nurse in additions
    ):
        raise ValueError("A removed name cannot be reused in the same save.")

    return updates, additions, removals


@bp.route("/facility/<name>/sheet", methods=["GET", "POST"])
@bp.route("/facility/<name>/d/<department>/sheet", methods=["GET", "POST"])
def sheet(name: str, department: str | None = None) -> ResponseReturnValue:
    """The register — one screen, four states (design 2026-08-20).

    Replaced the old facility -> add-nurse xN -> carry-over -> generate -> roster
    cycle (decision 005). The state is derived from stored data alone, never from
    a wizard step held in session: an in-charge interrupted mid-task returns to
    exactly where her ward actually is.

    POST is the single team submit: every name line at once, all-or-nothing.
    """
    conn = get_connection()
    fac = _resolve_department_or_404(name, department)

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
        try:
            store.add_nurses(conn, fac.id, nurses)
        except ValueError as exc:
            return render_template(
                "sheet.html", **_sheet_context(fac, error=str(exc), entered=lines)
            )
        _audit("nurse.add", fac.id)
        flash(
            i18n.translate("flash.team_saved", g.lang).format(n=len(nurses)),
            "success",
        )
        # POST-redirect-GET, matching generate(): a refresh must never re-post
        # the team.
        return redirect(_unit_url("pages.sheet", fac))

    return render_template("sheet.html", **_sheet_context(fac))


@bp.route("/facility/<name>/sheet/carry-over", methods=["POST"])
@bp.route("/facility/<name>/d/<department>/sheet/carry-over", methods=["POST"])
def sheet_carry_over(name: str, department: str | None = None) -> ResponseReturnValue:
    """Store the tapped last-off answers from the card stack (spec §10 / H7).

    Answerable for any nurse the tool has never rostered — everyone at cold
    start, and the transfer-in afterwards (ruling 2026-08-20, extending spec
    §10). A nurse who appears in a stored week is filtered out here rather than
    trusted: her streak is derived from that week, and letting a hand answer
    overwrite it is how a stale onboarding tap silently re-enters the seam.
    """
    conn = get_connection()
    fac = _resolve_department_or_404(name, department)
    rostered = store.names_ever_rostered(conn, fac.id)
    posted = _streaks_from_last_off_form(fac, request.form)
    store.set_carry_over_streaks(
        conn, fac.id, {n: s for n, s in posted.items() if n not in rostered}
    )
    return redirect(_unit_url("pages.sheet", fac))


@bp.route("/facility/<name>/sheet/generate", methods=["POST"])
@bp.route("/facility/<name>/d/<department>/sheet/generate", methods=["POST"])
def sheet_generate(name: str, department: str | None = None) -> ResponseReturnValue:
    """Fill the register in place — States 3 → 4 (design 2026-08-20 §2).

    The engine call itself, with its logging and refusal handling, lives in
    :func:`_run_generate`; this handler only maps the outcome onto the sheet.
    """
    fac = _resolve_department_or_404(name, department)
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
    produce is mapped here, together with the solve, refusal and timeout logging
    (§8) and the audit line, so no page can reach the engine without them. Each
    non-success branch exists because of a specific production failure; the
    comments say which.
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
            # One line per solve: whether THIS host searches to optimal is only
            # knowable from production, so it must be queryable there (§8; the
            # 2026-07-16 decay was invisible without it).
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
        # The discovery hint (design §3, "subtle suggestion" ruling 2026-07-18):
        # only at the exact moment of need — an H3/H4-class refusal — and only
        # for a facility that hasn't declared yet.
        show_short_staffed_hint=(
            result.failing_constraint in ("H3", "H4")
            and not fac.parent.short_staffed
            # Zero-RN wards are refused even declared (ruling: >=1 RN on team,
            # always) — never dangle the mode where it cannot help.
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

    One builder so an error re-render can never drift away from the happy path.

    The state is read off the *selected* week, not off "has this ward ever been
    rostered": a returning in-charge opens on the next unrostered week with the
    columns live (design 2026-08-20 §2, "from week 2 onward she starts at State
    2"), and only lands on the finished register when the week she is looking at
    actually has one.
    """
    conn = get_connection()
    if week is None:
        week = _selected_week(conn, fac.id)
    stored = _stored_roster_or_none(conn, fac.id, week)
    if not fac.nurses:
        state = "empty"
    else:
        state = "roster" if stored is not None else "team"

    # The carry-over question is asked of any nurse the tool has never rostered
    # — everyone at cold start, and the transfer-in afterwards (ruling
    # 2026-08-20, extending spec §10). Once a nurse appears in a stored week her
    # streak is derived from it and the question is meaningless for her. An
    # unanswered nurse stores 0, and load_carry_over_streaks never omits a
    # name, so "answered" is truthiness — the same zero-is-unanswered
    # convention app/service.py applies when it reads this for the engine.
    rows = (
        roster_rows(stored.grid, stored.weekly_hours, fac.nurses)
        if stored is not None
        else []
    )

    answered = store.load_carry_over_streaks(conn, fac.id) if fac.nurses else {}
    unanswered = _nurses_without_history(conn, fac, answered)
    seam = _seam_saturday(datetime.date.today())

    return {
        "facility": fac,
        "state": state,
        "ranks": _RANKS,
        "bands": _sheet_bands(fac, rows),
        "days": _sheet_days(week),
        "week": week,
        "week_end": week + datetime.timedelta(days=6),
        "blank_lines": _BLANK_NAME_LINES,
        "floor": STATUTORY_LIMITS.coverage_floor,
        "bar_message": _bar_message(fac, state, week),
        "show_carry": bool(unanswered),
        # Names only nurses with no derived history: anyone the tool has already
        # rostered is not "assumed" anything — her streak is a fact it produced.
        "carry_warning": _assumed_fresh_warning(unanswered),
        "carry_cards_list": [
            {"nurse": n, "chips": _last_off_chips(seam, None, g.lang)}
            for n in unanswered
        ],
        # Explicit Nones rather than absent keys: an undefined in Jinja is
        # silently falsy, which hides a typo in a template that must never
        # quietly drop a nurse's typing.
        "error": None,
        "entered": [],  # the typed-but-unsaved name lines, empty on a plain GET
        "off_map": None,
        "already_exists": False,
        "failing_day_text": None,
        "show_short_staffed_hint": False,
        # State 4: the engine's own answer, styled through the one display path
        # (web.display), so the grid can never disagree with the stored week.
        "cells_for": {row.name: row.cells for row in rows} or None,
        "hours_for": {row.name: row.hours_label for row in rows} or None,
        "warnings": _week_warnings(conn, fac, stored) if stored is not None else [],
        **extra,
    }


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
    """The one sentence in the sticky bar — the whole "what do I do now"
    mechanism (design 2026-08-20 §6).

    Derived from stored state, never from a wizard step, so an in-charge
    interrupted mid-task returns to a bar that still describes her actual ward
    (PRODUCT.md: one thumb, poor light, stolen moments between shifts).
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

    Mirrors :func:`engine.capacity.precheck_week`'s *arithmetic* only — the bar
    must never promise a team size the precheck then refuses, nor withhold
    generate from a team the precheck would accept. The SRN works 4-7 outside
    the floor count, so she never counts toward it (engine spec §1).

    A facility under the standing short-staffed declaration is prechecked on a
    different, much lower certainty (>= 1 RN and >= 14 block-presences, one
    body per block), because the declaration exists precisely so a team like
    1 RN + 3 EN can still be handed a thin-but-legal week rather than refused.
    """
    floor_nurses = [n for n in fac.nurses if n.rank is not Rank.SRN]
    if fac.parent.short_staffed:
        # 7 block-presences per nurse on a standard week, 14 blocks in a week.
        needed = max(0, 2 - len(floor_nurses))
        if not any(n.rank is Rank.RN for n in floor_nurses):
            needed = max(needed, 1)  # an all-EN ward is refused, declared or not
        return needed
    return max(0, 2 * STATUTORY_LIMITS.coverage_floor - len(floor_nurses))


def _nurses_without_history(
    conn: store.Connection, fac: ResolvedUnit, answered: dict[str, int]
) -> list[Nurse]:
    """Nurses with neither a stored streak nor an appearance in any stored week.

    The only nurses the carry-over question can still say anything about:
    everyone else either answered it, or has been rostered — and a rostered
    nurse's streak comes from the grid the tool itself produced (ruling
    2026-08-20). At cold start nothing is rostered, so this is simply everyone
    unanswered, identical to the behaviour before the ruling.
    """
    if not fac.nurses:
        return []
    rostered = store.names_ever_rostered(conn, fac.id)
    return [
        n for n in fac.nurses if not answered.get(n.name) and n.name not in rostered
    ]


def _assumed_fresh_warning(without_history: list[Nurse]) -> str | None:
    """Name every nurse whose last-off went unanswered (design 2026-08-20 §3).

    An unanswered nurse is stored as streak 0 — "walks in fresh" — which is the
    most permissive assumption available and, left silent, re-opens the
    >6-consecutive-day run H7 exists to prevent: a nurse who really worked five
    days can lawfully be handed six more. Skipping stays allowed (decision 7);
    surfaced where she signs, it can still be caught.
    """
    if not without_history:
        return None
    return i18n.translate("warn.assumed_fresh", g.lang).format(
        names=", ".join(n.name for n in without_history)
    )


def _week_warnings(
    conn: store.Connection, fac: ResolvedUnit, stored: store.StoredRoster
) -> list[str]:
    """The engine's advisory warnings for a stored week (spec §7).

    Derivable facts, recomputed from the stored grid on every view rather than
    persisted — weeks saved before the warnings section existed get them too,
    and the display can never disagree with the grid. One derivation, read by
    both the roster page and the sheet: a second copy is how a page ends up
    saying "legal" while the engine flagged a 51-hour week.

    Two of the facts are not in the grid alone and are re-derived from the
    stored weeks around it: the H9 seam flag (``_prev_saturday_full_for``) and
    the four overdue-rotation cadence facts (``service.cadence_facts_for``,
    the same computation generation ran) — without them the two overdue
    warnings return empty every time and never reach a user.
    """
    rn_names = {n.name for n in fac.nurses if n.rank == Rank.RN}
    srn_name = next((n.name for n in fac.nurses if n.rank == Rank.SRN), "")
    coverage = coverage_summary(
        stored.grid, rn_names, srn_name, STATUTORY_LIMITS.coverage_floor
    )
    cadence = service.cadence_facts_for(conn, fac.id, fac.nurses, stored.week_start)
    return generate_warnings(
        stored.grid,
        stored.weekly_hours,
        coverage,
        srn_name,
        rn_names,
        prev_saturday_full=_prev_saturday_full_for(conn, fac.id, stored.week_start),
        sunday_cycle_weeks=cadence.sunday_cycle_weeks,
        weeks_since_full_sunday=cadence.weeks_since_full_sunday,
        weekend_off_cycle_weeks=cadence.weekend_off_cycle_weeks,
        weeks_since_weekend_off=cadence.weeks_since_weekend_off,
    )


def _stored_roster_or_none(
    conn: store.Connection, department_id: int, week: datetime.date
) -> store.StoredRoster | None:
    """The saved roster for this week, or ``None`` when it has not been generated."""
    try:
        return store.load_roster(conn, department_id, week)
    except KeyError:
        return None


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


@bp.route("/facility/<name>/team")
@bp.route("/facility/<name>/d/<department>/team")
def team(name: str, department: str | None = None) -> str:
    """The facility's team on its own page — rank-grouped, with add/edit links.

    Lifted off the hub (which now just links here) so the hub stays focused on the
    one job — generating the week — instead of scrolling past the whole roster.

    ``?select=1`` re-renders the same list in selection mode — checkboxes in a
    form targeting the bulk remove — and ``&all=1`` renders every box
    pre-checked. Same server-rendered selection as the weeks page: no
    JavaScript, so it works on any phone (checklist §11).
    """
    conn = get_connection()
    fac = _resolve_department_or_404(name, department)
    preselect_all = request.args.get("all") == "1"
    weeks = store.list_roster_weeks(conn, fac.id)
    latest = store.load_roster(conn, fac.id, weeks[0]) if weeks else None
    facts = service.rotation_summary_for(conn, fac.id, fac.nurses, latest)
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


@bp.route("/facility/<name>/team/edit", methods=["GET", "POST"])
@bp.route("/facility/<name>/d/<department>/team/edit", methods=["GET", "POST"])
def team_edit(name: str, department: str | None = None) -> ResponseReturnValue:
    """Edit, add, and explicitly remove team members in one reviewed save."""
    conn = get_connection()
    fac = _resolve_department_or_404(name, department)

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
    return redirect(_unit_url("pages.team", fac))


@bp.route("/facility/<name>/team/delete", methods=["GET", "POST"])
@bp.route("/facility/<name>/d/<department>/team/delete", methods=["GET", "POST"])
def team_delete(name: str, department: str | None = None) -> ResponseReturnValue:
    """Remove several nurses from the team at once, after one confirm page.

    The same GET-confirm/POST-commit shape as :func:`weeks_delete`: the
    selection form submits by GET, so the choice arrives as repeated ``nurses``
    params, and the confirm page re-carries the surviving set as hidden fields
    for the POST. Names no longer on the team are dropped rather than erroring
    (they may have gone in another tab); an empty surviving selection bounces
    back with a flash, never an empty confirm. The POST removes in one
    transaction and audits/flash-counts what the database reports removed, not
    what the form claimed.

    Unlike a week, a person is not regenerable in one tap — so the confirm page
    also carries the two consequences she cannot see from the list: the
    carry-over streak reset (why :func:`store.rename_nurse` exists) and, when it
    applies, that the removal would leave no RN for the engine's H3 precheck.
    """
    conn = get_connection()
    fac = _resolve_department_or_404(name, department)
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


@bp.route("/facility/<name>/weeks")
@bp.route("/facility/<name>/d/<department>/weeks")
def weeks(name: str, department: str | None = None) -> str:
    """Every saved week for a facility, on its own page (lifted off the hub).

    ``?select=1`` re-renders the same list in selection mode — checkboxes in a
    form targeting the bulk delete — and ``&all=1`` renders every box
    pre-checked. Selection is server-rendered state, not JavaScript, so the
    flow works on any phone (checklist §11; spec 2026-07-16).
    """
    conn = get_connection()
    fac = _resolve_department_or_404(name, department)
    preselect_all = request.args.get("all") == "1"
    return render_template(
        "weeks.html",
        facility=fac,
        weeks=store.list_roster_weeks(conn, fac.id),
        select_mode=request.args.get("select") == "1" or preselect_all,
        preselect_all=preselect_all,
    )


@bp.route("/facility/<name>/week/<week>")
@bp.route("/facility/<name>/d/<department>/week/<week>")
def roster(name: str, week: str, department: str | None = None) -> ResponseReturnValue:
    """The old per-week roster page: now the sheet opened on that week.

    Kept routed, as a permanent redirect, so a bookmark or a printed link to a
    saved week still lands on it. A malformed date is still a clean 404.
    """
    fac = _resolve_department_or_404(name, department)
    week_start = _parse_week_or_404(week)
    return redirect(
        _unit_url("pages.sheet", fac, week=week_start.isoformat()), code=301
    )


def _prev_saturday_full_for(
    conn: store.Connection, department_id: int, week_start: datetime.date
) -> dict[str, bool]:
    """The H9 seam flag for view-time warnings (spec H9 amendment): was each
    nurse's Saturday a 7-7 in the immediately-prior stored week (grid index 6
    = Saturday). Mirrors ``app.service._seam_inputs_for``'s prev_saturday_full
    derivation, but read-only and tolerant of a missing prior week (a gap, or
    the department's first stored week) — the seam warning simply doesn't
    fire rather than raising.
    """
    try:
        prev = store.load_roster(
            conn, department_id, week_start - datetime.timedelta(days=7)
        )
    except KeyError:
        return {}
    return {name: sched[6] is ShiftState.FULL for name, sched in prev.grid.items()}


@bp.route("/facility/<name>/week/<week>/delete", methods=["GET", "POST"])
@bp.route("/facility/<name>/d/<department>/week/<week>/delete", methods=["GET", "POST"])
def roster_delete(
    name: str, week: str, department: str | None = None
) -> ResponseReturnValue:
    """Delete one saved week — and every week after it — after a confirm page.

    Weeks are planned strictly forward (decision 013): a later week was planned
    against this one's ending, so it cannot outlive it. The confirm page lists
    those later weeks before anything is deleted. Far less destructive than
    deleting a facility (weeks are regenerable), so a confirm page + CSRF is
    enough — no typed-name ritual. Redoing the first week reuses the streaks
    entered at team setup.
    """
    conn = get_connection()
    fac = _resolve_department_or_404(name, department)
    week_start = _parse_week_or_404(week)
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
        )

    deleted = service.delete_week_and_later(conn, fac.id, week_start)
    for deleted_week in deleted:
        _audit("roster.delete", fac.id, deleted_week)
    if len(deleted) == 1:
        flash(i18n.translate("flash.week_deleted", g.lang), "success")
    else:
        message = i18n.translate("flash.weeks_deleted", g.lang)
        flash(message.format(n=len(deleted)), "success")
    # The sheet opens on the next week to plan, which the delete just moved back.
    return redirect(_unit_url("pages.sheet", fac))


@bp.route("/facility/<name>/weeks/delete", methods=["GET", "POST"])
@bp.route("/facility/<name>/d/<department>/weeks/delete", methods=["GET", "POST"])
def weeks_delete(name: str, department: str | None = None) -> ResponseReturnValue:
    """Delete several saved weeks at once, after one confirm page (spec
    2026-07-16).

    The selection form on the weeks page submits via GET, so the selection
    arrives as repeated ``weeks`` query params — the same GET-confirm shape as
    the single-week delete; the confirm page re-carries the set as hidden
    fields for the POST. Malformed dates 404 (the `_parse_week_or_404`
    posture); weeks that don't exist are dropped rather than erroring (they
    may have been deleted in another tab); an empty surviving selection
    bounces back with a flash, never an empty confirm or an error page. Every
    week after the earliest pick is deleted too (decision 013) — the confirm
    page marks the ones she didn't pick, and the POST re-derives the set from
    the earliest pick rather than trusting the form. It deletes in one
    transaction and audits/flash-counts what the database reports deleted.
    """
    conn = get_connection()
    fac = _resolve_department_or_404(name, department)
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
    """The Privacy Policy — public (no login), so anyone can read it before signing
    up (checklist §6/§14). Owner-reviewed and published 2026-07-09; its last-updated
    date is a literal in the template and moves only when the text does."""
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
    """The signed-in owner's account home: their data rights and sign-out.

    Account-level actions (download my data, delete my account, sign out) live here
    on their own page — reached from the top bar — instead of being buried inside a
    single facility's settings, which conflated facility-scoped settings with
    account-wide actions. Login-gated like every private page; the email shown comes
    from the global template context (:func:`web.create_app`'s context processor).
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
    """Irreversibly delete the signed-in owner's account and ALL their data (§6/§13).

    GET shows a confirm page. POST runs the deletion only when the owner has typed
    their own account email (proving intent — a stray click or forged form cannot
    trigger it) on top of the standard CSRF token. The sequence, all server-side:

    1. Delete every facility (and its team + rosters) via
       :func:`store.delete_all_owner_data` — explicit belt-and-braces.
    2. Delete the Supabase Auth user via the GoTrue admin API, which *also*
       cascades the facilities (so step 1 is redundant-on-purpose, never wrong).
    3. Clear the Flask session and show the done page.

    If the auth-user delete fails (GoTrue unreachable), we surface a clear error
    and keep the session — the data rows are already gone, but the account row is
    not, so the nurse is told to retry rather than left in a half-deleted state.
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

    The user chooses how it is rostered: **One combined roster** (a clinic — the
    facility and its single department are created together) or **Separate
    departments** (a hospital — the facility is created empty and its
    departments, each with their own team, are added next). There is nothing
    to configure here since the 2026-07-14 standard-week ruling — the legal
    limits, including the staffing floor, are fixed in code and have no field
    (B1).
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
            # A hospital: create the empty facility; its departments are added next.
            facility_id = store.save_facility(
                get_connection(),
                _owner(),
                name,
                kind=store.FACILITY_KIND_DEPARTMENTAL,
            )
        else:
            # A clinic: the facility and its single department, created together.
            facility_id, _department_id = store.save_combined_facility(
                get_connection(), _owner(), name, []
            )
    except ValueError as exc:  # duplicate facility name / unknown owner
        return reshow(str(exc))

    _audit("facility.create", facility_id)
    flash(i18n.translate("flash.facility_created", g.lang), "success")
    if kind == store.FACILITY_KIND_DEPARTMENTAL:
        return redirect(url_for("pages.facility", name=name))  # departments landing
    return redirect(url_for("pages.sheet", name=name))  # the clinic's own register


@bp.route("/facility/<name>/departments/new", methods=["GET", "POST"])
def department_new(name: str) -> ResponseReturnValue:
    """Add a department (a roster unit) to a departmental facility.

    Only a departmental facility has departments to add; a combined facility *is*
    its single department, so this 404s there (turning a clinic into departments is
    a separate, later feature). Collects only the department name — the legal
    limits, including the staffing floor, are fixed in code and have no field,
    mirroring facility_new (B1).
    """
    conn = get_connection()
    facility_row = _load_facility_or_404(name)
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
    return redirect(url_for("pages.facility", name=facility_row.name))


@bp.route("/facility/<name>/settings")
@bp.route("/facility/<name>/d/<department>/settings")
def settings(name: str, department: str | None = None) -> str:
    """The department's standing facts — all read-only since the 2026-07-14
    standard-week ruling. The legal envelope is fixed in code; staffing per
    shift follows team size (everyone works the standard 40h week), so there
    is deliberately nothing to edit here (design §6) — except the one standing
    toggle below (short-staffed mode, rulings D2/D3), which does have a POST
    route of its own."""
    fac = _resolve_department_or_404(name, department)
    summary = team_summary(fac.nurses, STATUTORY_LIMITS.coverage_floor)
    needs_mode = summary.team_size < summary.min_team or summary.rn_count < 2
    return render_template(
        "settings.html",
        facility=fac,
        summary=summary,
        short_staffed=fac.parent.short_staffed,
        needs_mode=needs_mode,
    )


@bp.route("/facility/<name>/settings/short-staffed", methods=["POST"])
@bp.route("/facility/<name>/d/<department>/settings/short-staffed", methods=["POST"])
def settings_short_staffed(
    name: str, department: str | None = None
) -> ResponseReturnValue:
    """Flip the standing short-staffed declaration (rulings D2/D3).

    A settings-page form, POST-only — deliberately NOT a per-week button
    (alarm-fatigue ruling). The resolver's owner scoping is the authz."""
    conn = get_connection()
    fac = _resolve_department_or_404(name, department)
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


@bp.route("/facility/<name>/delete", methods=["GET", "POST"])
def facility_delete(name: str) -> ResponseReturnValue:
    """Delete a whole facility (building) and everything under it, after a
    typed-name confirm.

    A facility holds *every* department, its teams, and every saved roster, so
    deletion is guarded like account deletion: GET shows a confirm page; POST
    removes it only when the owner has re-typed the facility's own name (proving
    intent) on top of the standard CSRF token — a stray click or a forged
    cross-site form cannot trigger it. :func:`store.delete_facility` cascades every
    department (with its team and rosters). This operates on the **facility** id —
    combined and departmental alike are deleted the same way — so it never confuses
    the parallel department id sequence. On success we return to the facilities
    list, since the facility's pages are gone.
    """
    facility = _load_facility_or_404(name)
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


@bp.route("/facility/<name>/d/<department>/delete", methods=["GET", "POST"])
def department_delete(name: str, department: str) -> ResponseReturnValue:
    """Delete one department (a roster unit) of a departmental facility.

    A department holds its own team and every saved roster, so — like facility
    deletion — it is guarded by a typed-name confirm on top of the CSRF token. The
    nested URL means the resolver only reaches here for a *departmental* facility;
    a combined facility (which *is* its single department) 404s, mirroring
    :func:`department_new`. :func:`store.delete_department` cascades the ward's team
    and rosters. On success we return to the departments landing, since this ward's
    pages are gone.
    """
    fac = _resolve_department_or_404(name, department)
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
    return redirect(url_for("pages.facility", name=fac.parent.name))


# The legal ceiling on consecutive worked days (spec H7): a nurse can carry a
# streak of 0–6 into week one.
_MAX_CARRY_STREAK = 6


def _parse_carry_streak(value: str | None) -> int:
    """A carry-over streak (consecutive worked days) from a form value, clamped 0–6.

    Blank or non-numeric → 0 (a nurse currently on days off). Anything above the
    legal maximum of 6 is clamped to 6 — you cannot lawfully be past it. This is
    the single place the 0–6 bound is enforced (the store trusts its caller; the
    law itself lives in the engine), so every carry-over answer goes through it.
    """
    try:
        streak = int(value or 0)
    except ValueError:
        return 0
    return max(0, min(streak, _MAX_CARRY_STREAK))


def _streaks_from_last_off_form(
    facility: ResolvedUnit, form: Mapping[str, str]
) -> dict[str, int]:
    """Each answered nurse's derived streak from the last-off radios.

    Fields are named ``last_off:<nurse name>``; the radio value IS the streak
    (days before the seam Saturday), clamped by :func:`_parse_carry_streak`
    ("longer ago" posts 7 → the legal 6). Only answered nurses appear: an
    untouched radio group posts nothing, and that absence is meaningful — it
    is the "unanswered" state the sheet names in its warnings (solve time
    already treats a missing name as streak 0). Names not on the team have no
    field and are never read — foreign input can't slip in.
    """
    return {
        nurse.name: _parse_carry_streak(form[f"last_off:{nurse.name}"])
        for nurse in facility.nurses
        if f"last_off:{nurse.name}" in form
    }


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
    return _upcoming_sunday(datetime.date.today())


def _upcoming_sunday(day: datetime.date) -> datetime.date:
    """The next Sunday on or after ``day`` (``weekday()``: Mon=0 … Sun=6)."""
    return day + datetime.timedelta(days=(6 - day.weekday()) % 7)


def _seam_saturday(today: datetime.date) -> datetime.date:
    """The Saturday before the upcoming Sunday — the week-one seam (spec §10).

    "When was she last off?" is answered relative to the week the first roster
    joins onto. On a Sunday the seam is yesterday (the generated week starts
    today); any other day it is the Saturday closing the current week.
    """
    return _upcoming_sunday(today) - datetime.timedelta(days=1)


def _last_off_chips(
    seam: datetime.date, selected: int | None, lang: str
) -> list[dict[str, object]]:
    """Chip descriptors for the last-off picker, oldest first (design §2/§4).

    Chronological left → right toward the new week: "longer ago" (value 7 —
    :func:`_parse_carry_streak` clamps it to the legal 6, so no new parse
    logic exists), then Sun … Sat of the seam week. A chip's value IS the
    derived streak: days between that day off and the seam Saturday.
    """
    chips: list[dict[str, object]] = [
        {
            "value": 7,
            "day": i18n.translate("carry.longer_ago", lang),
            "date": "",
            "selected": False,  # stored streaks are 0-6; 7 never round-trips
        }
    ]
    day_names = i18n.day_names(lang)  # Sun-first, matching seam-6 … seam
    for i in range(7):
        chips.append(
            {
                "value": 6 - i,
                "day": day_names[i],
                "date": (seam - datetime.timedelta(days=6 - i)).strftime("%d %b"),
                "selected": selected == 6 - i,
            }
        )
    return chips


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
        parts = value.split("|")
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
        parts = value.split("|")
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
    """Emit a structured audit event for a successful mutation (§8 [T2]).

    A single funnel so every audited write logs the same shape: the acting owner
    (from :func:`_owner`), the facility id, the action verb, and the week when
    relevant — identifiers only, never a nurse name or facility name. Log-based
    for now; a DB-backed audit table is a deliberate follow-up.
    """
    log_audit(
        action=action,
        owner_id=_owner(),
        facility_id=facility_id,
        week=week.isoformat() if week is not None else None,
    )


def _load_facility_or_404(name: str) -> store.StoredFacility:
    """Load the parent facility (building) by name, or abort with a 404.

    Returns the facility itself — its ``kind`` decides whether the flat URL shows
    the departments landing (departmental) or opens the register (combined).
    """
    try:
        return store.load_facility_by_name(get_connection(), _owner(), name)
    except KeyError:
        abort(404, f"No facility named {name!r}.")


def _resolve_department_or_404(
    name: str, department: str | None = None
) -> ResolvedUnit:
    """Resolve a facility (and optional department) name to a roster unit, or 404.

    The single resolver behind every unit view. It enforces that a facility is
    addressed only the way its kind allows, so a stale bookmark can never cross
    wires:

    - **combined** facility at a *flat* URL (``department is None``) → its sole
      department;
    - **departmental** facility at a *nested* URL (``department`` given) → that
      named department;
    - any kind/URL mismatch → 404: a departmental facility has no single unit at
      the flat URL, and a combined facility has no named departments.
    """
    conn = get_connection()
    try:
        facility = store.load_facility_by_name(conn, _owner(), name)
    except KeyError:
        abort(404, f"No facility named {name!r}.")

    if department is None:
        if facility.kind != store.FACILITY_KIND_COMBINED:
            abort(404, f"Facility {name!r} rosters by department — pick one.")
        departments = store.list_departments(conn, facility.id)
        if not departments:  # a combined facility always has its one department
            abort(404, f"No department in facility {name!r}.")
        return ResolvedUnit(store.load_department(conn, departments[0][0]), facility)

    if facility.kind != store.FACILITY_KIND_DEPARTMENTAL:
        abort(404, f"Facility {name!r} has a single combined roster.")
    for dept_id, dept_name in store.list_departments(conn, facility.id):
        if dept_name == department:
            return ResolvedUnit(store.load_department(conn, dept_id), facility)
    abort(404, f"No department named {department!r} in facility {name!r}.")


def _parse_week_or_404(week: str) -> datetime.date:
    """Parse an ISO date from the URL, or 404 on a malformed one."""
    try:
        return datetime.date.fromisoformat(week)
    except ValueError:
        abort(404, f"{week!r} is not a valid date (use YYYY-MM-DD).")
