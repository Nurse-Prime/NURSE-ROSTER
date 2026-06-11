"""Run the web interface's development server: ``python -m web``.

A single-process development server for putting the app in front of a real phone
(build-plan W4) — not production hosting (a real WSGI server, accounts, and HTTPS
stay deferred). Parity with ``python -m app`` for the CLI.

By default it binds loopback (``127.0.0.1:5000``), reachable only from this
machine. To reach it from a phone on the same Wi-Fi, bind all interfaces::

    WEB_HOST=0.0.0.0 python -m web

then open ``http://<this-machine-ip>:5000`` on the phone (the address is printed
on start-up). The README's "Using it on a phone" section has the full walkthrough,
including a tunnel option for a remote demo.

Security: the Werkzeug debugger can execute arbitrary code, so it is enabled only
when bound to loopback — never when the server is exposed on a network.
"""

import ipaddress
import os
import socket

from dotenv import load_dotenv

from web import create_app

_DEFAULT_HOST = "127.0.0.1"
_DEFAULT_PORT = 5000


def _is_loopback(host: str) -> bool:
    """True when *host* only accepts connections from this machine."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _lan_ip() -> str:
    """This machine's address on the local network (no packets are sent)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))  # only selects the egress interface
        return str(sock.getsockname()[0])
    except OSError:
        return "<this-machine-ip>"
    finally:
        sock.close()


def main() -> None:
    """Start the development server, configured from WEB_HOST / WEB_PORT."""
    # Local-dev convenience only (P4): pick up a developer's .env overrides.
    # Production hosts run create_app via WSGI and set real env vars directly.
    load_dotenv()
    host = os.environ.get("WEB_HOST", _DEFAULT_HOST)
    # WEB_PORT wins; PORT is the convention hosts (and the preview) set.
    port = int(os.environ.get("WEB_PORT") or os.environ.get("PORT") or _DEFAULT_PORT)
    debug = _is_loopback(host)
    if not debug:
        # Exposed on a network: tell the user the phone URL, and keep the
        # arbitrary-code debugger off.
        print(f"On a phone on the same Wi-Fi, open:  http://{_lan_ip()}:{port}")
        print("Debugger is OFF because the server is exposed. Demo server only —")
        print("not production hosting.")
    create_app().run(host=host, port=port, debug=debug)


if __name__ == "__main__":
    main()
