import contextlib
import http.client
import io
import socket
import threading
import time
import unittest
from unittest import mock

from test_web import LANGUAGES, SCHEMA, fake_render

from infinito_builder.server import Handler, Server, listen
from infinito_builder.web import make_app

HEAD = b"POST /render HTTP/1.1\r\nContent-Type: application/x-www-form-urlencoded\r\nContent-Length: 100\r\n\r\n"


class SmallServer(Server):
    places = 2


class SilenceHandler(Handler):
    timeout = 0.3


class ShortHandler(Handler):
    whole = 0.5


class ServerTest(unittest.TestCase):
    def start(self, handler=Handler, server=Server, app=None):
        """
        Returns:
            The address of a running server.
        """
        app = app or make_app("/nonexistent", SCHEMA, fake_render, LANGUAGES)
        running = self.enterContext(listen(app, "127.0.0.1", 0, handler, server))
        threading.Thread(target=running.serve_forever, daemon=True).start()
        self.addCleanup(running.shutdown)
        return running.server_address

    def connect(self, address):
        return self.enterContext(socket.create_connection(address, timeout=5))

    def ask(self, address):
        connection = http.client.HTTPConnection(*address, timeout=5)
        self.addCleanup(connection.close)
        connection.request("GET", "/")
        return connection.getresponse()

    def test_a_visitor_who_never_sends_the_form_holds_up_nobody(self):
        address = self.start()
        self.connect(address).sendall(HEAD)
        self.assertEqual(self.ask(address).status, 200)

    def test_a_silent_visitor_is_told_so_and_let_go(self):
        silent = self.connect(self.start(SilenceHandler))
        silent.sendall(HEAD)
        answer = silent.makefile("rb").read()
        self.assertIn(b" 408 ", answer.splitlines()[0])
        self.assertIn(b"The form did not arrive in time.", answer)

    def test_a_form_that_drips_in_ends_with_the_time_of_a_whole_request(self):
        slow = self.connect(self.start(ShortHandler))
        slow.sendall(HEAD)
        began = time.monotonic()
        with contextlib.suppress(OSError):
            while time.monotonic() - began < 5 and not self.answered(slow):
                slow.sendall(b"a")
        self.assertLess(time.monotonic() - began, 3)
        self.assertIn(b" 408 ", slow.makefile("rb").readline())

    def answered(self, connection):
        connection.settimeout(0.1)
        try:
            return bool(connection.recv(1, socket.MSG_PEEK))
        except TimeoutError:
            return False
        finally:
            connection.settimeout(5)

    def test_a_head_that_never_ends_is_let_go(self):
        endless = self.connect(self.start(ShortHandler))
        endless.sendall(b"GET / HTTP/1.1\r\nX-A: ")
        began = time.monotonic()
        endless.makefile("rb").read()
        self.assertLess(time.monotonic() - began, 3)

    def test_one_visitor_more_than_there_are_places_gets_a_clear_answer(self):
        address = self.start(server=SmallServer)
        held = [self.connect(address) for _ in range(SmallServer.places)]
        for connection in held:
            connection.sendall(HEAD)
        answer = self.until(address, 503)
        self.assertEqual(answer.getheader("Retry-After"), "60")
        self.assertIn(b"busy", answer.read())
        for connection in held:
            connection.close()
        self.assertEqual(self.until(address, 200).status, 200)

    def test_a_place_is_free_again_when_no_thread_starts(self):
        app = make_app("/nonexistent", SCHEMA, fake_render, LANGUAGES)
        with listen(app, "127.0.0.1", 0, server=SmallServer) as server, mock.patch.object(threading.Thread, "start", side_effect=RuntimeError):
            for _ in range(SmallServer.places + 1):
                with self.assertRaises(RuntimeError):
                    server.process_request(None, None)

    def until(self, address, status):
        ending = time.monotonic() + 5
        while (answer := self.ask(address)).status != status and time.monotonic() < ending:
            answer.read()
        self.assertEqual(answer.status, status)
        return answer

    def test_the_log_holds_neither_address_nor_path_of_a_visitor(self):
        seen = io.StringIO()
        with contextlib.redirect_stderr(seen):
            self.assertEqual(self.ask(self.start()).status, 200)
        self.assertEqual(seen.getvalue(), "")

    def test_an_error_of_a_connection_is_logged_by_kind_and_place_alone(self):
        class Broken(Handler):
            def handle(self):
                raise ConnectionError("secret of the visitor")

        address, seen = self.start(Broken), io.StringIO()
        with contextlib.redirect_stderr(seen), self.assertLogs("infinito_builder.server", "WARNING") as logs:
            self.assertEqual(self.connect(address).recv(1), b"")
        self.assertRegex(logs.output[0], r"ConnectionError at test_server\.py:\d+$")
        self.assertEqual(seen.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
