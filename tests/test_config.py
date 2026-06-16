"""Tests for the production configuration guard (build-plan P4).

The rule under test: locally everything has a safe default, but a process
started with ``ENV=production`` must name every secret explicitly or refuse to
boot — a deploy can never silently run on the publicly-known dev values.
"""

import pytest

from web import create_app

_REQUIRED = (
    "SECRET_KEY",
    "DATABASE_URL",
    "SUPABASE_URL",
    "SUPABASE_ANON_KEY",
    # The account-deletion path calls the GoTrue admin API with this — it must be
    # set explicitly in production, never falling back to the local demo key (§13).
    "SUPABASE_SERVICE_ROLE_KEY",
)


def _set_all(monkeypatch: pytest.MonkeyPatch, dsn: str) -> None:
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("SECRET_KEY", "a-real-production-key")
    monkeypatch.setenv("DATABASE_URL", dsn)
    monkeypatch.setenv("SUPABASE_URL", "http://127.0.0.1:54321")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "a-real-anon-key")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "a-real-service-role-key")


def test_production_with_all_secrets_boots(
    monkeypatch: pytest.MonkeyPatch, dsn: str
) -> None:
    _set_all(monkeypatch, dsn)
    app = create_app()
    assert app.secret_key == "a-real-production-key"


@pytest.mark.parametrize("missing", _REQUIRED)
def test_production_missing_any_secret_refuses_to_boot(
    monkeypatch: pytest.MonkeyPatch, dsn: str, missing: str
) -> None:
    _set_all(monkeypatch, dsn)
    monkeypatch.delenv(missing)
    with pytest.raises(RuntimeError, match=missing):
        create_app()


def test_local_run_needs_no_environment(
    monkeypatch: pytest.MonkeyPatch, dsn: str
) -> None:
    """Without ENV=production, a fresh checkout boots on local defaults."""
    for name in ("ENV", *_REQUIRED):
        monkeypatch.delenv(name, raising=False)
    app = create_app(dsn)
    assert app.config["DATABASE_URL"] == dsn
