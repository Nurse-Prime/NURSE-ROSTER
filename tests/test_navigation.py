"""The app's navigation frame (design 2026-12-16-app-navigation, decision 044).

Every signed-in page says where you are: Home names itself, and every page of
a roster unit carries the unit header (an up link and the unit's name) and the
four-item bar with exactly one item lit.
"""

import re
from pathlib import Path

import pytest
from flask.testing import FlaskClient

import web
from tests.conftest import _run, facility_path, someone_elses_ward, unit_path
from tests.seed import SEED_WEEK

_STATIC = Path(web.__file__).resolve().parent / "static"


def _tag(body: str, cls: str) -> str:
    """The first opening tag carrying class ``cls``, whitespace collapsed."""
    match = re.search(rf'<[a-z]+\s[^>]*class="{cls}"[^>]*>', body)
    assert match, f"no element with class {cls!r}"
    return " ".join(match.group(0).split())


def _lit(body: str) -> list[str]:
    """The hrefs of the links marked as the current page."""
    tags = re.findall(r"<a\s[^>]*>", body)
    return [
        re.search(r'href="([^"]+)"', tag).group(1)  # type: ignore[union-attr]
        for tag in tags
        if 'aria-current="page"' in tag
    ]


def _make_departmental(client: FlaskClient, facility: str, *wards: str) -> None:
    """Create a departmental facility and add the named wards."""
    client.post("/facility/new", data={"name": facility, "kind": "departmental"})
    for ward in wards:
        client.post(
            f"{facility_path(client, facility)}/departments/new", data={"name": ward}
        )


def test_home_says_home(client: FlaskClient) -> None:
    """The start page names itself, in the tab and on the page; no unit bar."""
    body = client.get("/").get_data(as_text=True)
    assert "<title>Home &mdash; Off-On Duty</title>" in body
    assert '<p class="page-label">Home</p>' in body
    assert "unit-nav" not in body  # no unit chosen yet, so no bar


def test_account_is_a_button(client: FlaskClient) -> None:
    """Account is a bordered button, not a grey underlined link."""
    body = client.get("/").get_data(as_text=True)
    assert 'href="/account"' in _tag(body, "btn-account")


# --- the unit frame (Task 2) -------------------------------------------------


def test_register_has_header_and_bar(client: FlaskClient) -> None:
    """The register names its unit, goes up to Home, and lights Register."""
    body = client.get("/d/1/sheet").get_data(as_text=True)
    header = body.split('<header class="unit-header no-print"')[1].split("</header>")[0]
    assert "Aranos" in header
    assert 'href="/"' in _tag(body, "unit-up") and "Home" in header
    assert 'class="unit-nav no-print"' in body
    for href in ("/d/1/sheet", "/d/1/team", "/d/1/weeks", "/d/1/menu"):
        assert f'href="{href}"' in body, href
    assert _lit(body) == ["/d/1/sheet"]
    assert "sheet-nav" not in body  # the old bottom link row is gone


def test_menu_lists_settings_first(client: FlaskClient) -> None:
    """Everything else lives in the Menu, Settings leading."""
    resp = client.get("/d/1/menu")
    body = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert _lit(body) == ["/d/1/menu"]
    assert body.index('href="/d/1/settings"') < body.index('href="/account"')
    assert 'action="/logout"' in body
    assert "/language/af" in body and 'href="/privacy"' in body
    # "All facilities" goes Home; its link is in the menu body, not just the header.
    menu = body.split('class="menu-list"', 1)[1]
    assert 'href="/"' in menu


def test_menu_month_row_follows_the_setting(client: FlaskClient) -> None:
    """Month is offered only when the monthly view is on (decision 043)."""
    assert 'href="/d/1/month"' not in client.get("/d/1/menu").get_data(as_text=True)
    client.post("/d/1/settings/monthly-view", data={"enabled": "1"})
    assert 'href="/d/1/month"' in client.get("/d/1/menu").get_data(as_text=True)


def test_menu_last_off_row_only_for_never_rostered(
    client: FlaskClient, db: str
) -> None:
    """The last-off answers are offered while someone has never been rostered."""
    assert "/d/1/last-off" not in client.get("/d/1/menu").get_data(as_text=True)
    assert _run(db, "add-nurse", "Aranos", "New", "--rank", "EN") == 0
    assert "/d/1/last-off" in client.get("/d/1/menu").get_data(as_text=True)


def test_menu_is_owner_scoped(client: FlaskClient) -> None:
    """Another account's unit has no menu for you."""
    _other, department_id = someone_elses_ward(client)
    assert client.get(f"/d/{department_id}/menu").status_code == 404


def test_ward_goes_up_to_its_facility(client: FlaskClient) -> None:
    """A ward's up link and menu lead to its facility's ward list; a combined
    facility's menu offers no other wards."""
    _make_departmental(client, "KH", "ICU")
    ward, fac = unit_path(client, "KH", "ICU"), facility_path(client, "KH")
    body = client.get(f"{ward}/sheet").get_data(as_text=True)
    assert f'href="{fac}"' in _tag(body, "unit-up")
    menu = client.get(f"{ward}/menu").get_data(as_text=True)
    assert f'href="{fac}"' in menu and "Other departments in KH" in menu
    assert "Other departments" not in client.get("/d/1/menu").get_data(as_text=True)


def test_phone_bar_lifts_the_sticky_bars() -> None:
    """On a phone the register's action bar and the bulk bar sit above the nav."""
    css = (_STATIC / "style.css").read_text()
    assert ".has-unit-nav .sheet-bar" in css
    assert ".has-unit-nav .bulk-bar" in css


# --- every unit page on the frame (Task 3) ------------------------------------

_SECTION_HREF = {
    "register": "/d/1/sheet",
    "team": "/d/1/team",
    "weeks": "/d/1/weeks",
    "menu": "/d/1/menu",
}
_WEEK = SEED_WEEK.isoformat()


@pytest.mark.parametrize(
    ("path", "section", "up"),
    [
        ("/d/1/team", "team", "/"),
        ("/d/1/team/edit", "team", "/d/1/team"),
        ("/d/1/weeks", "weeks", "/"),
        ("/d/1/month", "weeks", "/d/1/sheet"),
        ("/d/1/settings", "menu", "/d/1/menu"),
        (f"/d/1/week/{_WEEK}/delete", "weeks", f"/d/1/sheet?week={_WEEK}"),
    ],
)
def test_unit_page_is_on_the_frame(
    client: FlaskClient, path: str, section: str, up: str
) -> None:
    """Each page lights its section, goes up to its parent, and has no old
    Back link — the installed app has no browser back to fall back on."""
    client.post("/d/1/settings/monthly-view", data={"enabled": "1"})
    resp = client.get(path)
    body = resp.get_data(as_text=True)
    assert resp.status_code == 200, path
    assert _lit(body) == [_SECTION_HREF[section]]
    assert f'href="{up}"' in _tag(body, "unit-up")
    assert 'class="back-link' not in body


# --- the departments list (Task 4) ---------------------------------------------


def test_department_list_has_header_without_bar(client: FlaskClient) -> None:
    """A departmental facility's front door names it and goes up to Home; no
    department is chosen yet, so there is no bar."""
    _make_departmental(client, "KH", "ICU")
    body = client.get(facility_path(client, "KH")).get_data(as_text=True)
    assert 'href="/"' in _tag(body, "unit-up")
    header = body.split('<header class="unit-header no-print"')[1].split("</header>")[0]
    assert "KH" in header
    assert "unit-nav" not in body
    assert "<h1>Departments</h1>" in body


def test_phone_bar_never_covers_a_focused_field() -> None:
    """Every unit page, not only the register, keeps a focused element clear of
    the fixed bar when the browser scrolls it into view."""
    css = (_STATIC / "style.css").read_text()
    assert "html:has(body.has-unit-nav)" in css


def test_register_names_its_unit_once_on_screen(client: FlaskClient) -> None:
    """The header names the unit on screen; the register's own name line is kept
    for the printed sheet only, so the screen does not say "Aranos" twice."""
    body = client.get("/d/1/sheet").get_data(as_text=True)
    assert '<p class="muted print-only">Aranos</p>' in body
