"""Tests for web.i18n — the translation catalog and lookup helpers.

Pure unit tests (no Flask). They guard the two things that quietly rot: a catalog
entry missing a language, and the fallback chain (language → English → the key).
"""

from web import i18n


def test_every_catalog_entry_has_all_supported_languages() -> None:
    # A missing/blank translation in any supported language is a real gap, not a
    # silent English fallback — catch it here.
    for key, entry in i18n._CATALOG.items():
        for code in i18n.LANGUAGES:
            assert entry.get(code), f"catalog key {key!r} is missing {code!r}"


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


def test_carry_over_picker_copy_exists_in_both_languages() -> None:
    for key in (
        "carry.title",
        "carry.longer_ago",
        "carry.intro_pre",
        "carry.intro_vital",
        "carry.intro_post",
        "carry.caption_one",
        "carry.caption_many",
        "carry.unanswered",
        "carry.save_progress",
        "field.last_off",
    ):
        assert i18n.translate(key, "en") != key
        assert i18n.translate(key, "af") != key
