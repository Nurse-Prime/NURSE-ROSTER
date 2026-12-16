"""The Settings page reads as rows, not paragraphs (design 2026-12-17-settings-rows).

Facts are a labelled list, each option is a switch that shows its state, the
long explanations sit behind "How it works", and the indirect-supervision
condition stays visible (Primus's 2026-07-17 condition for short-staffed mode).
"""

import re

from flask.testing import FlaskClient
from markupsafe import escape

from web import i18n


def _switches(body: str) -> dict[str, str]:
    """Each switch's label id → its aria-checked value."""
    found = re.findall(
        r'<button[^>]*role="switch"[^>]*aria-checked="(true|false)"'
        r'[^>]*aria-labelledby="([^"]+)"',
        " ".join(body.split()),
    )
    return {label: checked for checked, label in found}


def _outside_details(body: str) -> str:
    """The page with every <details> block removed."""
    return re.sub(r"<details.*?</details>", "", body, flags=re.S)


def test_team_facts_are_a_list(client: FlaskClient) -> None:
    """The team card is label/value rows, not a sentence."""
    body = client.get("/d/1/settings").get_data(as_text=True)
    facts = body.split('<dl class="settings-facts">')[1].split("</dl>")[0]
    for label in (
        "Team",
        "Staff per shift",
        "Legal minimum",
        "Hours &amp; days in a row",
    ):
        assert f"<dt>{label}</dt>" in facts, label
    assert "<dd>Set by law</dd>" in facts
    assert "staffs about" not in body  # the old paragraph


def test_options_are_switches_showing_their_state(client: FlaskClient) -> None:
    """Both settings start off; turning one on flips only its switch."""
    assert _switches(client.get("/d/1/settings").get_data(as_text=True)) == {
        "short-staffed-label": "false",
        "monthly-view-label": "false",
    }
    client.post("/d/1/settings/monthly-view", data={"enabled": "1"})
    assert _switches(client.get("/d/1/settings").get_data(as_text=True)) == {
        "short-staffed-label": "false",
        "monthly-view-label": "true",
    }


def test_long_explanations_sit_behind_how_it_works(client: FlaskClient) -> None:
    """The paragraphs are still there, one tap away, not on the page face."""
    body = client.get("/d/1/settings").get_data(as_text=True)
    for key in ("short_staffed.explain", "monthly_view.explain"):
        text = str(escape(i18n._CATALOG[key]["en"]))
        assert text in body, key
        assert text not in _outside_details(body), key


def test_supervision_condition_is_never_hidden(client: FlaskClient) -> None:
    """The indirect-supervision rule is visible next to the switch, never only
    inside "How it works"."""
    body = client.get("/d/1/settings").get_data(as_text=True)
    condition = str(escape(i18n._CATALOG["short_staffed.condition"]["en"]))
    assert condition in _outside_details(body)
