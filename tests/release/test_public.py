"""
Args:
    INFINITO_BUILDER_CORE: a core checkout or a vX.Y.Z tag, the latest release when it is not set.
"""

import http.client
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode

from infinito_builder import core
from infinito_builder.web import MAX_BODY

FORM = {"kind": "container", "name": "sample", "description": "Sample web application", "homepage": "https://example.org/",
        "license": "MIT", "image": "acme/sample:1.2.3", "port": "8080", "database": "postgres", "login": "none"}
SITE = {"nav": [{"name": "Builder", "url": "https://builder.example.org/"}]}
TYPE = {"Content-Type": "application/x-www-form-urlencoded"}


def free_port():
    with socket.create_server(("127.0.0.1", 0)) as taken:
        return taken.getsockname()[1]


class PublicTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = free_port()
        chosen = {"INFINITO_BUILDER_CORE": str(core.resolve(os.environ.get("INFINITO_BUILDER_CORE"))),
                  "INFINITO_BUILDER_PORT": str(cls.port), "INFINITO_BUILDER_SITE": json.dumps(SITE)}
        cls.log = cls.enterClassContext(tempfile.TemporaryFile())
        cls.server = subprocess.Popen([sys.executable, "-m", "infinito_builder.public"], env={**os.environ, **chosen}, stderr=cls.log)
        cls.addClassCleanup(cls.server.wait)
        cls.addClassCleanup(cls.server.kill)
        ending = time.monotonic() + 30
        while time.monotonic() < ending:
            try:
                socket.create_connection(("127.0.0.1", cls.port), timeout=1).close()
                return
            except OSError:
                time.sleep(0.1)
        raise AssertionError("the server did not start")

    def ask(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=70)
        self.addCleanup(connection.close)
        connection.request(method, path, body, headers or {})
        return connection.getresponse()

    def test_the_form_gives_the_role_the_manifest_and_the_snippet_as_one_zip(self):
        answer = self.ask("POST", "/de/render", urlencode(FORM), TYPE)
        self.assertEqual((answer.status, answer.getheader("Content-Type")), (200, "application/zip"))
        names = zipfile.ZipFile(io.BytesIO(answer.read())).namelist()
        self.assertLessEqual({"ansible/roles/web-app-cst-sample/meta/services.yml", "infinito-builder.yml", "inventory-snippet.yml"}, set(names))

    def test_the_page_offers_every_field_of_the_core_and_its_nav(self):
        shown = self.ask("GET", "/").read().decode()
        for field in core.schema(core.resolve(os.environ.get("INFINITO_BUILDER_CORE"))):
            with self.subTest(field=field["name"]):
                self.assertIn(f'name="{field["name"]}"', shown)
        self.assertIn(SITE["nav"][0]["url"], shown)

    def test_a_form_that_is_too_large_gets_a_clear_answer(self):
        for size in (MAX_BODY + 1, 4 * MAX_BODY):
            with self.subTest(size=size):
                answer = self.ask("POST", "/render", b"a" * size, TYPE)
                self.assertEqual(answer.status, 413)
                self.assertIn(b"too large", answer.read().lower())

    def test_a_silent_visitor_is_let_go_and_the_name_of_the_server_stays_unsaid(self):
        with socket.create_connection(("127.0.0.1", self.port), timeout=20) as silent:
            silent.sendall(b"POST /render HTTP/1.1\r\nContent-Length: 100\r\n\r\n")
            began = time.monotonic()
            self.assertEqual(silent.recv(1), b"")
            self.assertGreater(time.monotonic() - began, 9)
        self.assertIsNone(self.ask("GET", "/").getheader("Server"))

    def test_a_request_that_never_ends_is_let_go_although_it_is_not_silent(self):
        starts = {"form": b"POST /render HTTP/1.1\r\nContent-Length: 1000\r\n\r\n", "head": b"GET / HTTP/1.1\r\nX-Long: ", "blank": b"\r\n"}
        drips = {"form": b"a", "head": b"a", "blank": b"\r\n"}
        lines = {name: socket.create_connection(("127.0.0.1", self.port), timeout=0.5) for name in starts}
        for name, line in lines.items():
            self.addCleanup(line.close)
            line.sendall(starts[name])
        began, open_lines = time.monotonic(), set(lines)
        while open_lines and time.monotonic() - began < 45:
            time.sleep(1)
            for name in sorted(open_lines):
                try:
                    lines[name].sendall(drips[name])
                    ended = lines[name].recv(1) == b""
                except TimeoutError:
                    ended = False
                except OSError:
                    ended = True
                open_lines -= {name} if ended else set()
        self.assertEqual(open_lines, set())
        self.assertGreater(time.monotonic() - began, 25)

    def test_a_broken_header_leaves_neither_its_text_nor_an_address_in_the_log(self):
        self.assertEqual(self.ask("GET", "/", headers={"X-Forwarded-For": '"free text, 203.0.113.7'}).status, 400)
        self.log.seek(0)
        logged = self.log.read().decode()
        self.assertRegex(logged, r"WARNING waitress MalformedProxyHeader at \w+\.py:\d+\n")
        for told in ("free text", "203.0.113.7", "127.0.0.1"):
            self.assertNotIn(told, logged)

    def test_a_visitor_is_known_by_the_address_the_proxy_has_added(self):
        def codes(addresses):
            with ThreadPoolExecutor(3) as pool:
                return sorted(pool.map(lambda address: self.ask("POST", "/render", urlencode(FORM), {**TYPE, "X-Forwarded-For": address}).status, addresses))
        self.assertEqual(codes([f"198.51.100.{number}, 203.0.113.7" for number in range(1, 4)]), [200, 200, 503])
        self.assertEqual(codes(["::ffff:203.0.113.7", "203.0.113.7", "::ffff:203.0.113.7"]), [200, 200, 503])
        self.assertEqual(codes([f"203.0.113.{number}" for number in range(1, 4)]), [200, 200, 200])
        self.assertEqual(codes([f"::ffff:203.0.113.{number}" for number in range(1, 4)]), [200, 200, 200])

    def test_a_visitor_who_does_not_take_the_answer_is_let_go(self):
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as slow:
            slow.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
            slow.sendall(b"GET / HTTP/1.1\r\n\r\n" * 400)
            began, ended = time.monotonic(), False
            while not ended and time.monotonic() - began < 50:
                time.sleep(1)
                try:
                    slow.sendall(b"\r\n")
                    ended = slow.recv(1500) == b""
                except TimeoutError:
                    pass
                except OSError:
                    ended = True
        self.assertTrue(ended)


if __name__ == "__main__":
    unittest.main()
