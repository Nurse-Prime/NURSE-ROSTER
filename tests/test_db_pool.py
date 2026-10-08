"""One connection pool per process; a connection is nobody's between requests
(architecture fix 7a, decision 024).

The web layer no longer opens a connection per request: it checks one out of
the app's pool, scopes it to the signed-in owner, and returns it at teardown.
What that must keep true is stated here. The pool is built closed, so the
gunicorn master never holds a socket the workers would inherit. Requests
reuse one connection. A returned connection is unscoped again before it can
serve anyone else, so two owners served by the same connection each see only
their own rows — the Row-Level Security promise of decision 022, now across
a pool.
"""

import pytest
from flask import g
from flask.testing import FlaskClient

from app import store
from tests.conftest import OTHER_OWNER, OWNER, someone_elses_ward
from web import create_app
from web.db import POOL_KEY, close_pool, get_connection


def _pool(client: FlaskClient) -> store.Pool:
    pool: store.Pool = client.application.extensions[POOL_KEY]
    return pool


def test_the_factory_builds_the_pool_closed(db: str) -> None:
    """Under gunicorn --preload the factory runs in the master, before the
    workers fork; a connection opened there would be shared by all of them.
    Nothing connects until a worker's first request."""
    app = create_app(db)
    try:
        assert app.extensions[POOL_KEY].closed
    finally:
        close_pool(app)


def test_requests_share_one_pooled_connection(client: FlaskClient) -> None:
    for _ in range(3):
        assert client.get("/").status_code == 200
    stats = _pool(client).get_stats()
    assert stats["requests_num"] == 3
    assert stats["connections_num"] == 1


def test_a_returned_connection_is_nobodys(client: FlaskClient) -> None:
    """The scope set for a request is gone when the connection is back in the
    pool: ``auth.uid()`` is null and the store sees no rows, fail closed."""
    with client.application.test_request_context("/"):
        g.owner_id = OWNER
        scoped = get_connection()
        assert scoped.execute("SELECT auth.uid()").fetchone() == (OWNER,)
    # Leaving the request context returned the connection (teardown).
    pool = _pool(client)
    returned = pool.getconn()
    try:
        assert returned.execute("SELECT auth.uid()").fetchone() == (None,)
        assert store.list_facilities(returned, OWNER) == []
    finally:
        pool.putconn(returned)
    assert pool.get_stats()["connections_num"] == 1


def test_two_owners_served_by_one_connection_each_see_their_own(
    client: FlaskClient,
) -> None:
    someone_elses_ward(client)
    mine = client.get("/").get_data(as_text=True)
    assert "Aranos" in mine and "Theirs" not in mine

    client.application.config["OWNER_ID"] = OTHER_OWNER
    theirs = client.get("/").get_data(as_text=True)
    assert "Theirs" in theirs and "Aranos" not in theirs

    assert _pool(client).get_stats()["connections_num"] == 1


def test_a_request_without_an_owner_never_reaches_the_pool(
    client: FlaskClient,
) -> None:
    with client.application.test_request_context("/"):
        with pytest.raises(RuntimeError, match="owner"):
            get_connection()
    assert _pool(client).closed
