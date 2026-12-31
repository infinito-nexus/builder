import http.client
import io
import socket
import sys
import threading
import time
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode

from infinito_builder import core, i18n
from infinito_builder.web import (
    MAX_BODY,
    Handler,
    listen,
    make_app,
    manifest_from_form,
    page,
)

SCHEMA = [
    {"name": "name", "help": "Name", "type": "string"},
    {"name": "port", "help": "Port", "type": "integer"},
    {"name": "database", "help": "DB", "type": "string", "choices": ["postgres", "none"], "default": "none"},
    {"name": "features", "help": "Features", "type": "string", "choices": ["email", "redis"], "multiple": True, "default": []},
    {"name": "volumes", "help": "Volumes", "type": "string", "multiple": True, "default": []},
]


LANGUAGES = {"en": {"name": "English", "native": "English", "direction": "ltr"}}
BOTH = ["container", "static"]
KIND_SCHEMA = [
    {"name": "kind", "help": "Kind", "type": "string", "choices": BOTH, "default": "container", "kinds": BOTH},
    {"name": "name", "help": "Name", "type": "string", "kinds": BOTH},
    {"name": "port", "help": "Port", "type": "integer", "kinds": ["container"]},
    {"name": "database", "help": "DB", "type": "string", "choices": ["postgres", "none"], "default": "none", "kinds": ["container"]},
]


def fake_render(manifest, core_path, roles_dir, force):
    if manifest.get("name") == "bad":
        raise core.CoreError("name: <script>bad</script>")
    if manifest.get("name") == "crash":
        raise core.CoreError('Traceback:\n  File "/srv/core/render.py", line 3\nKeyError: inner')
    role = Path(roles_dir) / f"web-app-cst-{manifest['name']}"
    (role / "meta").mkdir(parents=True)
    (role / "meta" / "main.yml").write_text("galaxy_info: {}\n")
    return role


def call(app, method, path, body=b"", content_type="application/x-www-form-urlencoded"):
    status = {}
    environ = {
        "REQUEST_METHOD": method, "PATH_INFO": path, "CONTENT_TYPE": content_type,
        "CONTENT_LENGTH": str(len(body)), "wsgi.input": io.BytesIO(body),
    }
    data = b"".join(app(environ, lambda s, h: status.update(code=s, headers=dict(h))))
    return status["code"], status["headers"], data


class QuietHandler(Handler):
    def log_message(self, *args):
        pass


class HastyHandler(QuietHandler):
    timeout = 0.2


class KindsParser(HTMLParser):
    """The data-kinds around each control, with a p closed by a fieldset as a browser closes it."""

    def __init__(self):
        super().__init__()
        self.open, self.kinds = [], {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "fieldset" and "p" in [name for name, _ in self.open]:
            self.handle_endtag("p")
        if tag in ("p", "fieldset"):
            self.open.append((tag, attrs.get("data-kinds")))
        if tag in ("input", "select", "textarea"):
            self.kinds[attrs["name"]] = next((kinds for _, kinds in self.open if kinds), None)

    def handle_endtag(self, tag):
        names = [name for name, _ in self.open]
        if tag in names:
            del self.open[names.index(tag):]


class WebTest(unittest.TestCase):
    def setUp(self):
        self.app = make_app("/nonexistent", SCHEMA, fake_render, LANGUAGES)

    def test_manifest_from_form_coerces_each_field(self):
        form = {"name": ["shop"], "port": ["8080"], "database": ["postgres"],
                "features": ["email", "redis"], "volumes": ["/data\n/srv/static\n"]}
        self.assertEqual(manifest_from_form(SCHEMA, form), {
            "name": "shop", "port": 8080, "database": "postgres",
            "features": ["email", "redis"], "volumes": ["/data", "/srv/static"],
        })

    def test_get_shows_form_without_upload(self):
        code, _, data = call(self.app, "GET", "/")
        self.assertEqual(code, "200 OK")
        self.assertIn(b'name="port"', data)
        self.assertNotIn(b'type="file"', data)
        self.assertNotIn(b"multipart", data)

    def test_post_returns_zip_with_role_manifest_and_snippet(self):
        body = urlencode({"name": "shop", "port": "8080"}).encode()
        code, headers, data = call(self.app, "POST", "/render", body)
        self.assertEqual(code, "200 OK")
        self.assertEqual(headers["Content-Type"], "application/zip")
        names = zipfile.ZipFile(io.BytesIO(data)).namelist()
        self.assertIn("ansible/roles/web-app-cst-shop/meta/main.yml", names)
        self.assertIn("infinito-builder.yml", names)
        self.assertIn("inventory-snippet.yml", names)

    def refused(self, **form):
        with self.assertLogs("infinito_builder.web", "WARNING") as logs:
            code, _, data = call(self.app, "POST", "/render", urlencode(form).encode())
        self.assertEqual(code, "400 Bad Request")
        self.assertEqual(len(logs.output), 1)
        return data.decode(), logs.output[0]

    def test_error_lines_are_escaped(self):
        served = i18n.load(i18n.LOCALE, LANGUAGES)
        shown = page(SCHEMA, served["en"], list(served), errors=["<script>bad</script>"])
        self.assertIn("&lt;script&gt;bad&lt;/script&gt;", shown)
        self.assertNotIn("<script>bad", shown)

    def test_render_error_names_the_field_and_keeps_values(self):
        shown, logged = self.refused(name="bad", port="8080")
        self.assertIn('<ul role="alert"><li>Invalid or already taken: Name</li></ul>', shown)
        self.assertNotIn("script", shown)
        self.assertIn('value="8080"', shown)
        self.assertIn("CoreError: ['name']", logged)
        self.assertNotIn("script", logged)

    def test_inner_details_reach_the_log_and_not_the_visitor(self):
        shown, logged = self.refused(name="crash")
        for detail in ("Traceback", "/srv/core", "KeyError"):
            self.assertNotIn(detail, shown)
            self.assertIn(detail, logged)
        self.assertIn('<ul role="alert"><li>The role could not be built.', shown)
        self.assertEqual(len(logged.splitlines()), 1)

    def test_a_port_that_is_no_number_is_refused_without_the_python_text(self):
        shown, logged = self.refused(name="shop", port="many")
        self.assertNotIn("invalid literal", shown)
        self.assertIn("Invalid or already taken: Port", shown)
        self.assertIn("ValueError: ['port']", logged)
        self.assertNotIn("many", logged)

    def with_length(self, length):
        def app(environ, start_response):
            return self.app({**environ, "CONTENT_LENGTH": length}, start_response)

        code, _, data = call(app, "POST", "/render", b"name=shop")
        return code, data

    def test_a_length_that_is_no_number_is_refused(self):
        for length in ("-1", "many", "9" * 5000):
            with self.subTest(length=length):
                self.assertEqual(self.with_length(length), ("400 Bad Request", b"invalid form"))

    def test_a_length_of_other_signs_than_0_to_9_is_refused(self):
        for length in ("1_0", "+5", "\u0665", "\uff15", "\u0967\u0966", "5\n", " ", "1 0"):
            with self.subTest(length=length):
                self.assertEqual(self.with_length(length), ("400 Bad Request", b"invalid form"))

    def test_blanks_around_a_length_do_not_count(self):
        for length in ("9 ", "9\t", " 9"):
            with self.subTest(length=length):
                self.assertEqual(self.with_length(length)[0], "200 OK")

    def test_a_far_too_long_length_is_refused_alike_under_every_digit_limit(self):
        self.addCleanup(sys.set_int_max_str_digits, sys.get_int_max_str_digits())
        for limit in (0, 640, 4300):
            sys.set_int_max_str_digits(limit)
            for digits in (641, 4300, 5000):
                with self.subTest(limit=limit, digits=digits):
                    self.assertEqual(self.with_length("9" * digits), ("400 Bad Request", b"invalid form"))
            self.assertEqual(self.with_length("9" * 640), ("413 Content Too Large", b"request too large"))

    def test_a_missing_length_is_an_empty_form(self):
        def app(environ, start_response):
            environ = {name: value for name, value in environ.items() if name != "CONTENT_LENGTH"}
            schema = [{"name": "name", "help": "Name", "type": "string", "default": "empty"}]
            return make_app("/nonexistent", schema, fake_render, LANGUAGES)(environ, start_response)

        code, headers, _ = call(app, "POST", "/render", b"name=shop")
        self.assertEqual(code, "200 OK")
        self.assertIn('"web-app-cst-empty.zip"', headers["Content-Disposition"])

    def test_a_form_that_is_no_utf_8_is_refused(self):
        code, _, data = call(self.app, "POST", "/render", b"name=\xff")
        self.assertEqual((code, data), ("400 Bad Request", b"invalid form"))

    def test_a_static_form_leaves_out_every_container_field(self):
        form = {"kind": ["static"], "name": ["site"], "port": ["8080"], "database": ["postgres"]}
        self.assertEqual(manifest_from_form(KIND_SCHEMA, form), {"kind": "static", "name": "site"})

    def test_a_container_form_keeps_its_fields_and_defaults(self):
        form = {"kind": ["container"], "name": ["shop"], "port": ["8080"]}
        self.assertEqual(
            manifest_from_form(KIND_SCHEMA, form),
            {"kind": "container", "name": "shop", "port": 8080, "database": "none"},
        )

    def test_the_page_hides_the_fields_of_the_other_kind_without_javascript(self):
        _, _, data = call(make_app("/nonexistent", KIND_SCHEMA, fake_render, LANGUAGES), "GET", "/")
        self.assertIn(b'<p data-kinds="container"><label for="port">', data)
        self.assertIn(
            b'form:has(#kind option[value="static"]:checked) [data-kinds]:not([data-kinds~="static"])',
            data,
        )
        self.assertNotIn(b"<script", data)

    def test_every_control_lies_in_an_element_that_carries_its_kinds(self):
        schema = [{**field, "kinds": ["container"]} for field in SCHEMA]
        _, _, data = call(make_app("/nonexistent", schema, fake_render, LANGUAGES), "GET", "/")
        parser = KindsParser()
        parser.feed(data.decode())
        self.assertEqual(parser.kinds, {field["name"]: "container" for field in SCHEMA})

    def test_head_answers_like_get_without_a_body(self):
        for path in ("/", "/en/", "/nowhere"):
            with self.subTest(path=path):
                code, headers, data = call(self.app, "GET", path)
                self.assertEqual(call(self.app, "HEAD", path), (code, headers, b""))
                self.assertEqual(headers["Content-Length"], str(len(data)))

    def test_rejects_upload_types_oversize_and_other_paths(self):
        self.assertEqual(call(self.app, "POST", "/render", b"x", "multipart/form-data")[0], "415 Unsupported Media Type")
        self.assertEqual(call(self.app, "POST", "/render", b"x" * (MAX_BODY + 1))[0], "413 Content Too Large")
        self.assertEqual(call(self.app, "GET", "/render")[0], "404 Not Found")


class SilentVisitorTest(unittest.TestCase):
    def setUp(self):
        self.app = make_app("/nonexistent", SCHEMA, fake_render, LANGUAGES)

    def connect(self, handler):
        server = self.enterContext(listen(self.app, "127.0.0.1", 0, handler))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        silent = self.enterContext(socket.create_connection(server.server_address, timeout=5))
        silent.sendall(
            b"POST /render HTTP/1.1\r\nContent-Type: application/x-www-form-urlencoded\r\n"
            b"Content-Length: 100\r\n\r\n"
        )
        return server, silent

    def test_a_visitor_who_never_sends_the_form_holds_up_nobody(self):
        server, _ = self.connect(QuietHandler)
        other = http.client.HTTPConnection(*server.server_address, timeout=5)
        self.addCleanup(other.close)
        other.request("GET", "/")
        self.assertEqual(other.getresponse().status, 200)

    def test_a_visitor_who_never_sends_the_form_is_let_go(self):
        _, silent = self.connect(HastyHandler)
        self.assertIn(b" 408 ", silent.makefile("rb").readline())

    def test_only_one_role_is_built_at_a_time(self):
        building, overlaps = threading.Lock(), []

        def render(*args):
            overlaps.append(not building.acquire(blocking=False))
            time.sleep(0.05)
            role = fake_render(*args)
            if not overlaps[-1]:
                building.release()
            return role

        app = make_app("/nonexistent", SCHEMA, render, LANGUAGES)
        with ThreadPoolExecutor(4) as pool:
            codes = list(pool.map(lambda _: call(app, "POST", "/render", b"name=shop")[0], range(4)))
        self.assertEqual((codes, overlaps), (["200 OK"] * 4, [False] * 4))


if __name__ == "__main__":
    unittest.main()
