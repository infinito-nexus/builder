import contextlib
import hashlib
import io
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import yaml

from infinito_builder import cli, core

STAND_IN = Path(__file__).resolve().parent / "stand_in"
ROLE = "web-app-cst-shop"
LONGEST_WAIT = 30
IDENTITY = {f"GIT_{who}_{what}": "test" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}


def digests(folder):
    """
    Args:
        folder: a folder.

    Returns:
        The mode, the times, the links and the content of each file below it,
        .git included.
    """
    files = {path.relative_to(folder).as_posix(): path for path in folder.rglob("*") if path.is_file()}
    states = {name: path.lstat() for name, path in files.items()}
    return {
        name: (state.st_mode, state.st_nlink, state.st_mtime_ns, state.st_ctime_ns, hashlib.sha256(files[name].read_bytes()).hexdigest())
        for name, state in states.items()
    }


class CheckTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.core, self.app, self.home = root / "core", root / "app", root / "home"
        self.home.mkdir()
        clean = {name: text for name, text in os.environ.items() if not name.startswith(("GIT_", "INFINITO_"))}
        self.env = {**clean, **IDENTITY, "HOME": str(self.home), "GIT_CONFIG_NOSYSTEM": "1", "STAND_IN": str(root / "seen")}
        self.env.pop("XDG_CACHE_HOME", None)
        self.seen = root / "seen"
        self.seen.mkdir()
        patched = mock.patch.dict(os.environ, self.env, clear=True)
        patched.start()
        self.addCleanup(patched.stop)
        self.repository()
        (self.app / "ansible/roles" / ROLE).mkdir(parents=True)
        (self.app / "ansible/roles" / ROLE / "main.yml").write_text("a: 1\n")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.core, check=True, capture_output=True, text=True).stdout.strip()

    def repository(self):
        shutil.copytree(STAND_IN, self.core)
        self.git("init", "--quiet")
        self.git("add", ".")
        self.git("commit", "--quiet", "--message", "core")

    def check(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["check", "--core", str(self.core), "--target", str(self.app), *args])
        return code, out.getvalue() + err.getvalue()

    def left_over(self):
        return [path for path in self.home.rglob("*") if path.is_file()]

    def test_the_core_gets_the_role_through_its_own_inventory_and_runs_its_tests(self):
        self.assertEqual(self.check()[0], 0)
        inventory = yaml.safe_load((self.seen / "inventory.yml").read_text())
        source = inventory["applications"][ROLE]
        self.assertEqual(source, {"custom": True, "source": {"url": str(self.app), "path": f"ansible/roles/{ROLE}"}})
        self.assertIn(ROLE, yaml.safe_load((self.seen / "hosts.yml").read_text())["all"]["children"])
        self.assertEqual((self.seen / "roles").read_text().splitlines(), [f"roles/{ROLE}/main.yml"])

    def test_the_copy_never_lies_in_the_checkout_of_the_user(self):
        elsewhere = self.home / "elsewhere"
        other = self.home / "other"
        shutil.copytree(STAND_IN, other)
        for first in (self.core, self.core / "copies", other, other / "copies"):
            with self.subTest(first=first), mock.patch.dict(os.environ, {"INFINITO_WORKTREE_ROOTS": f"{first}:{elsewhere}"}):
                self.assertEqual(self.check()[0], 0)
                self.assertTrue((self.seen / "folder").read_text().startswith(str(elsewhere)))
        with mock.patch.dict(os.environ, {"INFINITO_WORKTREE_ROOTS": str(self.core)}):
            code, told = self.check()
        self.assertEqual((code, "INFINITO_WORKTREE_ROOTS" in told, (self.core / "copies").exists()), (2, True, False))

    def test_the_checkout_of_the_user_stays_as_it_is(self):
        (self.core / "mine.txt").write_text("not committed\n")
        before = digests(self.core)
        for ending in ("pass", "fail"):
            with self.subTest(ending=ending), mock.patch.dict(os.environ, {"STAND_IN_ENDS": ending}):
                code, _ = self.check()
                self.assertEqual((code, digests(self.core), self.left_over()), (0 if ending == "pass" else 2, before, []))
                self.assertNotEqual((self.seen / "folder").read_text().strip(), str(self.core))

    def test_a_copy_that_cannot_be_deleted_is_named(self):
        with mock.patch.object(shutil, "rmtree"), self.assertLogs("infinito_builder.check", "WARNING") as logs:
            self.assertEqual(self.check()[0], 0)
        self.assertIn(str(Path((self.seen / "folder").read_text().strip()).parent), logs.output[0])

    def test_a_check_that_is_broken_off_leaves_nothing_behind(self):
        before = digests(self.core)
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal=number.name):
                (self.seen / "child").unlink(missing_ok=True)
                command = [sys.executable, "-m", "infinito_builder.cli", "check", "--core", str(self.core), "--target", str(self.app)]
                run = subprocess.Popen(command, env={**self.env, "STAND_IN_ENDS": "never"}, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
                child = self.child(run)
                run.send_signal(number)
                told = run.communicate(timeout=LONGEST_WAIT)[1]
                self.assertEqual((run.returncode, digests(self.core), self.left_over()), (130, before, []))
                self.assertIn("broken off", told)
                self.wait_for(lambda child=child: not Path(f"/proc/{child}").exists())

    def child(self, run):
        """
        Args:
            run: the running check.

        Returns:
            The process id of the test that the stand-in core has started.
        """
        file = self.seen / "child"
        self.wait_for(lambda: run.poll() is not None or file.is_file() and file.read_text().strip())
        self.assertIsNone(run.poll(), "the check ended before its tests started")
        return file.read_text().strip()

    def wait_for(self, holds):
        deadline = time.monotonic() + LONGEST_WAIT
        while not holds():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)

    def test_the_run_uses_nothing_of_the_shell_that_belongs_to_another_checkout(self):
        elsewhere = {"INFINITO_STACK_NAME": "mine", "VENV": "/opt/mine", "VIRTUAL_ENV": "/opt/mine", "PYTHONPATH": "/opt/mine",
                     "MAKEFLAGS": "-n", "GIT_DIR": str(self.core / ".git"), "INFINITO_TEST_RUNNER": "host", "HTTPS_PROXY": "http://proxy.example"}
        with mock.patch.dict(os.environ, elsewhere):
            self.assertEqual(self.check()[0], 0)
        seen = dict(line.split("=", 1) for line in (self.seen / "environment").read_text().splitlines() if "=" in line)
        self.assertEqual((seen["INFINITO_TEST_RUNNER"], seen["HTTPS_PROXY"]), ("host", "http://proxy.example"))
        for name in ("INFINITO_STACK_NAME", "VIRTUAL_ENV", "PYTHONPATH", "GIT_DIR"):
            self.assertNotIn(name, seen)
        self.assertTrue(seen["VENV"].startswith(str(self.home)))

    def test_the_place_of_the_image_mirror_reaches_the_tests_of_the_core(self):
        with mock.patch.dict(os.environ, {"INFINITO_GHCR_MIRROR_REPOSITORY": "someone/mirror"}):
            self.assertEqual(self.check()[0], 0)
        self.assertIn("INFINITO_GHCR_MIRROR_REPOSITORY=someone/mirror", (self.seen / "environment").read_text().splitlines())

    def test_what_is_not_committed_in_the_core_is_named_as_left_out(self):
        self.assertNotIn("not committed", self.check()[1])
        (self.core / "mine.txt").write_text("x\n")
        self.assertIn("not committed", self.check()[1])

    def test_a_target_without_a_role_and_a_core_without_git_are_refused(self):
        code, told = self.check("--target", str(self.home))
        self.assertEqual((code, "web-app-cst-" in told), (2, True))
        with mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": str(self.app.parent)}):
            code, told = self.check("--core", str(self.app))
        self.assertEqual((code, "not a git repository" in told, self.left_over()), (2, True, []))

    def test_a_release_is_fetched_whole_and_only_once(self):
        self.git("tag", "v1.2.3")
        with mock.patch.object(core, "CORE_URL", self.core.as_uri()):
            self.assertEqual(self.check("--core", "v1.2.3")[0], 0)
        self.assertEqual((self.seen / "head").read_text().strip(), self.git("rev-parse", "HEAD"))
        with mock.patch.object(core, "CORE_URL", (self.core / "gone").as_uri()):
            self.assertEqual(self.check("--core", "v1.2.3")[0], 0)

    def test_no_other_command_runs_the_tests_of_the_core(self):
        (self.app / "compose.yml").write_text("services: {web: {image: 'acme/web:1', ports: ['80:80']}}")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            answers = ["container", "shop", "A shop", "https://example.org/", "MIT", "acme/shop:1", "80"]
            with mock.patch("builtins.input", side_effect=[*answers, *[""] * 20]), mock.patch.object(cli, "serve") as serve:
                asked = [cli.main(["new", "--core", str(self.core), "--target", str(self.home), "--force"]), cli.main(["serve", "--core", str(self.core)])]
            serve.assert_called_once()
            codes = [
                *asked,
                cli.main(["import", str(self.app / "compose.yml"), "--output", str(self.app / "m.yml")]),
                cli.main(["new", "--manifest", str(self.app / "m.yml"), "--core", str(self.core), "--target", str(self.app)]),
            ]
        self.assertEqual((codes, list(self.seen.iterdir())), ([0, 0, 0, 0], []))


if __name__ == "__main__":
    unittest.main()
