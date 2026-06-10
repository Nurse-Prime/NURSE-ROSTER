"""Entry point for ``python -m app`` — runs the command-line interface."""

from dotenv import load_dotenv

from app.cli import main

if __name__ == "__main__":
    # Local-dev convenience only (P4): pick up a developer's .env overrides.
    # Production never reaches this file — hosts run the web app via its WSGI
    # entry and supply real environment variables from their secret store.
    load_dotenv()
    raise SystemExit(main())
