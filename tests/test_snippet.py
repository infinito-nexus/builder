import os
import subprocess
import tempfile
import unittest.mock
from pathlib import Path

import yaml

from infinito_builder.snippet import inventory_snippet

IDENTITY = {f"GIT_{who}_{what}": "test" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
NO_VERSION = "<tag or full commit sha>"


class SnippetTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = Path(tmp.name).resolve()
        clean = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull, **IDENTITY}
        env = unittest.mock.patch.dict(os.environ, clean)
        env.start()
        self.addCleanup(env.stop)
        self.role = self.app / "ansible/roles/web-app-cst-shop"
        self.role.mkdir(parents=True)
        (self.role / "main.yml").write_text("a: 1\n")
        self.git("init", "--quiet")

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.app, check=True, capture_output=True)

    def release(self, *paths):
        self.git("add", *paths)
        self.git("commit", "--quiet", "--allow-empty", "--message", "x")
        self.git("tag", "v1.0.0")

    def source(self):
        return yaml.safe_load(inventory_snippet(self.role, self.app))["applications"]["web-app-cst-shop"]["source"]

    def test_a_tag_that_holds_the_role_is_named(self):
        self.release(".")
        self.assertEqual(self.source()["version"], "v1.0.0")

    def test_a_tag_without_the_role_as_it_lies_there_is_not_named(self):
        (self.app / ".gitignore").write_text("ansible\n")
        self.release(".gitignore")
        self.assertEqual(self.source()["version"], NO_VERSION)
        (self.app / ".gitignore").unlink()
        self.assertEqual(self.source()["version"], NO_VERSION)

    def test_a_changed_role_is_not_the_one_of_the_tag(self):
        self.release(".")
        self.git("config", "status.showUntrackedFiles", "no")
        (self.role / "new.yml").write_text("a: 2\n")
        self.assertEqual(self.source()["version"], NO_VERSION)
        (self.role / "new.yml").unlink()
        (self.role / "main.yml").write_text("a: 2\n")
        self.assertEqual(self.source()["version"], NO_VERSION)

    def test_a_login_in_the_address_stays_out_of_the_snippet(self):
        for remote, shown in (
            ("https://user:pass@example.org/a/b.git", "https://example.org/a/b.git"),
            ("https://token@example.org/a@b.git", "https://example.org/a@b.git"),
            ("HTTPS://u:p@q@example.org/a.git", "HTTPS://example.org/a.git"),
            ("git@example.org:a/b.git", "git@example.org:a/b.git"),
            ("ssh://git@example.org/a/b.git", "ssh://git@example.org/a/b.git"),
            ("ssh://git:pass@example.org/a.git", "ssh://git@example.org/a.git"),
            ("ftp://user:pass@example.org/a.git", "ftp://example.org/a.git"),
            ("https://example.org/a.git?private_token=x", "https://example.org/a.git"),
            ("https://example.org?account=builder@example.net", "<git url of this repository>"),
            ("https://user:pa?ss@example.org/a.git", "<git url of this repository>"),
        ):
            with self.subTest(remote=remote):
                self.git("config", "remote.origin.url", remote)
                self.assertEqual(self.source()["url"], shown)

    def test_a_machine_without_git_gets_the_placeholders(self):
        with unittest.mock.patch.dict(os.environ, {"PATH": ""}):
            self.assertEqual(self.source()["version"], NO_VERSION)


if __name__ == "__main__":
    unittest.main()
