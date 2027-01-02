import contextlib
import io
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from infinito_builder import cli, core

STAND_IN = Path(__file__).resolve().parent / "stand_in"
IDENTITY = {f"GIT_{who}_{what}": "test" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.origin, self.app = self.root / "origin", self.root / "app"
        shutil.copytree(STAND_IN, self.origin)
        self.app.mkdir()
        (self.app / "m.yml").write_text("name: shop\n")
        env = {**IDENTITY, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "XDG_CACHE_HOME": str(self.root / "cache")}
        patches = (mock.patch.dict(os.environ, env), mock.patch.object(core, "CORE_URL", self.origin.as_uri()))
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.git("init", "--quiet")
        for tag in ("v1.9.0", "v1.10.0"):
            (self.origin / "release.txt").write_text(tag)
            self.git("add", ".")
            self.git("commit", "--quiet", "--message", tag)
            self.git("tag", tag)

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.origin, check=True, capture_output=True)

    def rendered_by(self, *args):
        """
        Args:
            args: the options that choose the core.

        Returns:
            The release that rendered the role, or the message of the refusal.
        """
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = cli.main(["new", "--manifest", str(self.app / "m.yml"), "--target", str(self.app), "--force", *args])
        return err.getvalue() if code else (self.app / "ansible/roles/web-app-cst-shop/release.txt").read_text().strip()

    def test_the_named_release_the_checkout_or_the_latest_release_renders(self):
        self.assertEqual(self.rendered_by("--core", "v1.9.0"), "v1.9.0")
        self.assertEqual(self.rendered_by("--core", str(STAND_IN)), "checkout")
        self.assertEqual(self.rendered_by(), "v1.10.0")

    def test_a_folder_named_like_a_release_is_reached_by_its_path_alone(self):
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.root)
        shutil.copytree(STAND_IN, self.root / "v1.9.0")
        self.assertEqual(self.rendered_by("--core", "v1.9.0"), "v1.9.0")
        self.assertEqual(self.rendered_by("--core", "./v1.9.0"), "checkout")
        self.assertEqual(core.resolve(Path("v1.9.0")), self.root / "v1.9.0")

    def test_a_release_is_fetched_once_and_kept_in_the_cache_of_the_user(self):
        self.assertEqual(self.rendered_by("--core", "v1.9.0"), "v1.9.0")
        kept = self.root / "cache/infinito-builder/core"
        self.assertEqual([path.name for path in kept.iterdir()], ["v1.9.0"])
        shutil.rmtree(self.origin)
        self.assertEqual(self.rendered_by("--core", "v1.9.0"), "v1.9.0")
        self.assertIn(self.origin.as_uri().removeprefix("file://"), self.rendered_by("--core", "v1.10.0"))
        self.assertEqual([path.name for path in kept.iterdir()], ["v1.9.0"])

    def test_without_a_named_cache_folder_the_one_below_home_is_used(self):
        home = self.root / "home"
        home.mkdir()
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            del os.environ["XDG_CACHE_HOME"]
            self.rendered_by("--core", "v1.9.0")
        self.assertTrue((home / ".cache/infinito-builder/core/v1.9.0/release.txt").is_file())

    def test_a_release_without_the_skeleton_is_refused_and_not_kept(self):
        self.git("rm", "--quiet", core.SPARSE_FILE)
        self.git("commit", "--quiet", "--message", "x")
        self.git("tag", "v1.11.0")
        self.assertIn("v1.11.0 has no role skeleton", self.rendered_by())
        self.assertEqual(list((self.root / "cache/infinito-builder/core").iterdir()), [])

    def test_check_refuses_a_release_without_the_skeleton_too(self):
        (self.app / "ansible/roles/web-app-cst-shop").mkdir(parents=True)
        self.git("rm", "--quiet", core.SPARSE_FILE)
        self.git("commit", "--quiet", "--message", "x")
        self.git("tag", "v1.11.0")
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err), mock.patch.object(cli, "check") as checked:
            self.assertEqual(cli.main(["check", "--core", "v1.11.0", "--target", str(self.app)]), 2)
        self.assertIn("v1.11.0 has no role skeleton", err.getvalue())
        checked.assert_not_called()
        self.assertEqual(list((self.root / "cache/infinito-builder/checkout").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
