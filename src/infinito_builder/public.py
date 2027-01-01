"""
Args:
    INFINITO_BUILDER_CORE: the core checkout or release that renders.
    INFINITO_BUILDER_PORT: the port it listens on.
    INFINITO_BUILDER_SITE: nav and cosmos of the page, see site.py.
"""

import logging
import os
import sys
import time

import waitress
from waitress.channel import HTTPChannel

from .server import Handler, create
from .web import MAX_BODY

LIMITS = {
    "threads": 8,
    "connection_limit": 100,
    "channel_timeout": Handler.timeout,
    "cleanup_interval": 5,
    "max_request_header_size": 16 * 1024,
    "max_request_body_size": 2 * MAX_BODY,
}
PROXY = {"trusted_proxy": "*", "trusted_proxy_headers": "x-forwarded-for", "clear_untrusted_proxy_headers": True}


class Channel(HTTPChannel):
    """
    Args:
        began: when the first byte of the request came that is being read.
        held: since when an answer waits for the visitor to take it.
    """

    began = held = None

    def received(self, data):
        self.began = self.began or time.monotonic()
        return super().received(data)

    def service(self):
        self.began = None
        super().service()

    def readable(self):
        now = time.monotonic()
        self.held = (self.held or now) if self.total_outbufs_len else None
        since = self.held or (None if self.requests else self.began)
        if self.connected and since and now - since > Handler.whole:
            self.handle_close()
        return self.connected and super().readable()

    def writable(self):
        return self.connected and super().writable()


def _place_only(record):
    """
    Args:
        record: a line of waitress, which may hold an address or a header.

    Returns:
        True, once the record holds the place in the code and the kind of the
        error alone.
    """
    error = sys.exception()
    kind = f" {type(error).__name__}" if error else ""
    record.msg, record.args, record.exc_info = f"waitress{kind} at {record.filename}:{record.lineno}", (), None
    return True


def _with_whole_address(app):
    """
    Args:
        app: the WSGI application.

    Returns:
        The application behind a step that puts an IPv4 address in the form of
        IPv6 together again: waitress takes its last part for a port.
    """

    def application(environ, start_response):
        if environ["REMOTE_ADDR"].lower() == "::ffff":
            environ["REMOTE_ADDR"] = f"::ffff:{environ['REMOTE_PORT']}"
        return app(environ, start_response)

    return application


def main():
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    logging.getLogger("waitress").addFilter(_place_only)
    logging.getLogger("waitress.queue").setLevel(logging.ERROR)
    server = waitress.create_server(_with_whole_address(create()), listen=f"0.0.0.0:{os.environ['INFINITO_BUILDER_PORT']}", ident=None, **LIMITS, **PROXY)
    server.channel_class = Channel
    server.run()


if __name__ == "__main__":
    main()
