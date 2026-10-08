"""Per-request Postgres connection management for the web interface.

Each request opens its own connection — cached on Flask's request-scoped ``g``
and closed on teardown — so requests never share transaction state, and the
owner scope Row-Level Security reads (:func:`app.store.scope_to_owner`) can
never outlive the request that set it. Both the connection and the schema
check come from :func:`app.store.connect`; the web layer adds no SQL of its
own. (A connection pool is a deliberate later step — architecture fix 7a — and
must reset that scope when a connection is returned; see decision 022.)
"""

from flask import current_app, g

from app import store


def get_connection() -> store.Connection:
    """Return this request's database connection, opening it once on first use.

    The connection is scoped to the signed-in owner, ``g.owner_id``, which the
    login wall in :func:`web.create_app` sets before any view runs. A request
    with no owner must not touch the database at all: that would be a public
    page reaching for data, a programming error, so it fails loudly here
    rather than silently seeing nothing.
    """
    if "db" not in g:
        owner = getattr(g, "owner_id", None)
        if owner is None:
            raise RuntimeError(
                "get_connection() needs a signed-in owner (g.owner_id is not set)"
            )
        g.db = store.connect(str(current_app.config["DATABASE_URL"]), owner=owner)
    conn: store.Connection = g.db
    return conn


def close_connection(_exc: BaseException | None = None) -> None:
    """Close the request's connection at teardown, if one was opened."""
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()
