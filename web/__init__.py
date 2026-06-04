"""The web interface: a phone-first, server-rendered view of stored rosters.

The thinnest layer over :mod:`app.service` / :mod:`app.store` — the visual
analogue of :mod:`app.cli`. It holds no scheduling logic and no SQL; routes call
the store/service and hand the result to a template. Dependencies point one way
only: ``web`` imports ``app`` and ``engine``, and nothing imports ``web``
(data model → engine → app → web).

Run it for development with ``python -m web`` (see :mod:`web.__main__`).
"""

import os

from flask import Flask

from web.db import close_connection
from web.views import bp

_DEFAULT_DB = "roster.db"


def create_app(db_path: str | None = None) -> Flask:
    """Build the Flask app, wired to a SQLite database file.

    The app-factory pattern: each call is an independent app, so a test can spin
    one up against a throwaway database (mirrors how :func:`app.cli.main` takes
    ``--db``). The path falls back to the ``ROSTER_DB`` environment variable, then
    to ``roster.db`` — the same default the CLI uses, so both interfaces read and
    write the same data.
    """
    app = Flask(__name__)
    app.config["DB_PATH"] = db_path or os.environ.get("ROSTER_DB") or _DEFAULT_DB
    app.teardown_appcontext(close_connection)
    app.register_blueprint(bp)
    return app
