import contextlib
import logging
import os
import socket
import sys
import threading
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

from . import core, i18n, site
from .place import place
from .web import AGAIN, make_app

LOG = logging.getLogger(__name__)
SECONDS_TO_REFUSE = 0.2


class Handler(WSGIRequestHandler):
    """
    Args:
        timeout: the seconds of silence that end a connection.
        whole: the seconds after which nothing more is read from it.
    """

    timeout = 10
    whole = 30

    def setup(self):
        super().setup()
        self._end = threading.Timer(self.whole, self._stop_reading)
        self._end.daemon = True
        self._end.start()

    def finish(self):
        self._end.cancel()
        super().finish()

    def _stop_reading(self):
        with contextlib.suppress(OSError):
            self.connection.shutdown(socket.SHUT_RD)

    def log_message(self, *_args):
        return


class Server(ThreadingMixIn, WSGIServer):
    """
    Args:
        places: how many connections are served at the same time.
    """

    daemon_threads = True
    places = 32

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._free = threading.BoundedSemaphore(self.places)

    def process_request(self, request, client_address):
        if self._free.acquire(blocking=False):
            try:
                super().process_request(request, client_address)
            except BaseException:
                self._free.release()
                raise
            return
        with contextlib.suppress(OSError):
            request.settimeout(SECONDS_TO_REFUSE)
            request.recv(65536)
            request.sendall(_refusal())
        self.shutdown_request(request)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._free.release()

    def handle_error(self, _request, _client_address):
        LOG.warning("a connection ended, %s", place(sys.exception()))


def _refusal():
    body = i18n.source(i18n.LOCALE)["error.busy"].encode("utf-8")
    head = ["HTTP/1.0 503 Service Unavailable", "Content-Type: text/plain; charset=utf-8", f"Content-Length: {len(body)}", ": ".join(AGAIN), "", ""]
    return "\r\n".join(head).encode("ascii") + body


def listen(app, host, port, handler=Handler, server=Server):
    """
    Args:
        app: the WSGI application.
        host: the address to bind.
        port: the port to bind; 0 takes a free one.
        handler: the class that reads a request, with its limits.
        server: the class that takes the connections, with its limit.

    Returns:
        The server, with a thread of its own for each connection.
    """
    return make_server(host, port, app, server, handler)


def serve(core_path, host, port):
    app = make_app(core_path, site=site.from_environment(os.environ))
    with listen(app, host, port) as server:
        print(f"builder on http://{host}:{port}/")
        server.serve_forever()


def create():
    """
    Returns:
        The application for a server program of its own, which renders with the
        core checkout or release in INFINITO_BUILDER_CORE.
    """
    return make_app(core.resolve(os.environ["INFINITO_BUILDER_CORE"]), site=site.from_environment(os.environ))
