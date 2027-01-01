"""
Args:
    INFINITO_BUILDER_CORE: a core checkout or a vX.Y.Z tag, the latest release when it is not set.
"""

import contextlib
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from infinito_builder import cli, core

CASES = Path(__file__).resolve().parents[1] / "cases"
IDENTITY = {f"GIT_{who}_{what}": "test" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
BY_HAND = {"description": "Sample web application", "homepage": "https://example.org/", "license": "MIT", "image": "acme/sample:1.2.3", "port": 8080}
MANIFEST = {"name": "sample", **BY_HAND}


class ReleaseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.core = str(core.resolve(os.environ.get("INFINITO_BUILDER_CORE")))
        cls.schema = {field["name"]: field for field in core.schema(cls.core)}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = Path(tmp.name).resolve()
        env = mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", **IDENTITY})
        env.start()
        self.addCleanup(env.stop)

    def new(self, *args, answer=None):
        """
        Args:
            args: further options of new.
            answer: the function that answers a prompt, None when none may come.

        Returns:
            (code, out, err) of the command.
        """
        out, err = io.StringIO(), io.StringIO()
        refuse = mock.Mock(side_effect=AssertionError("a prompt"))
        with mock.patch("builtins.input", answer or refuse), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["new", "--core", self.core, "--target", str(self.app), *args])
        return code, out.getvalue(), err.getvalue()

    def render(self, manifest, *args):
        path = self.app / "manifest.yml"
        path.write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")
        return self.new("--manifest", str(path), *args)

    def roles(self):
        return sorted(path.name for path in self.app.glob("ansible/roles/*"))

    def test_the_wizard_asks_for_each_answer_writes_the_manifest_and_renders(self):
        answers = {**{name: str(value) for name, value in MANIFEST.items()}, "database": "mariadb", "login": "ldap", "features": "email,redis"}
        asked = {}

        def answer(prompt):
            field = next((name for name, entry in self.schema.items() if prompt.startswith(entry["help"])), None)
            asked[field] = prompt
            return answers.get(field, "")

        code, _, err = self.new(answer=answer)
        self.assertEqual((code, err), (0, ""))
        for name in ("database", "login", "features"):
            self.assertIn(f"[{'/'.join(self.schema[name]['choices'])}]", asked[name])
        self.assertLessEqual({"name", "image", "port"}, set(asked))
        written = yaml.safe_load((self.app / cli.MANIFEST).read_text(encoding="utf-8"))
        chosen = {"port": 8080, "database": "mariadb", "login": "ldap", "features": ["email", "redis"]}
        self.assertEqual({name: written[name] for name in chosen}, chosen)
        self.assertEqual(self.roles(), ["web-app-cst-sample"])

    def test_every_database_login_feature_and_kind_renders_without_a_prompt(self):
        pairs = [("database", "login"), ("login", "database"), ("features", "login")]
        for name, other in pairs:
            for place, choice in enumerate(self.schema[name]["choices"]):
                rest = self.schema[other]["choices"]
                chosen = {name: [choice] if name == "features" else choice, other: rest[place % len(rest)]}
                with self.subTest(**chosen):
                    self.assertEqual(self.render({**MANIFEST, **chosen}, "--force")[::2], (0, ""))
                    self.assertIn(choice, self.text_of_the_role())
        static = {"kind": "static", "name": "site", "description": "Sample static site", "license": "MIT"}
        self.assertEqual(self.render(static)[::2], (0, ""))
        self.assertEqual(self.roles(), ["web-app-cst-sample", "web-app-cst-site"])

    def text_of_the_role(self):
        return "\n".join(path.read_text(encoding="utf-8") for path in self.app.glob("ansible/roles/web-app-cst-sample/**/*") if path.is_file())

    def test_a_manifest_outside_the_rules_stops_before_rendering_and_names_the_field(self):
        for name, value in (("name", "Shop"), ("name", "a_b"), ("name", ""), ("name", "../x"), ("image", "acme/sample"), ("image", "acme/sample:"),
                            ("port", 0), ("port", 65536), ("port", "http"), ("port", None)):
            with self.subTest(field=name, value=value):
                code, out, err = self.render({**MANIFEST, name: value})
                self.assertEqual((code, out, self.roles()), (2, "", []))
                self.assertRegex(err, rf"(?m)^\W*{name}: ")

    def test_a_role_is_replaced_only_with_force(self):
        self.assertEqual(self.render(MANIFEST)[0], 0)
        mine = self.app / "ansible/roles/web-app-cst-sample/mine.yml"
        mine.write_text("a: 1\n")
        code, _, err = self.render(MANIFEST)
        self.assertEqual((code, mine.is_file()), (2, True))
        self.assertIn("web-app-cst-sample", err)
        self.assertEqual((self.render(MANIFEST, "--force")[0], mine.is_file()), (0, False))

    def test_the_printed_snippet_names_the_address_the_tag_and_the_path(self):
        def git(*args):
            subprocess.run(["git", *args], cwd=self.app, check=True, capture_output=True)

        git("init", "--quiet")
        self.assertEqual(self.render(MANIFEST)[0], 0)
        git("remote", "add", "origin", "https://example.org/acme/sample.git")
        git("add", ".")
        git("commit", "--quiet", "--message", "role")
        git("tag", "v1.0.0")
        code, out, _ = self.render(MANIFEST, "--force")
        self.assertEqual(code, 0)
        snippet = yaml.safe_load(out.partition("applications:")[1] + out.partition("applications:")[2])
        source = {"url": "https://example.org/acme/sample.git", "version": "v1.0.0", "path": "ansible/roles/web-app-cst-sample"}
        self.assertEqual(snippet, {"applications": {"web-app-cst-sample": {"custom": True, "source": source}}})

    def test_an_imported_compose_file_renders_once_the_missing_fields_are_filled(self):
        for case in sorted(CASES.iterdir()):
            with self.subTest(case=case.name), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                path = self.app / f"{case.name}.yml"
                self.assertEqual(cli.main(["import", str(case / "compose.yml"), "--output", str(path)]), 0)
                manifest = {**MANIFEST, **yaml.safe_load(path.read_text(encoding="utf-8"))}
                free = f"free-{manifest['name']}"
                self.assertEqual(self.render({**manifest, "name": free}, "--force")[::2], (0, ""))


if __name__ == "__main__":
    unittest.main()
