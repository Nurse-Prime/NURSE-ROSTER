"""Run the web interface's development server: ``python -m web``.

For local development and eyeballing only — a single-process server bound to this
machine. Real deployment (a production WSGI server, and reaching it from a phone
over a network or the internet) is a later step (build-plan W4). This is parity
with ``python -m app`` for the CLI.
"""

from web import create_app


def main() -> None:
    """Start the development server on http://127.0.0.1:5000."""
    app = create_app()
    app.run(host="127.0.0.1", port=5000, debug=True)


if __name__ == "__main__":
    main()
