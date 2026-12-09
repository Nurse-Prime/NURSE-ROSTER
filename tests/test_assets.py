"""Content-versioned static assets and the service worker's cache name.

The rule under test (docs/decisions/011-static-assets-are-content-versioned.md):
a stylesheet or script URL carries a hash of its bytes, and the worker's cache
name is derived from those hashes — so a changed file can never be served stale
from a phone's cache, and nobody has to remember to bump anything. No database:
/sw.js, /offline and /static never open a connection.
"""

import hashlib
import re
from pathlib import Path

from flask import Flask, url_for

from web import assets, create_app

# Never connected to — the routes under test don't touch the database.
_OFFLINE_DSN = "postgresql://nobody@127.0.0.1:1/none"

_STATIC = Path(__file__).resolve().parents[1] / "web" / "static"


def _app() -> Flask:
    app = create_app(_OFFLINE_DSN, verify_database=False)
    app.config["LOGIN_DISABLED"] = True
    return app


def _sha10(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:10]


def test_stylesheet_url_carries_its_content_hash() -> None:
    body = _app().test_client().get("/offline").get_data(as_text=True)
    assert f"/static/style.css?v={_sha10(_STATIC / 'style.css')}" in body


def test_font_and_icon_urls_stay_plain() -> None:
    """The CSS loads fonts by plain URL; a versioned preload would not match it
    and the font would download twice."""
    body = _app().test_client().get("/offline").get_data(as_text=True)
    assert 'href="/static/fonts/source-serif-4-latin.woff2"' in body
    assert 'href="/static/icons/icon-192.png"' in body


def test_a_missing_file_keeps_a_plain_url() -> None:
    """An unreadable file must not break the page that links it."""
    with _app().test_request_context():
        assert url_for("static", filename="no-such-file.css") == (
            "/static/no-such-file.css"
        )


def test_service_worker_precaches_the_versioned_stylesheet() -> None:
    resp = _app().test_client().get("/sw.js")
    assert resp.status_code == 200
    assert resp.mimetype == "text/javascript"
    assert resp.headers["Cache-Control"] == "no-cache"
    body = resp.get_data(as_text=True)
    assert f'"/static/style.css?v={_sha10(_STATIC / "style.css")}"' in body
    assert re.search(r'const CACHE_VERSION = "roster-[0-9a-f]{10}";', body)


def test_service_worker_never_caches_a_failed_response() -> None:
    """A 5xx during a deploy must not be kept and served forever."""
    body = _app().test_client().get("/sw.js").get_data(as_text=True)
    assert "if (response.ok)" in body


def test_cache_version_changes_when_any_watched_file_changes(tmp_path: Path) -> None:
    static, templates = tmp_path / "static", tmp_path / "templates"
    static.mkdir()
    templates.mkdir()
    (static / "style.css").write_text("body { color: black; }")
    (static / "manifest.webmanifest").write_text("{}")
    for name in ("sw.js", "offline.html", "base.html"):
        (templates / name).write_text(name)

    before = assets.worker_cache_version(static, templates)
    assert before == assets.worker_cache_version(static, templates)  # stable

    (static / "style.css").write_text("body { color: darkslategray; }")
    after_css = assets.worker_cache_version(static, templates)
    assert after_css != before

    (templates / "base.html").write_text("base.html, edited")
    assert assets.worker_cache_version(static, templates) != after_css


def test_last_off_buttons_that_start_hidden_really_hide() -> None:
    """.btn and .quiet-link set `display`, which beats the browser's [hidden]
    rule — without these overrides Save and Back show on every card."""
    css = (_STATIC / "sheet.css").read_text()
    for selector in (".carry-save[hidden]", ".carry-back[hidden]"):
        assert re.search(re.escape(selector) + r"[^{]*\{\s*display:\s*none", css)


def test_hidden_always_hides() -> None:
    """A class that sets ``display`` beats the browser's own ``[hidden]`` rule,
    so the script's hidden add-nurse lines and buttons stayed on screen until
    the stylesheet said ``hidden`` means hidden, whatever the class."""
    css = (_STATIC / "style.css").read_text()
    assert re.search(r"\[hidden\]\s*\{\s*display:\s*none\s*!important;\s*\}", css)
