"""Per-request SQLite connection management for the web interface.

SQLite connections must not be shared across threads, so each request opens its
own — cached on Flask's request-scoped ``g`` and closed on teardown. Both the
connection and the schema come from :func:`app.store.connect`; the web layer adds
no SQL of its own.
"""

import sqlite3

from flask import current_app, g

from app import store


def get_connection() -> sqlite3.Connection:
    """Return this request's database connection, opening it once on first use."""
    if "db" not in g:
        g.db = store.connect(str(current_app.config["DB_PATH"]))
    conn: sqlite3.Connection = g.db
    return conn


def close_connection(_exc: BaseException | None = None) -> None:
    """Close the request's connection at teardown, if one was opened."""
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()
