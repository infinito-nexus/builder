import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from infinito_builder import cli, core

SKELETON = """import json, pathlib, sys
if sys.argv[1] == "schema":
    print(json.dumps(json.loads(pathlib.Path("schema.json").read_text())))
    sys.exit()
manifest = json.load(sys.stdin)
if manifest["name"] == "full":
    sys.exit("port: no free port")
if manifest["name"] == "taken":
    sys.exit("name: is already served")
role = pathlib.Path(sys.argv[3]) / f"web-app-cst-{manifest['name']}"
role.mkdir(parents=True)
print(role)
"""
SCHEMA = """[
    {"name": "name", "help": "Name", "type": "string"},
    {"name": "port", "help": "Port", "type": "integer"},
    {"name": "database", "help": "DB", "type": "string", "choices": ["postgres", "none"], "default": "none"},
    {"name": "environment", "help": "Environment", "type": "string", "multiple": true, "default": []}
]"""


class CliTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.core, self.app = Path(tmp.name).resolve() / "core", Path(tmp.name).resolve() / "app"
        module = self.core.joinpath(*core.MODULE.split("."))
        module.mkdir(parents=True)
        (module / "__main__.py").write_text(SKELETON)
        (self.core / "schema.json").write_text(SCHEMA)
        self.app.mkdir()
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.app)

    def run_cli(self, *args, answers=()):
        err = io.StringIO()
        with mock.patch("builtins.input", side_effect=answers), contextlib.redirect_stdout(io.StringIO()):
            with contextlib.redirect_stderr(err):
                code = cli.main(list(args))
        return code, err.getvalue()

    def manifest(self):
        return yaml.safe_load((self.app / cli.MANIFEST).read_text())

    def test_the_default_target_is_the_current_directory(self):
        (self.app / "m.yml").write_text("name: shop")
        self.assertEqual(self.run_cli("new", "--manifest", "m.yml", "--core", str(self.core)), (0, ""))
        self.assertTrue((self.app / "ansible/roles/web-app-cst-shop").is_dir())
        self.assertFalse((self.core / "ansible").exists())

    def test_a_refused_answer_is_asked_again_with_its_reason(self):
        answers = ["", "shop", "many", "8080", "oracle", "postgres", ""]
        code, err = self.run_cli("new", "--core", str(self.core), answers=answers)
        self.assertEqual(code, 0)
        self.assertEqual([line.split(":")[0] for line in err.splitlines()], ["name", "port", "database"])
        self.assertIn("many", err)
        self.assertEqual(self.manifest(), {"name": "shop", "port": 8080, "database": "postgres", "environment": []})

    def test_only_the_field_core_refuses_is_asked_again(self):
        answers = ["taken", "8080", "", "", "shop"]
        code, err = self.run_cli("new", "--core", str(self.core), answers=answers)
        self.assertEqual((code, err), (0, "name: is already served\n"))
        self.assertEqual((self.manifest()["name"], self.manifest()["port"]), ("shop", 8080))

    def test_a_refusal_no_answer_can_change_ends_the_wizard(self):
        answers = ["full", "8080", "", "", "8081", "8082"]
        code, err = self.run_cli("new", "--core", str(self.core), answers=answers)
        self.assertEqual((code, err.splitlines().count("port: no free port")), (2, 3))
        self.assertIn(cli.MANIFEST, err)
        self.assertEqual(self.manifest()["port"], 8082)

    def test_the_end_of_the_input_ends_the_wizard(self):
        for answers in (["shop", EOFError()], ["taken", "8080", "", "", EOFError()]):
            with self.subTest(answers=answers):
                code, err = self.run_cli("new", "--core", str(self.core), answers=answers)
                self.assertEqual((code, err.splitlines()[-1]), (2, "the input ended before the last question"))

    def test_a_target_behind_a_link_keeps_its_name(self):
        link = self.app.parent / "link"
        link.symlink_to(self.app)
        role = core.render({"name": "shop"}, self.core, link / "roles")
        self.assertEqual(role.relative_to(link).as_posix(), "roles/web-app-cst-shop")

    def test_a_second_wrong_answer_with_the_same_message_is_asked_again(self):
        answers = ["taken", "8080", "", "", "taken", "shop"]
        code, _ = self.run_cli("new", "--core", str(self.core), answers=answers)
        self.assertEqual((code, self.manifest()["name"]), (0, "shop"))

    def test_an_environment_value_keeps_its_commas(self):
        answers = ["shop", "8080", "", "HOSTS=a,b", "MODE=x", ""]
        self.assertEqual(self.run_cli("new", "--core", str(self.core), answers=answers)[0], 0)
        self.assertEqual(self.manifest()["environment"], ["HOSTS=a,b", "MODE=x"])

    def test_import_names_the_required_fields_that_are_missing(self):
        service = {"image": "acme/web:1", "ports": ["80:3000-3001"]}
        (self.app / "compose.yml").write_text(yaml.safe_dump({"services": {"web": service}}))
        code, err = self.run_cli("import", "compose.yml", "--output", "out.yml")
        self.assertEqual(code, 0)
        last = err.splitlines()[-1]
        self.assertIn("out.yml", last)
        self.assertEqual(last.rsplit(": ", 1)[-1].split(", "), ["description", "homepage", "license", "port"])

    def test_the_wizard_makes_the_target_folder_before_it_asks(self):
        answers = ["shop", "8080", "", ""]
        self.assertEqual(self.run_cli("new", "--core", str(self.core), "--target", "a/b", answers=answers), (0, ""))
        self.assertTrue((self.app / "a/b" / cli.MANIFEST).is_file())

    def test_a_manifest_is_replaced_only_with_force(self):
        (self.app / cli.MANIFEST).write_text("name: mine\n")
        (self.app / "compose.yml").write_text("services: {web: {image: 'acme/web:1', ports: ['80:80']}}")
        answers = ["shop", "8080", "", ""]
        for args in (("new", "--core", str(self.core)), ("import", "compose.yml")):
            with self.subTest(command=args[0]):
                (self.app / cli.MANIFEST).write_text("name: mine\n")
                code, err = self.run_cli(*args)
                self.assertEqual((code, self.manifest()), (2, {"name": "mine"}))
                self.assertIn("--force", err)
                self.assertEqual(self.run_cli(*args, "--force", answers=answers)[0], 0)
                self.assertNotEqual(self.manifest()["name"], "mine")

    def test_a_file_that_cannot_be_read_ends_in_one_message(self):
        (self.app / "broken.yml").write_text("services: [")
        (self.app / "tag.yml").write_text("services: {web: !override {}}")
        (self.app / "list.yml").write_text("- web")
        (self.app / "deep.yml").write_text("[" * 5000)
        self.assertEqual(self.run_cli("import", "deep.yml"), (2, "the file is nested too deeply, flatten it\n"))
        for name in ("absent.yml", "broken.yml", "tag.yml", "list.yml"):
            for args in (("import", name), ("new", "--core", str(self.core), "--manifest", name)):
                with self.subTest(args=args):
                    code, err = self.run_cli(*args)
                    self.assertEqual(code, 2)
                    self.assertIn(name, err)
        self.assertFalse((self.app / cli.MANIFEST).exists())

    def test_the_latest_release_is_no_prerelease(self):
        listed = "".join(f"0\trefs/tags/{tag}\n" for tag in ("v1.9.0", "v1.10.0", "v2.0.0-rc1", "nightly"))
        with mock.patch.object(core.subprocess, "run", return_value=mock.Mock(stdout=listed)):
            self.assertEqual(core.latest_tag(), "v1.10.0")

    def test_a_date_in_a_manifest_reaches_core_as_text(self):
        (self.app / "m.yml").write_text("name: 2026-12-31")
        self.assertEqual(self.run_cli("new", "--manifest", "m.yml", "--core", str(self.core)), (0, ""))
        self.assertTrue((self.app / "ansible/roles/web-app-cst-2026-12-31").is_dir())

    def test_a_core_that_is_neither_a_folder_nor_a_release_is_refused(self):
        with mock.patch.object(core, "fetch", side_effect=str):
            self.assertEqual(core.resolve("v18.0.0"), "v18.0.0")
            for value in ("main", "../../x", "/v1.2.3", "v1.2.3\n", "--upload-pack=x", ""):
                with self.subTest(value=value), self.assertRaisesRegex(core.CoreError, "--core"):
                    core.resolve(value)


if __name__ == "__main__":
    unittest.main()
