import io
import unittest
import zipfile
from pathlib import Path
from urllib.parse import urlencode

from infinito_builder import core
from infinito_builder.web import MAX_BODY, make_app, manifest_from_form, page

SCHEMA = [
    {"name": "name", "help": "Name", "type": "string"},
    {"name": "port", "help": "Port", "type": "integer"},
    {"name": "database", "help": "DB", "type": "string", "choices": ["postgres", "none"], "default": "none"},
    {"name": "features", "help": "Features", "type": "string", "choices": ["email", "redis"], "multiple": True, "default": []},
    {"name": "volumes", "help": "Volumes", "type": "string", "multiple": True, "default": []},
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


class WebTest(unittest.TestCase):
    def setUp(self):
        self.app = make_app("/nonexistent", SCHEMA, fake_render)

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
        shown = page(SCHEMA, errors=["<script>bad</script>"])
        self.assertIn("&lt;script&gt;bad&lt;/script&gt;", shown)
        self.assertNotIn("<script>bad", shown)

    def test_render_error_names_the_field_and_keeps_values(self):
        shown, logged = self.refused(name="bad", port="8080")
        self.assertIn('<ul role="alert"><li>Invalid or already taken: Name</li></ul>', shown)
        self.assertNotIn("script", shown)
        self.assertIn('value="8080"', shown)
        self.assertIn("name: <script>bad</script>", logged)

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
        self.assertIn("invalid literal", logged)

    def with_length(self, length):
        def app(environ, start_response):
            return self.app({**environ, "CONTENT_LENGTH": length}, start_response)

        code, _, data = call(app, "POST", "/render", b"name=shop")
        return code, data

    def test_a_length_that_is_no_number_is_refused(self):
        for length in ("-1", "many", "9" * 5000):
            with self.subTest(length=length):
                self.assertEqual(self.with_length(length), ("400 Bad Request", b"invalid form"))

    def test_a_form_that_is_no_utf_8_is_refused(self):
        code, _, data = call(self.app, "POST", "/render", b"name=\xff")
        self.assertEqual((code, data), ("400 Bad Request", b"invalid form"))

    def test_rejects_upload_types_oversize_and_other_paths(self):
        self.assertEqual(call(self.app, "POST", "/render", b"x", "multipart/form-data")[0], "415 Unsupported Media Type")
        self.assertEqual(call(self.app, "POST", "/render", b"x" * (MAX_BODY + 1))[0], "413 Content Too Large")
        self.assertEqual(call(self.app, "GET", "/render")[0], "404 Not Found")


if __name__ == "__main__":
    unittest.main()
