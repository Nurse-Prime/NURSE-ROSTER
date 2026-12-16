"""The app's navigation frame (design 2026-12-16-app-navigation, decision 044).

Every signed-in page says where you are: Home names itself, and every page of
a roster unit carries the unit header (an up link and the unit's name) and the
four-item bar with exactly one item lit.
"""

import re

from flask.testing import FlaskClient


def _tag(body: str, cls: str) -> str:
    """The first opening tag carrying class ``cls``, whitespace collapsed."""
    match = re.search(rf'<[a-z]+\s[^>]*class="{cls}"[^>]*>', body)
    assert match, f"no element with class {cls!r}"
    return " ".join(match.group(0).split())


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
