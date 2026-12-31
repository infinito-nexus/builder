import unittest

from infinito_builder.compose import manifest_from_compose


class ManifestFromComposeTest(unittest.TestCase):
    def test_maps_app_database_feature_and_lists_unmapped(self):
        compose = {
            "services": {
                "db": {"image": "postgres:16"},
                "web": {
                    "image": "ghcr.io/acme/web:1.2.3",
                    "ports": ["127.0.0.1:8080:3000/tcp"],
                    "environment": ["MODE=prod", "EMPTY"],
                    "volumes": ["data:/var/lib/web", "/srv/static"],
                },
                "cache": {"image": "redis:7"},
                "worker": {"image": "ghcr.io/acme/web:1.2.3"},
            }
        }
        manifest, unmapped = manifest_from_compose(compose)
        self.assertEqual(manifest["name"], "web")
        self.assertEqual(manifest["image"], "ghcr.io/acme/web:1.2.3")
        self.assertEqual(manifest["port"], 3000)
        self.assertEqual(manifest["database"], "postgres")
        self.assertEqual(manifest["features"], ["redis"])
        self.assertEqual(manifest["environment"], {"MODE": "prod", "EMPTY": ""})
        self.assertEqual(manifest["volumes"], ["/var/lib/web", "/srv/static"])
        self.assertEqual(unmapped, ["worker"])

    def test_long_port_syntax_and_mysql_maps_to_mariadb(self):
        compose = {
            "services": {
                "app": {"image": "acme/app:2", "ports": [{"target": 80, "published": 8000}],
                        "environment": {"A": 1, "B": None, "C": True}},
                "mysql": {"image": "mysql:8"},
            }
        }
        manifest, unmapped = manifest_from_compose(compose)
        self.assertEqual(manifest["port"], 80)
        self.assertEqual(manifest["database"], "mariadb")
        self.assertEqual(manifest["environment"], {"A": "1", "B": "", "C": "true"})
        self.assertEqual(unmapped, [])

    def import_app(self, **service):
        return manifest_from_compose({"services": {"web": {"image": "acme/web:1", "ports": ["80:80"], **service}}})

    def test_a_store_or_proxy_is_not_the_app_while_another_service_remains(self):
        for image in ("bitnami/postgresql:16", "redis:7", "localhost:5000/nginx:1", "docker.io/library/traefik:v3", "mongo:7",
                      "postgis/postgis:16-3.4", "mysql/mysql-server:8.0", "redis/redis-stack:7"):
            with self.subTest(image=image):
                manifest, _ = manifest_from_compose({"services": {
                    "cache": {"image": "redis:7"},
                    "first": {"image": image, "ports": ["1:1"]},
                    "web": {"image": "acme/web:1", "ports": ["80:3000"]},
                }})
                self.assertEqual((manifest["name"], manifest["port"]), ("web", 3000))

    def test_a_second_store_is_unmapped_and_a_registry_prefix_does_not_hide_the_first(self):
        manifest, unmapped = manifest_from_compose({"services": {
            "db": {"image": "registry.example:5000/bitnami/postgresql:16", "ports": ["5432:5432"]},
            "old": {"image": "mysql:8", "ports": ["3306:3306"]},
            "web": {"image": "acme/web:1", "ports": ["80:80"]},
        }})
        self.assertEqual((manifest["database"], unmapped), ("postgres", ["old"]))

    def test_a_proxy_is_the_app_when_no_other_service_publishes_a_port(self):
        manifest, unmapped = manifest_from_compose({"services": {
            "db": {"image": "postgres:16", "ports": ["5432:5432"]},
            "site": {"image": "nginx:1.27", "ports": ["80:80"]},
            "cron": {"image": "acme/cron:1"},
        }})
        self.assertEqual((manifest["name"], unmapped), ("site", ["cron"]))

    def test_a_variable_with_a_default_is_resolved(self):
        manifest, unmapped = self.import_app(
            image="${REGISTRY:-ghcr.io}/acme/web:${TAG-1.2}",
            ports=["${HOST:-80}:${PORT:-${INNER:-3000}}/tcp"],
            volumes=["${DATA:-./data}:/data", "${LOGS:?set it}:/logs:ro", {"source": "x", "target": "${T:-/long}"}],
        )
        self.assertEqual(manifest["image"], "ghcr.io/acme/web:1.2")
        self.assertEqual(manifest["port"], 3000)
        self.assertEqual(manifest["volumes"], ["/data", "/logs", "/long"])
        self.assertEqual(unmapped, [])

    def test_what_cannot_be_read_is_unmapped_and_not_guessed(self):
        for port in ("3000-3005:3000-3005", "80:${PORT}", "80:$PORT", "80:${PORT:?3000}", {"published": 80}):
            with self.subTest(port=port):
                manifest, unmapped = self.import_app(ports=[port])
                self.assertNotIn("port", manifest)
                self.assertEqual(unmapped, [f"web port {port}"])
        for volume in ("data:${TARGET}", "data:/srv/$NAME", "${DATA:?a:b}", {"type": "tmpfs"}):
            with self.subTest(volume=volume):
                manifest, unmapped = self.import_app(volumes=[volume])
                self.assertEqual((manifest["volumes"], unmapped), ([], [f"web volume {volume}"]))
        manifest, unmapped = self.import_app(image="acme/web:${TAG}")
        self.assertNotIn("image", manifest)
        self.assertEqual(unmapped, ["web image acme/web:${TAG}"])

    def test_an_environment_value_is_resolved_or_named_without_its_text(self):
        environment = ["MODE=${MODE:-prod}", "PRICE=5$$", "RAW=$${KEEP}", "PW=${PW}", "URL=http://$HOST/"]
        manifest, unmapped = self.import_app(environment=environment)
        self.assertEqual(manifest["environment"], {"MODE": "prod", "PRICE": "5$", "RAW": "${KEEP}"})
        self.assertEqual(unmapped, ["web environment PW", "web environment URL"])

    def test_the_first_readable_port_counts(self):
        manifest, unmapped = self.import_app(ports=["9000-9001:9000-9001", "80:3000"])
        self.assertEqual((manifest["port"], unmapped), (3000, ["web port 9000-9001:9000-9001"]))

    def test_no_published_port_leaves_app_fields_empty(self):
        manifest, unmapped = manifest_from_compose({"services": {"job": {"image": "acme/job:1"}}})
        self.assertNotIn("name", manifest)
        self.assertEqual(unmapped, ["job"])


if __name__ == "__main__":
    unittest.main()
