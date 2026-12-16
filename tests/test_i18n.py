"""Tests for web.i18n — the translation catalog and lookup helpers.

Pure unit tests (no Flask). They guard the two things that quietly rot: a catalog
entry missing a language, and the fallback chain (language → English → the key).
"""

import ast
import re
from pathlib import Path
from typing import TYPE_CHECKING

from web import i18n

if TYPE_CHECKING:
    from app.service import NurseRotationSummary


def test_every_catalog_entry_has_all_supported_languages() -> None:
    # A missing/blank translation in any supported language is a real gap, not a
    # silent English fallback — catch it here.
    for key, entry in i18n._CATALOG.items():
        for code in i18n.LANGUAGES:
            assert entry.get(code), f"catalog key {key!r} is missing {code!r}"


# Afrikaans "sy" is also "its": these keys use it for a facility or a
# department ("sy span" — its team), never for a nurse.
_AF_SY_MEANS_ITS = {
    "facility_delete.note",
    "facility_delete.warning",
    "department_delete.note",
    "department_delete.warning",
}


def test_no_copy_assumes_a_nurse_is_a_woman() -> None:
    # Some nurses are men. The copy names the nurse, or says "the nurse",
    # rather than "she" or "he".
    english = re.compile(r"\b(she|her|hers|herself|he|him|his|himself)\b", re.I)
    afrikaans = re.compile(r"\b(sy|haar|hy|hom)\b", re.I)
    for key, entry in i18n._CATALOG.items():
        assert not english.search(entry["en"]), key
        if key not in _AF_SY_MEANS_ITS:
            assert not afrikaans.search(entry["af"]), key


def test_day_names_cover_the_week_in_every_language() -> None:
    for code in i18n.LANGUAGES:
        assert len(i18n.day_names(code)) == 7


def test_translate_prefers_language_then_english_then_key() -> None:
    # Uses a key whose languages genuinely differ (the brand name is the same in
    # both, so it can't demonstrate language preference).
    assert i18n.translate("lang.label", "af") == "Taal"
    assert i18n.translate("lang.label", "zz") == "Language"  # unknown lang → English
    assert i18n.translate("no.such.key", "en") == "no.such.key"  # unknown key → key


def test_normalise_lang_rejects_unknown_codes() -> None:
    assert i18n.normalise_lang("af") == "af"
    assert i18n.normalise_lang("zz") == i18n.DEFAULT_LANG
    assert i18n.normalise_lang(None) == i18n.DEFAULT_LANG


# ---------------------------------------------------------------------------
# Refusal reasons: the engine's reason_key re-rendered in the reader's language
# (first-external-user finding, 2026-07-16). Engine English is the fallback.
# ---------------------------------------------------------------------------


def test_every_engine_reason_key_has_translations() -> None:
    """Drift guard: a new engine refusal kind must land with EN+AF copy.
    solo_collision is the documented exception — its story is composed
    clause-by-clause in the engine and falls back to English for now."""
    from engine.model import REASON_KEYS

    for key in REASON_KEYS - {"solo_collision"}:
        entry = i18n._CATALOG.get(f"infeasible.reason.{key}")
        assert entry is not None, f"missing catalog entry for {key}"
        for code in i18n.LANGUAGES:
            assert entry.get(code), f"missing {code!r} copy for {key}"


def test_infeasible_reason_renders_params_in_both_languages() -> None:
    import datetime

    from engine.model import InfeasibleResult

    result = InfeasibleResult(
        reason="engine english",
        failing_constraint="H3",
        failing_day=datetime.date(2026, 7, 20),  # a Monday
        reason_key="no_rn_on_day_carry",
        reason_params={"nurses": ["RN_1", "RN_2"]},
    )
    en = i18n.infeasible_reason(result, "en")
    assert "RN_1, RN_2" in en
    assert i18n.day_names("en")[1] in en  # the day rendered, not a placeholder
    af = i18n.infeasible_reason(result, "af")
    assert "RN_1, RN_2" in af
    assert af != en


def test_infeasible_reason_falls_back_to_engine_english() -> None:
    from engine.model import InfeasibleResult

    result = InfeasibleResult(
        reason="the engine's composed story",
        failing_constraint="H7+H8",
        failing_day=None,
        reason_key="solo_collision",
        reason_params={"nurse": "EN_4", "others": []},
    )
    assert i18n.infeasible_reason(result, "af") == "the engine's composed story"


def test_format_day_uses_localised_day_name() -> None:
    import datetime

    monday = datetime.date(2026, 7, 20)
    assert i18n.format_day(monday, "en").startswith(i18n.day_names("en")[1])
    assert i18n.format_day(monday, "af").startswith(i18n.day_names("af")[1])


# ---------------------------------------------------------------------------
# Team-page rotation summary: app.service.NurseRotationSummary's structural
# facts rendered into the reader's language (2026-09-12 — the 2026-09-10
# feature shipped these as hardcoded English sentences, bypassing i18n).
# ---------------------------------------------------------------------------


def _rotation_summary(**overrides: object) -> "NurseRotationSummary":
    from app.service import NurseRotationSummary

    defaults: dict[str, object] = dict(
        double_pay_weeks=4,
        double_pay_hours=0,
        double_pay_behind_hours=None,
        double_pay_self_requested_misses=0,
        weekend_count=0,
        weekend_overdue_weeks=None,
        weekend_cycle_weeks=None,
        weekend_teed_up=False,
    )
    defaults.update(overrides)
    return NurseRotationSummary(**defaults)  # type: ignore[arg-type]


def test_rotation_summary_text_on_track_shows_raw_counts_in_both_languages() -> None:
    summary = _rotation_summary(double_pay_hours=28, weekend_count=3)
    en = i18n.rotation_summary_text(summary, "en")
    assert en.double_pay_line == "Sunday and public-holiday hours (last 4 weeks): 28h"
    assert en.double_pay_note is None
    assert en.weekend_line == "Full weekends off (last 6 months): 3"
    assert en.weekend_note is None
    af = i18n.rotation_summary_text(summary, "af")
    assert af.double_pay_line != en.double_pay_line
    assert af.weekend_line != en.weekend_line
    assert af.double_pay_note is None
    assert af.weekend_note is None


def test_double_pay_line_says_one_week_in_the_singular() -> None:
    summary = _rotation_summary(double_pay_weeks=1, double_pay_hours=6)
    en = i18n.rotation_summary_text(summary, "en")
    assert en.double_pay_line == "Sunday and public-holiday hours (last 1 week): 6h"
    af = i18n.rotation_summary_text(summary, "af")
    assert "1 week)" in af.double_pay_line


def test_rotation_summary_text_behind_localises() -> None:
    summary = _rotation_summary(double_pay_behind_hours=22)
    en = i18n.rotation_summary_text(summary, "en")
    assert en.double_pay_note == (
        "22h behind this team's fair share of Sunday and public-holiday "
        "hours — the next ones go to whoever is furthest behind."
    )
    af = i18n.rotation_summary_text(summary, "af")
    assert af.double_pay_note is not None
    assert af.double_pay_note != en.double_pay_note
    assert "22" in af.double_pay_note


def test_rotation_summary_text_behind_names_self_requested_cause() -> None:
    summary = _rotation_summary(
        double_pay_behind_hours=22, double_pay_self_requested_misses=3
    )
    en = i18n.rotation_summary_text(summary, "en")
    assert en.double_pay_note is not None
    assert en.double_pay_note.endswith(
        " Asked to be off on 3 Sundays or public holidays in that time."
    )
    af = i18n.rotation_summary_text(summary, "af")
    assert af.double_pay_note is not None and "3" in af.double_pay_note


def test_rotation_summary_text_weekend_overdue_not_teed_up_localises() -> None:
    summary = _rotation_summary(weekend_overdue_weeks=5, weekend_cycle_weeks=3)
    en = i18n.rotation_summary_text(summary, "en")
    assert en.weekend_note == (
        "Hasn't had a full weekend off in 5 weeks — most nurses on this "
        "team get one about every 3 weeks."
    )
    af = i18n.rotation_summary_text(summary, "af")
    assert af.weekend_note is not None
    assert af.weekend_note != en.weekend_note
    assert "5" in af.weekend_note and "3" in af.weekend_note


def test_rotation_summary_text_weekend_teed_up_localises() -> None:
    summary = _rotation_summary(
        weekend_overdue_weeks=5, weekend_cycle_weeks=3, weekend_teed_up=True
    )
    en = i18n.rotation_summary_text(summary, "en")
    assert en.weekend_note == (
        "Resting this Friday and Saturday — if the week allows, also off "
        "next Sunday and Monday, completing a full weekend."
    )
    af = i18n.rotation_summary_text(summary, "af")
    assert af.weekend_note is not None
    assert af.weekend_note != en.weekend_note


def test_carry_over_picker_copy_exists_in_both_languages() -> None:
    for key in (
        "carry.longer_ago",
        "carry.of",
        "carry.new_or_leave",
        "carry.back_link",
        "carry.save",
        "field.last_off",
        "step.team",
        "step.last_off",
        "step.next_week",
        "last_off.title",
        "last_off.before_first",
        "last_off.up_to",
        "sheet.planning_heading",
        "flash.last_off_saved",
    ):
        assert i18n.translate(key, "en") != key
        assert i18n.translate(key, "af") != key
    for gone in ("carry.skip_her", "carry.back"):
        assert i18n.translate(gone, "en") == gone


# Keys the interface builds at render time rather than writing out in full, so
# the literal never appears in a template or view. Each pattern names where.
_DYNAMIC_KEYS = (
    re.compile(r"^infeasible\.reason\."),  # i18n.infeasible_reason, by reason_key
    re.compile(r"^error\.page\.\w+\.title$"),  # error.html: message_key ~ '.title'
    re.compile(r"^landing\.faq\.[qa]\d+$"),  # landing.html: 'landing.faq.q' ~ n
    re.compile(r"^leave\.code\.\w+$"),  # display.cell_style + sheet.html, by kind
    re.compile(r"^facilities\.status\.\w+$"),  # facilities.html, by planning status
)


def _interface_source() -> str:
    """Every file that can name a catalog key, minus the catalog itself."""
    web_dir = Path(i18n.__file__).resolve().parent
    catalog = ast.parse(Path(i18n.__file__).read_text())
    node = next(
        n
        for n in catalog.body
        if isinstance(n, ast.AnnAssign) and getattr(n.target, "id", "") == "_CATALOG"
    )
    i18n_lines = Path(i18n.__file__).read_text().splitlines()
    outside_catalog = i18n_lines[: node.lineno - 1] + i18n_lines[node.end_lineno :]
    others = [
        p.read_text()
        for p in web_dir.rglob("*")
        if p.suffix in {".py", ".html", ".js"} and p.name != "i18n.py"
    ]
    return "\n".join(outside_catalog + others)


def test_every_catalog_key_is_used_by_the_interface() -> None:
    """A key nothing renders is dead copy — in two languages — that a reviewer
    would still proof-read. Retiring a page must take its keys with it."""
    source = _interface_source()
    unused = [
        key
        for key in i18n._CATALOG
        if f'"{key}"' not in source
        and f"'{key}'" not in source
        and not any(pattern.match(key) for pattern in _DYNAMIC_KEYS)
    ]
    assert unused == []
