import contextlib
import io
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock
from urllib.parse import urlencode

import yaml

import infinito_builder
from infinito_builder import cli, core
from infinito_builder.web import make_app

STAND_IN = Path(__file__).resolve().parent / "stand_in"
LANGUAGES = {"en": {"name": "English", "native": "English", "direction": "ltr"}}
MANIFEST = {"name": "shop", "port": 8080, "database": "postgres", "environment": ["A=1"]}
COMPOSE = {"services": {"shop": {"image": "acme/shop:1", "ports": ["80:8080"]}, "db": {"image": "postgres:18"}}}


def files(folder):
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


class SharedApiTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        (self.root / "m.yml").write_text(yaml.safe_dump(MANIFEST, sort_keys=False))

    def command(self, *args):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(list(args)), 0)

    def from_the_site(self):
        app = make_app(STAND_IN, languages=LANGUAGES)
        body = urlencode({**MANIFEST, "environment": "A=1"}).encode()
        environ = {"REQUEST_METHOD": "POST", "PATH_INFO": "/render", "CONTENT_TYPE": "application/x-www-form-urlencoded",
                   "CONTENT_LENGTH": str(len(body)), "wsgi.input": io.BytesIO(body)}
        answer = b"".join(app(environ, lambda *_: None))
        with zipfile.ZipFile(io.BytesIO(answer)) as archive:
            archive.extractall(self.root / "site")
        return self.root / "site"

    def test_library_command_and_site_give_the_same_role(self):
        manifest = infinito_builder.load_manifest(self.root / "m.yml")
        role = infinito_builder.render(manifest, str(STAND_IN), self.root / "library")
        self.command("new", "--manifest", str(self.root / "m.yml"), "--core", str(STAND_IN), "--target", str(self.root / "command"))
        self.assertEqual(role, self.root / "library/ansible/roles/web-app-cst-shop")
        expected = files(self.root / "library/ansible")
        self.assertIn("roles/web-app-cst-shop/manifest.json", expected)
        self.assertEqual(files(self.root / "command/ansible"), expected)
        site = self.from_the_site()
        self.assertEqual(files(site / "ansible"), expected)
        self.assertEqual(infinito_builder.load_manifest(site / "infinito-builder.yml"), manifest)

    def test_a_volume_with_a_template_is_refused_before_the_core_sees_it(self):
        for path in ("/data/{{ x }}", "/data/{% x %}", "/data/{# x #}"):
            for volumes in ([path], path, [{"target": path}]):
                with self.subTest(volumes=volumes), self.assertRaisesRegex(core.CoreError, "^volumes: "):
                    infinito_builder.render({**MANIFEST, "volumes": volumes}, str(STAND_IN), self.root / "refused")
        self.assertFalse((self.root / "refused").exists())

    def test_a_renderer_that_never_ends_is_stopped(self):
        began = time.monotonic()
        with mock.patch.object(core, "SECONDS_TO_RENDER", 0.5), self.assertRaises(core.TooSlow):
            infinito_builder.render({"name": "endless"}, STAND_IN, self.root)
        self.assertLess(time.monotonic() - began, 10)

    def test_library_and_command_import_the_same_manifest(self):
        path, written = self.root / "compose.yml", self.root / "out.yml"
        path.write_text(yaml.safe_dump(COMPOSE))
        with contextlib.redirect_stderr(io.StringIO()):
            self.command("import", str(path), "--output", str(written))
        manifest, unmapped = infinito_builder.manifest_from_compose(infinito_builder.load_compose(path), path.parent)
        self.assertEqual((manifest["database"], unmapped), ("postgres", []))
        self.assertEqual(infinito_builder.load_manifest(written), manifest)


if __name__ == "__main__":
    unittest.main()
