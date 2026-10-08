"""Tests for the production configuration guard (build-plan P4).

The rule under test: locally everything has a safe default, but a process
started with ``ENV=production`` must name every secret explicitly or refuse to
boot — a deploy can never silently run on the publicly-known dev values.
"""

import pytest

import web
from engine.config import STATUTORY_LIMITS, LegalLimits
from tests.conftest import MIGRATIONS, apply_migration, scratch_database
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
    """Set every secret a production boot requires.

    The paired test then unsets them one at a time to prove the app refuses to
    start on a missing one — a deploy must never silently fall back to
    development defaults (checklist §5/§12).
    """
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
    for name in ("ENV", "RENDER", *_REQUIRED):
        monkeypatch.delenv(name, raising=False)
    app = create_app(dsn)
    assert app.config["DATABASE_URL"] == dsn


def test_render_counts_as_production_even_without_env(
    monkeypatch: pytest.MonkeyPatch, dsn: str
) -> None:
    """Detection fails closed (decision 012): Render always sets RENDER=true,
    so a deploy that forgot ENV=production still refuses to boot on the
    publicly-known dev session key — which would let anyone forge a login."""
    _set_all(monkeypatch, dsn)
    monkeypatch.delenv("ENV")
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.delenv("SECRET_KEY")
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app()


def test_render_with_every_secret_boots_hardened(
    monkeypatch: pytest.MonkeyPatch, dsn: str
) -> None:
    _set_all(monkeypatch, dsn)
    monkeypatch.delenv("ENV")
    monkeypatch.setenv("RENDER", "true")
    app = create_app()
    assert app.config["SESSION_COOKIE_SECURE"] is True


def test_production_refuses_the_development_session_key(
    monkeypatch: pytest.MonkeyPatch, dsn: str
) -> None:
    """Setting SECRET_KEY to the in-repo dev value is as bad as not setting it."""
    _set_all(monkeypatch, dsn)
    monkeypatch.setenv("SECRET_KEY", web._DEV_SECRET_KEY)
    with pytest.raises(RuntimeError, match="development"):
        create_app()


# ---------------------------------------------------------------------------
# The boot-time schema check (decision 023): a deploy whose migration never
# reached the database must fail to start, not fail every request.
# ---------------------------------------------------------------------------


def test_boot_refuses_a_database_behind_the_code(admin_dsn: str) -> None:
    """Under gunicorn --preload the factory runs in the master, so this refusal
    marks the deploy failed and the host keeps the previous version serving —
    instead of every signed-in page failing, as on 2026-10-07."""
    before_identity = sorted(
        p.name for p in MIGRATIONS.glob("*.sql") if p.name < "20261007"
    )
    with scratch_database(admin_dsn, "roster_boot_test") as (conn, scratch_dsn):
        for migration in before_identity:
            apply_migration(conn, migration)
        with pytest.raises(RuntimeError, match="nurse.active"):
            create_app(scratch_dsn)


def test_boot_check_is_an_explicit_opt_out_for_an_offline_database() -> None:
    """A test building an app around an unreachable address says so; nothing
    is connected to at boot."""
    app = create_app("postgresql://nobody@127.0.0.1:1/none", verify_database=False)
    assert app.config["DATABASE_URL"].endswith("/none")


# ---------------------------------------------------------------------------
# engine.config.LegalLimits — the statutory envelope, including the staffing
# floor since the 2026-07-14 standard-week ruling (Task 3 of the
# standard-week-law plan: FacilityConfig is gone, the floor is fixed law).
# ---------------------------------------------------------------------------


def test_legal_limits_default_floor_is_three() -> None:
    """H4's floor defaults to 3 — the fixed law, not a per-facility setting."""
    assert LegalLimits().coverage_floor == 3


def test_statutory_limits_is_the_plain_default_instance() -> None:
    """STATUTORY_LIMITS carries every default: nothing weakens the law by default."""
    assert STATUTORY_LIMITS == LegalLimits()
    assert STATUTORY_LIMITS.weekly_hours_cap == 60
    assert STATUTORY_LIMITS.max_consecutive_days == 6
    assert STATUTORY_LIMITS.coverage_floor == 3


def test_legal_limits_floor_is_overridable_for_tests() -> None:
    """A test may still construct a tighter/looser floor (the documented
    test-only override path — see tests/conftest.py's make_input)."""
    assert LegalLimits(coverage_floor=1).coverage_floor == 1
