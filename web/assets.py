"""Content versions for static files and the service worker's cache name.

A stylesheet or script URL carries ``?v=<hash of its bytes>``, so a changed file
gets a new URL and no cache (the service worker's or the browser's) can keep
serving the old one under it. The worker's own cache name is derived from the
same hashes, so any change to what it pre-caches ships a new worker, which
clears the old cache on activation. Nothing is bumped by hand — see
docs/decisions/011-static-assets-are-content-versioned.md.
"""

import hashlib
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

# Only stylesheets and scripts change in a way a user sees. Fonts, icons and
# images keep plain URLs: the CSS loads the fonts by plain URL, so a versioned
# <link rel=preload> would no longer match and the font would download twice.
VERSIONED_SUFFIXES = (".css", ".js")


def asset_version(path: Path) -> str:
    """The first 10 hex characters of the file's SHA-256.

    Raises ``OSError`` if the file can't be read — the caller decides whether a
    missing file is worth an error (it isn't, on an error page).
    """
    stat = path.stat()
    return _hash_file(path, stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=256)
def _hash_file(path: Path, _mtime_ns: int, _size: int) -> str:
    """Hash once per (path, mtime, size): a deployed file never changes, and a
    local edit changes the key, so the dev server picks it up without a restart."""
    return hashlib.sha256(path.read_bytes()).hexdigest()[:10]


def worker_cache_version(static_folder: Path, template_folder: Path) -> str:
    """The service worker's cache name, e.g. ``roster-3f9a1c0b2d``.

    Covers everything that can change what the worker serves from its cache:
    every stylesheet and script, the manifest, and the templates of the worker
    itself, the offline page and the base layout the offline page extends.
    """
    watched = [
        *(p for p in static_folder.rglob("*") if p.suffix in VERSIONED_SUFFIXES),
        static_folder / "manifest.webmanifest",
        template_folder / "sw.js",
        template_folder / "offline.html",
        template_folder / "base.html",
    ]
    return "roster-" + _combined_version(watched)


def _combined_version(paths: Iterable[Path]) -> str:
    """One short hash over each file's name and content version, order-independent."""
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(path.name.encode())
        digest.update(asset_version(path).encode())
    return digest.hexdigest()[:10]
