import tempfile
import unittest
from pathlib import Path

import yaml

from infinito_builder import load_compose, manifest_from_compose

CASES = sorted((Path(__file__).resolve().parent / "cases").iterdir())


class ImportCaseTest(unittest.TestCase):
    maxDiff = None

    def test_each_case_gives_the_manifest_a_person_would_write(self):
        for case in CASES:
            with self.subTest(case=case.name):
                expected = yaml.safe_load((case / "expected.yml").read_text(encoding="utf-8"))
                manifest, unmapped = manifest_from_compose(load_compose(case / "compose.yml"), case)
                self.assertEqual({"manifest": manifest, "unmapped": unmapped}, expected)

    def test_every_service_is_mapped_or_named(self):
        for case in CASES:
            with self.subTest(case=case.name):
                compose = load_compose(case / "compose.yml")
                manifest, unmapped = manifest_from_compose(compose, case)
                named = {entry.split(" ", 1)[0] for entry in unmapped if " " not in entry}
                stores = len(manifest["features"]) + (manifest["database"] != "none")
                self.assertEqual(len(compose["services"]), len(named) + stores + ("name" in manifest))


class LoadComposeTest(unittest.TestCase):
    def load(self, text):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "compose.yml"
            path.write_text(text, encoding="utf-8")
            return load_compose(path)

    def test_a_service_that_stands_twice_is_refused_and_not_dropped(self):
        with self.assertRaisesRegex(yaml.YAMLError, "web"):
            self.load("services:\n  web: {image: 'a:1'}\n  web: {image: 'b:1'}\n")

    def test_a_shared_block_may_be_changed_by_each_service(self):
        compose = self.load(
            "x-base: &base\n  image: acme/web:1\n  user: '1'\n"
            "x-more: &more\n  <<: *base\n  user: '2'\n"
            "services:\n  web:\n    <<: *more\n    ports: ['80:80']\n  jobs:\n    <<: *more\n    user: '3'\n"
        )
        self.assertEqual({name: body["user"] for name, body in compose["services"].items()}, {"web": "2", "jobs": "3"})


if __name__ == "__main__":
    unittest.main()
