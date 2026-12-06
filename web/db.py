"""Per-request Postgres connections for the web interface, drawn from one pool.

The app holds one connection pool, built by :func:`app.store.open_pool` and
kept on ``app.extensions``. A request checks a connection out on first use,
caches it on Flask's request-scoped ``g``, scopes it to the signed-in owner
for Row-Level Security (:func:`app.store.scope_to_owner`), and at teardown
unscopes it (:func:`app.store.clear_scope`) and returns it, so an owner's
scope can never outlive her request or reach another's (decisions 022 and
024). The web layer adds no SQL of its own.
"""

from flask import Flask, current_app, g

from app import store

# Where the factory keeps the pool on the app (``app.extensions``).
POOL_KEY = "db_pool"


def get_connection() -> store.Connection:
    """Return this request's database connection, checking one out on first use.

    The connection is scoped to the signed-in owner, ``g.owner_id``, which the
    login wall in :func:`web.create_app` sets before any view runs. A request
    with no owner must not touch the database at all: that would be a public
    page reaching for data, a programming error, so it fails loudly here
    rather than silently seeing nothing.

    The pool is opened here, on a process's first request, never in the
    factory (decision 024). Opening an open pool is a no-op.
    """
    if "db" not in g:
        owner = getattr(g, "owner_id", None)
        if owner is None:
            raise RuntimeError(
                "get_connection() needs a signed-in owner (g.owner_id is not set)"
            )
        pool = _pool(current_app)
        if pool.closed:
            pool.open(wait=True)
        conn = pool.getconn()
        try:
            store.scope_to_owner(conn, owner)
        except BaseException:
            pool.putconn(conn)
            raise
        g.db = conn
    scoped: store.Connection = g.db
    return scoped


def ping_database() -> None:
    """One round trip on a pooled connection that is never scoped (decision 036).

    For the public keep-alive probe, which has no owner, so it does not go
    through :func:`get_connection`; that refusal stands for every page that
    reads data. Unscoped, the connection can see no one's rows. Raises
    ``psycopg.Error`` when the database cannot be reached.
    """
    pool = _pool(current_app)
    if pool.closed:
        pool.open(wait=True)
    with pool.connection() as conn:
        store.ping(conn)


def close_connection(_exc: BaseException | None = None) -> None:
    """Unscope the request's connection and return it to the pool at teardown.

    Cleared on the request's own thread, not in a pool hook, so the pool has
    the connection ready for the next request at once (decision 024). A
    connection the reset cannot reach is closed, and the pool replaces it.
    """
    conn = g.pop("db", None)
    if conn is None:
        return
    try:
        store.clear_scope(conn)
    except Exception:
        conn.close()
    finally:
        _pool(current_app).putconn(conn)


def close_pool(app: Flask) -> None:
    """Close the app's pool and every connection it holds.

    For a process that is finishing with its app on purpose: the test suite's
    fixtures, so one test's connections do not outlive it. A closed pool cannot
    be reopened; a request after this fails rather than connecting afresh.
    """
    _pool(app).close()


def _pool(app: Flask) -> store.Pool:
    """The app's pool, as the factory stored it."""
    pool: store.Pool = app.extensions[POOL_KEY]
    return pool
