"""Read-only pages for the web interface (build-plan W1).

Three views — the facilities list, one facility's team + saved weeks, and a single
week's visual roster grid. Each is the thinnest possible handler: load via
:mod:`app.store`, hand the data to a template. No SQL and no scheduling logic live
here, exactly as in :mod:`app.cli`. An unknown facility, bad date, or unsaved week
becomes a clean 404 — never a stack trace.
"""

import datetime

from flask import Blueprint, abort, render_template

from app import store
from web.db import get_connection
from web.display import legend, roster_rows

bp = Blueprint("pages", __name__)

_DAY_NAMES: tuple[str, ...] = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")


@bp.route("/")
def facilities() -> str:
    """Home page: every stored facility, as tappable links."""
    conn = get_connection()
    return render_template("facilities.html", facilities=store.list_facilities(conn))


@bp.route("/facility/<name>")
def facility(name: str) -> str:
    """One facility: its team and the weeks it has saved rosters for."""
    conn = get_connection()
    fac = _load_facility_or_404(name)
    weeks = store.list_roster_weeks(conn, fac.id)
    return render_template("facility.html", facility=fac, weeks=weeks)


@bp.route("/facility/<name>/week/<week>")
def roster(name: str, week: str) -> str:
    """One saved week for a facility, rendered as the visual grid."""
    conn = get_connection()
    fac = _load_facility_or_404(name)
    week_start = _parse_week_or_404(week)
    try:
        stored = store.load_roster(conn, fac.id, week_start)
    except KeyError:
        abort(404, f"No saved roster for the week of {week}.")
    return render_template(
        "roster.html",
        facility=fac,
        roster=stored,
        days=[
            (name, (week_start + datetime.timedelta(days=i)).day)
            for i, name in enumerate(_DAY_NAMES)
        ],
        rows=roster_rows(stored.grid, stored.weekly_hours),
        legend=legend(),
    )


def _load_facility_or_404(name: str) -> store.StoredFacility:
    """Load a facility by name, or abort with a 404 the user can understand."""
    try:
        return store.load_facility_by_name(get_connection(), name)
    except KeyError:
        abort(404, f"No facility named {name!r}.")


def _parse_week_or_404(week: str) -> datetime.date:
    """Parse an ISO date from the URL, or 404 on a malformed one."""
    try:
        return datetime.date.fromisoformat(week)
    except ValueError:
        abort(404, f"{week!r} is not a valid date (use YYYY-MM-DD).")
