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

    def test_a_role_in_a_folder_of_the_repository_is_found_from_its_root(self):
        part = self.app / "shops/backend"
        role = part / "ansible/roles/web-app-cst-shop"
        role.mkdir(parents=True)
        (role / "main.yml").write_text("a: 1\n")
        self.release(".")
        source = yaml.safe_load(inventory_snippet(role, part))["applications"]["web-app-cst-shop"]["source"]
        self.assertEqual((source["version"], source["path"]), ("v1.0.0", "shops/backend/ansible/roles/web-app-cst-shop"))
        subprocess.run(["git", "cat-file", "-e", f"v1.0.0:{source['path']}/main.yml"], cwd=self.app, check=True)
        self.assertEqual(self.source()["path"], "ansible/roles/web-app-cst-shop")

    def test_a_folder_without_a_repository_gives_the_path_and_two_placeholders(self):
        with tempfile.TemporaryDirectory() as folder:
            role = Path(folder).resolve() / "ansible/roles/web-app-cst-shop"
            role.mkdir(parents=True)
            source = yaml.safe_load(inventory_snippet(role, Path(folder).resolve()))["applications"]["web-app-cst-shop"]["source"]
        self.assertEqual(source, {"url": "<git url of this repository>", "version": NO_VERSION, "path": "ansible/roles/web-app-cst-shop"})

    def test_a_change_git_was_told_to_overlook_counts(self):
        self.release(".")
        for mark in ("assume-unchanged", "skip-worktree"):
            with self.subTest(mark=mark):
                self.git("update-index", f"--{mark}", "ansible/roles/web-app-cst-shop/main.yml")
                (self.role / "main.yml").write_text("a: 2\n")
                self.assertEqual(self.source()["version"], NO_VERSION)
                (self.role / "main.yml").write_text("a: 1\n")
                self.git("update-index", f"--no-{mark}", "ansible/roles/web-app-cst-shop/main.yml")
                self.assertEqual(self.source()["version"], "v1.0.0")

    def test_a_question_git_does_not_answer_gives_no_version(self):
        self.release(".")
        self.git("config", "status.showUntrackedFiles", "nonsense")
        self.assertEqual(self.source()["version"], NO_VERSION)
        self.git("config", "--unset", "status.showUntrackedFiles")
        self.assertEqual(self.source()["version"], "v1.0.0")
        (self.app / ".git/index").write_bytes(b"broken")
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
            ("https://example.org/a.git#main", "https://example.org/a.git"),
            ("https://user:pass@example.org/a.git?b=c#d@e", "https://example.org/a.git"),
            ("https://example.org#main", "https://example.org"),
            ("git@example.org:a/b.git#main", "git@example.org:a/b.git"),
            ("https://user:pa#ss@example.org/a.git", "<git url of this repository>"),
            ("https://to#ken@example.org/a.git", "<git url of this repository>"),
            ("ssh://git:pa#ss@example.org/a.git", "<git url of this repository>"),
            ("user:pa#ss@example.org:a/b.git", "<git url of this repository>"),
            ("to#ken@example.org:a/b.git", "<git url of this repository>"),
            ("user:pass@example.org:a/b.git", "<git url of this repository>"),
            ("https://user:pa/ss@example.org/a.git", "<git url of this repository>"),
            ("https://example.org:8443/a.git", "https://example.org:8443/a.git"),
            ("ssh://git@[2001:db8::1]:22/a.git", "ssh://git@[2001:db8::1]:22/a.git"),
        ):
            with self.subTest(remote=remote):
                self.git("config", "remote.origin.url", remote)
                self.assertEqual(self.source()["url"], shown)

    def test_a_machine_without_git_gets_the_placeholders(self):
        with unittest.mock.patch.dict(os.environ, {"PATH": ""}):
            self.assertEqual(self.source()["version"], NO_VERSION)


if __name__ == "__main__":
    unittest.main()
