"""Smoke + integration tests for the CLI (A4).

These drive app.cli.main exactly as the terminal would (argument lists in,
exit code out, text captured) to prove each command runs and the full
build-a-team -> generate -> show flow works end to end on the real (local
Supabase) Postgres database, truncated per test.
"""

import psycopg
import pytest

from app import cli
from engine import SolverTimedOut

_SUNDAY = "2026-05-31"  # matches conftest.TEST_WEEK_START

# A feasible team: 1 SRN, 2 RN, 4 EN. Six floor nurses is the minimum under
# hard H10 (spec H10, 2026-07-14): every nurse's week is a fixed 2F+3H = 7
# block-presences and a floor-3 week demands 42 = 6 x 7 — the old 5-floor
# team supplies only 35 and is now structurally infeasible.
_TEAM = [
    ("SRN1", "SRN"),
    ("RN1", "RN"),
    ("RN2", "RN"),
    ("EN1", "EN"),
    ("EN2", "EN"),
    ("EN3", "EN"),
    ("EN4", "EN"),
]


@pytest.fixture
def db(dsn: str) -> str:
    """The per-test clean database, addressed the way the CLI is: by URL."""
    return dsn


def _run(db: str, *args: str) -> int:
    """Invoke the CLI as the shell would; return the exit code."""
    return cli.main(["--db", db, *args])


def _make_facility(db: str, name: str = "Aranos") -> None:
    """Create a facility and add the full feasible team via the CLI."""
    assert _run(db, "add-facility", name) == 0
    for nurse_name, rank in _TEAM:
        assert _run(db, "add-nurse", name, nurse_name, "--rank", rank) == 0


def test_add_facility_then_list(db: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(db, "add-facility", "Aranos") == 0
    assert _run(db, "list-facilities") == 0
    assert "Aranos" in capsys.readouterr().out


def test_team_lists_added_nurses(db: str, capsys: pytest.CaptureFixture[str]) -> None:
    _make_facility(db)
    capsys.readouterr()  # discard setup output
    assert _run(db, "team", "Aranos") == 0
    out = capsys.readouterr().out
    assert "7 staff" in out
    assert "SRN1" in out and "EN4" in out


@pytest.mark.real_solver
def test_generate_then_show(db: str, capsys: pytest.CaptureFixture[str]) -> None:
    _make_facility(db)
    capsys.readouterr()

    assert _run(db, "generate", "Aranos", "--week", _SUNDAY) == 0
    generated = capsys.readouterr().out
    assert "Roster — week of" in generated
    assert "Coverage" in generated  # the live render includes coverage

    assert _run(db, "show", "Aranos", "--week", _SUNDAY) == 0
    shown = capsys.readouterr().out
    assert "saved roster for week of" in shown
    assert "SRN1" in shown


@pytest.mark.real_solver
def test_generate_out_of_order_is_a_user_error_not_a_crash(
    db: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Both week-order refusals used to fall through to "unexpected internal
    error" (exit 4). They are the user's to fix: a plain message and exit 2."""
    _make_facility(db)
    assert _run(db, "generate", "Aranos", "--week", _SUNDAY) == 0
    capsys.readouterr()

    assert _run(db, "generate", "Aranos", "--week", "2026-05-24") == 2
    err = capsys.readouterr().err
    assert "planned in order" in err and "2026-06-07" in err

    assert _run(db, "generate", "Aranos", "--week", "2026-06-14") == 2
    err = capsys.readouterr().err
    assert "generated in order" in err and "2026-06-07" in err


@pytest.mark.real_solver
def test_generate_honours_day_off_request(
    db: str, capsys: pytest.CaptureFixture[str]
) -> None:
    _make_facility(db)
    capsys.readouterr()
    assert (
        _run(db, "generate", "Aranos", "--week", _SUNDAY, "--off", f"RN1:{_SUNDAY}")
        == 0
    )
    # A pinned request renders as D(r) in the grid.
    assert "D(r)" in capsys.readouterr().out


def test_infeasible_week_returns_code_1(
    db: str, capsys: pytest.CaptureFixture[str]
) -> None:
    # One EN cannot satisfy the RN floor — an honest "infeasible", not a crash.
    assert _run(db, "add-facility", "Tiny") == 0
    assert _run(db, "add-nurse", "Tiny", "Solo", "--rank", "EN") == 0
    capsys.readouterr()

    assert _run(db, "generate", "Tiny", "--week", _SUNDAY) == _INFEASIBLE_CODE
    assert "cannot be staffed legally" in capsys.readouterr().out


def test_unknown_facility_is_a_clean_error(
    db: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(db, "generate", "Nope", "--week", _SUNDAY) == _USER_ERROR_CODE
    assert "Error:" in capsys.readouterr().err


def test_duplicate_facility_is_a_clean_error(
    db: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(db, "add-facility", "Aranos") == 0
    assert _run(db, "add-facility", "Aranos") == _USER_ERROR_CODE
    assert "already exists" in capsys.readouterr().err


def test_init_dev_owner_runs_and_is_idempotent(
    admin_dsn: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Creating the dev owner writes ``auth.users``, so it runs as the admin role."""
    assert _run(admin_dsn, "init-dev-owner") == 0
    assert _run(admin_dsn, "init-dev-owner") == 0  # second run is a harmless no-op
    assert "ready" in capsys.readouterr().out


def test_init_dev_owner_explains_when_given_the_app_connection(
    db: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """The application role may not write ``auth.users``: a clear hint, not a
    traceback and not a silently missing owner."""
    assert _run(db, "init-dev-owner") == 2
    assert "admin" in capsys.readouterr().err


def test_show_missing_week_is_a_clean_error(
    db: str, capsys: pytest.CaptureFixture[str]
) -> None:
    _make_facility(db)
    capsys.readouterr()
    assert _run(db, "show", "Aranos", "--week", _SUNDAY) == _USER_ERROR_CODE
    assert "Error:" in capsys.readouterr().err


def test_bad_date_exits_via_argparse(db: str) -> None:
    # argparse rejects a malformed date itself, exiting with its usage code.
    with pytest.raises(SystemExit):
        _run(db, "generate", "Aranos", "--week", "not-a-date")


def test_remove_nurse_drops_team_count(
    db: str, capsys: pytest.CaptureFixture[str]
) -> None:
    _make_facility(db)
    capsys.readouterr()
    assert _run(db, "remove-nurse", "Aranos", "EN3") == 0
    capsys.readouterr()  # discard the "Removed EN3..." confirmation
    assert _run(db, "team", "Aranos") == 0
    out = capsys.readouterr().out
    assert "6 staff" in out
    assert "EN3" not in out


def test_update_nurse_changes_rank(db: str, capsys: pytest.CaptureFixture[str]) -> None:
    _make_facility(db)
    capsys.readouterr()
    assert _run(db, "update-nurse", "Aranos", "EN1", "--rank", "RN") == 0
    capsys.readouterr()  # discard the "Updated EN1..." confirmation
    assert _run(db, "team", "Aranos") == 0
    out = capsys.readouterr().out
    # EN1's row in the team listing now shows the RN rank.
    en1_line = next(line for line in out.splitlines() if "EN1" in line)
    assert "RN" in en1_line


def test_remove_unknown_nurse_is_a_clean_error(
    db: str, capsys: pytest.CaptureFixture[str]
) -> None:
    _make_facility(db)
    capsys.readouterr()
    assert _run(db, "remove-nurse", "Aranos", "Ghost") == _USER_ERROR_CODE
    assert "Error:" in capsys.readouterr().err


_OK_CODE = 0
_INFEASIBLE_CODE = 1
_USER_ERROR_CODE = 2
_TIMEOUT_CODE = 3
_INTERNAL_CODE = 4


def test_rename_nurse_updates_the_team(
    db: str, capsys: pytest.CaptureFixture[str]
) -> None:
    _make_facility(db)
    capsys.readouterr()
    assert _run(db, "rename-nurse", "Aranos", "EN1", "EN1 New") == _OK_CODE
    assert _run(db, "team", "Aranos") == _OK_CODE
    assert "EN1 New" in capsys.readouterr().out


def test_solver_timeout_has_its_own_exit_code(
    db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A timeout is not a usage error — a script can tell it apart and retry."""

    def _timeout(*_args: object, **_kwargs: object) -> int:
        raise SolverTimedOut("ran out of time")

    monkeypatch.setattr(cli, "_dispatch", _timeout)
    assert _run(db, "list-facilities") == _TIMEOUT_CODE


def test_lost_connection_is_a_clean_internal_error_not_a_traceback(
    db: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def _dropped(*_args: object, **_kwargs: object) -> int:
        raise psycopg.OperationalError("server closed the connection")

    monkeypatch.setattr(cli, "_dispatch", _dropped)
    code = _run(db, "list-facilities")
    err = capsys.readouterr().err
    assert code == _INTERNAL_CODE
    assert "database" in err.lower()
    assert "Traceback" not in err


def test_unexpected_error_is_caught_not_raised(
    db: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The last-resort guard turns any stray exception into a clean message."""

    def _boom(*_args: object, **_kwargs: object) -> int:
        raise RuntimeError("something unexpected")

    monkeypatch.setattr(cli, "_dispatch", _boom)
    assert _run(db, "list-facilities") == _INTERNAL_CODE
    assert "Traceback" not in capsys.readouterr().err
