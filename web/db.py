"""Per-request Postgres connection management for the web interface.

Each request opens its own connection — cached on Flask's request-scoped ``g``
and closed on teardown — so requests never share transaction state. Both the
connection and the schema check come from :func:`app.store.connect`; the web
layer adds no SQL of its own. (A connection pool is a deliberate later step —
build-plan P6 — once the app is hosted and measured.)
"""

from flask import current_app, g

from app import store


def get_connection() -> store.Connection:
    """Return this request's database connection, opening it once on first use."""
    if "db" not in g:
        g.db = store.connect(str(current_app.config["DATABASE_URL"]))
    conn: store.Connection = g.db
    return conn


def close_connection(_exc: BaseException | None = None) -> None:
    """Close the request's connection at teardown, if one was opened."""
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()
