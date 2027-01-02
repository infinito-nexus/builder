import contextlib
import io
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from infinito_builder import cli, core

STAND_IN = Path(__file__).resolve().parent / "stand_in"


class CliTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.core, self.app = Path(tmp.name).resolve() / "core", Path(tmp.name).resolve() / "app"
        shutil.copytree(STAND_IN, self.core)
        self.app.mkdir()
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.app)

    def run_cli(self, *args, answers=()):
        err = io.StringIO()
        out = contextlib.redirect_stdout(io.StringIO())
        with mock.patch("builtins.input", side_effect=answers), out, contextlib.redirect_stderr(err):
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

    def test_import_prints_every_service_it_cannot_map(self):
        services = {"web": {"image": "acme/web:1", "ports": ["80:80"]}, "db": {"image": "postgres:18"}, "old": {"image": "mysql:8"}, "jobs": None}
        (self.app / "compose.yml").write_text(yaml.safe_dump({"services": services}, sort_keys=False))
        code, err = self.run_cli("import", "compose.yml")
        self.assertEqual((code, err.splitlines()[:-1]), (0, ["unmapped: old", "unmapped: jobs"]))

    def test_a_broken_file_is_named_by_place_and_kind_without_what_stands_in_it(self):
        for text, line, kind in (
            ("a: 1\nPASSWORD: !0a1b2c\n", 2, "could not determine a constructor"),
            ("a: 1\nPASSWORD: *0a1b2c\n", 2, "found undefined alias"),
            ("a: 1\nb: 2\nPASSWORD: !0a1b2c!x y\n", 3, "found undefined tag handle"),
            ("a: 1\n b: 0a1b2c\n", 2, "mapping values are not allowed here"),
            ("a: 1\n---\nPASSWORD: 0a1b2c\n", 2, "but found another document (expected a single document in the stream)"),
            ("a: &0a1b2c 1\nb: &0a1b2c 2\n", 2, "second occurrence (found duplicate anchor …; first occurrence)"),
        ):
            (self.app / "broken.yml").write_text(text)
            for command in (["import", "broken.yml"], ["new", "--core", str(self.core), "--manifest", "broken.yml"]):
                with self.subTest(text=text, command=command[0]):
                    code, err = self.run_cli(*command)
                    self.assertEqual((code, err.startswith(f"broken.yml, line {line}: {kind}")), (2, True), err)
                    self.assertNotIn("0a1b2c", err)

    def test_a_key_that_stands_twice_is_shown_only_when_it_is_a_plain_name(self):
        for key, shown in (("API_KEY=0a1b2c", "a key"), ("API_KEY 0a1b2c", "a key"), ("my-app_1.x", "my-app_1.x")):
            with self.subTest(key=key):
                (self.app / "twice.yml").write_text(f"{key}:\n{key}:\n")
                self.assertEqual(self.run_cli("import", "twice.yml"), (2, f"twice.yml, line 1: {shown} stands twice\n"))

    def test_a_value_that_does_not_fit_its_tag_is_never_shown(self):
        for value in ("!!int 0a1b2c", "!!int ''", "!!float 0a1b2c", "!!bool 0a1b2c", "!!timestamp 0a1b2c"):
            (self.app / "tag.yml").write_text(f"PASSWORD: {value}\n")
            for command in (["import", "tag.yml"], ["new", "--core", str(self.core), "--manifest", "tag.yml"]):
                with self.subTest(value=value, command=command[0]):
                    self.assertEqual(self.run_cli(*command), (2, "tag.yml: holds a value that cannot be read\n"))

    def test_import_shows_control_characters_escaped(self):
        (self.app / "compose.yml").write_text('services: {"old\\e[2J\\r\\n\\x9b\\u202eü": null, 5: null}', encoding="utf-8")
        _, err = self.run_cli("import", "compose.yml")
        self.assertIn("unmapped: old\\x1b[2J\\r\\n\\x9b\\u202eü\nunmapped: 5\n", err)
        (self.app / "compose.yml").write_text('services: {"old\\e[2J": 5}', encoding="utf-8")
        code, err = self.run_cli("import", "compose.yml", "--force")
        self.assertEqual((code, "old\\x1b[2J" in err, "\x1b" in err), (2, True, False), err)

    def test_the_name_of_a_service_adds_no_line_to_an_error(self):
        for body, told in (("5", "is not a mapping"), ("{image: [x]}", "image is no text"), ("{ports: 5}", "ports is not a list")):
            (self.app / "compose.yml").write_text(f'services: {{"web\\nwrote it": {body}}}')
            with self.subTest(body=body):
                self.assertEqual(self.run_cli("import", "compose.yml"), (2, f"services: web\\nwrote it: {told}\n"))

    def test_a_file_in_another_encoding_is_named_with_the_place(self):
        for before in (2, 20000):
            (self.app / "latin.yml").write_bytes(("#".ljust(before) + "ü\nservices: {}\n").encode("latin-1"))
            code, err = self.run_cli("import", "latin.yml")
            with self.subTest(before=before):
                self.assertEqual((code, err.startswith("latin.yml: 'utf-8' codec"), f"position {before}:" in err), (2, True, True), err)

    def test_a_file_that_takes_gigabytes_or_hours_to_read_is_refused(self):
        levels = "".join(f"a{step}: &a{step} [{', '.join([f'*a{step - 1}'] * 10)}]\n" for step in range(1, 10))
        long, nested = f"{'1:' * 5000}1", f"{'!!int [' * 60}xx{']' * 60}"
        numbers = (f"a: !!int {long}\n", f"a: !!int {{=: '{long}'}}\n", f"a: {nested}\n")
        for text in (f"a0: &a0 [x]\n{levels}", "a: &a [*a]\n", *numbers):
            (self.app / "small.yml").write_text(text)
            for command in (["import", "small.yml"], ["new", "--core", str(self.core), "--manifest", "small.yml"]):
                with self.subTest(text=text[:12], command=command[0]):
                    told = "small.yml, line 1: holds too much to read, use fewer aliases and shorter values\n"
                    self.assertEqual(self.run_cli(*command), (2, told))

    def test_a_compose_file_may_share_a_part_between_its_services(self):
        (self.app / "shared.yml").write_text(
            'x-app: &app {image: "acme/shop:1"}\nservices: {web: {<<: *app, ports: ["8080:80"]}, worker: {<<: *app}}\n'
        )
        self.assertEqual(self.run_cli("import", "shared.yml")[0], 0)
        self.assertIn("image: acme/shop:1\n", (self.app / cli.MANIFEST).read_text())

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
        with mock.patch.object(core.subprocess, "run", return_value=mock.Mock(stdout=listed, returncode=0)):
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

    def test_import_names_a_mounted_file_that_has_no_suffix(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"HOME": f"{tmp}/home"}):
            folder = Path(tmp)
            (folder / "home/shop").mkdir(parents=True)
            (folder / "home/shop/users").write_text("")
            (folder / "crontab").write_text("")
            (folder / "files").mkdir()
            (folder / "compose.yml").write_text("services: {web: {image: 'acme/web:1', ports: ['80:80'], "
                                                "volumes: ['./crontab:/app/crontab', './files:/app/files', '~/shop/users:/auth/a', '$HOME/shop/users:/auth/b']}}")
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                cli.main(["import", str(folder / "compose.yml"), "--output", str(folder / "m.yml")])
            self.assertEqual(yaml.safe_load((folder / "m.yml").read_text())["volumes"], ["/app/files"])
            for named in ("./crontab:/app/crontab", "~/shop/users:/auth/a", "$HOME/shop/users:/auth/b"):
                self.assertIn(f"unmapped: web volume {named}\n", err.getvalue())


if __name__ == "__main__":
    unittest.main()
