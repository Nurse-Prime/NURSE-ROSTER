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
