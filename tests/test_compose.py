import tempfile
import unittest
from pathlib import Path

from infinito_builder import compose as importer


def manifest_from_compose(compose):
    return importer.manifest_from_compose(compose, "/nowhere")


class ManifestFromComposeTest(unittest.TestCase):
    def test_maps_app_database_feature_and_lists_unmapped(self):
        compose = {
            "services": {
                "db": {"image": "postgres:16"},
                "web": {
                    "image": "ghcr.io/acme/web:1.2.3",
                    "ports": ["127.0.0.1:8080:3000/tcp"],
                    "environment": ["MODE=prod", "EMPTY=", "SHELL"],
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
        self.assertEqual(unmapped, ["worker", "web environment SHELL"])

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
        self.assertEqual(manifest["environment"], {"A": "1", "C": "true"})
        self.assertEqual(unmapped, ["app environment B"])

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
            volumes=["${DATA:-./data}:/data", "${LOGS:?set it}:/logs", {"source": "x", "target": "${T:-/long}"}],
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

    def test_a_plain_port_goes_before_a_tls_port_and_every_other_port_is_named(self):
        for ports, port, rest in (
            (["443:443", "80:3000"], 3000, ["443:443"]),
            (["53:53/udp", "80:80/TCP"], 80, ["53:53/udp"]),
            ([{"target": 53, "protocol": "udp"}, {"target": 80}], 80, [{"target": 53, "protocol": "udp"}]),
            (["127.0.0.1:80:80", "[::1]:80:80"], 80, []),
            (["443:443"], 443, []),
            (["22:22", "443:443"], 443, ["22:22"]),
            (["222:22", "3000:3000"], 3000, ["222:22"]),
            ([{"target": 81, "protocol": 6}, {"target": 80, "protocol": "${P:-tcp}"}], 80, [{"target": 81, "protocol": 6}]),
        ):
            with self.subTest(ports=ports):
                manifest, unmapped = self.import_app(ports=ports)
                self.assertEqual((manifest["port"], unmapped), (port, [f"web port {entry}" for entry in rest]))

    def test_a_service_that_publishes_udp_only_is_not_the_app(self):
        manifest, unmapped = manifest_from_compose({"services": {
            "dns": {"image": "acme/dns:1", "ports": ["53:53/udp"]},
            "web": {"image": "acme/web:1", "ports": ["80:80"]},
        }})
        self.assertEqual((manifest["name"], unmapped), ("web", ["dns"]))

    def test_a_mount_from_the_host_is_named_and_no_empty_volume_hides_it(self):
        for volume in ("/var/run/docker.sock:/var/run/docker.sock", "./web.conf:/etc/web.conf", "./conf:/etc/web:ro", ".:/app",
                       "../:/app", "~/.ssh:/ssh", "/:/rootfs", "/etc/localtime:/etc/localtime", "/run/dbus:/dbus",
                       "./conf:/etc/web:z,ro", {"type": "bind", "source": "/proc", "target": "/host"},
                       {"type": "bind", "source": "./conf", "target": "/conf", "read_only": True},
                       "${PWD}:/app", "$PWD:/src", "${PWD:?}:/app", "${HOME:-/root}:/x", "./src:/usr/src/app", "${SOCKET}:/var/run/docker.sock", "${CONF}:/conf:ro",
                       "${PWD}/web.conf:/conf/web.conf", "$HOME/.ssh:/ssh", "./Caddyfile:/etc/caddy/Caddyfile", "~:/home",
                       "./html:/usr/share/nginx/html", "/var/run/dbus:/dbus",
                       {"type": "bind", "source": "web.conf", "target": "/conf"},
                       {"type": "tmpfs", "target": "/cache"}):
            with self.subTest(volume=volume):
                manifest, unmapped = self.import_app(volumes=[volume])
                self.assertEqual((manifest["volumes"], unmapped), ([], [f"web volume {volume}"]))

    def test_a_file_without_an_ending_is_named(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "Procfile").touch()
            Path(folder, "files").mkdir()
            service = {"ports": ["80:80"], "volumes": ["./Procfile:/app/Procfile", "./files:/files", "./later:/later"]}
            manifest, unmapped = importer.manifest_from_compose({"services": {"web": service}}, folder)
        self.assertEqual((manifest["volumes"], unmapped), (["/files", "/later"], ["web volume ./Procfile:/app/Procfile"]))

    def test_a_folder_the_app_writes_to_becomes_a_volume(self):
        volumes = ["./data:/data", "${PWD}/logs:/logs", "./up:/usr/src/app/up", "./es:/usr/share/es/data", "${UP}:/up",
                   "/srv/web:/files", "named:/etc/web:ro", {"type": "volume", "source": "v", "target": "/v"}]
        manifest, unmapped = self.import_app(volumes=volumes)
        self.assertEqual((manifest["volumes"], unmapped), (["/data", "/logs", "/usr/src/app/up", "/usr/share/es/data", "/up", "/files", "/etc/web", "/v"], []))

    def test_a_key_that_maps_onto_nothing_is_named_without_its_text(self):
        _, unmapped = self.import_app(env_file=".env", command="run --token=x", secrets=[], tmpfs="/cache", privileged=True, restart="always",
                                      user=0, init=False, devices=[], deploy={"resources": {}})
        self.assertEqual(unmapped, ["web env_file", "web command", "web tmpfs", "web privileged", "web user", "web deploy"])

    def test_a_service_without_a_body_is_unmapped_and_another_form_is_refused(self):
        manifest, unmapped = manifest_from_compose({"services": {"idle": None}})
        self.assertEqual((manifest["database"], unmapped), ("none", ["idle"]))
        for services in (["web"], {"web": "acme/web:1"}, {"web": {"ports": "8080:80"}}, {"web": {"ports": {8080: 80}}},
                         {"web": {"volumes": 5}}, {"web": {"environment": 5}}):
            with self.subTest(services=services), self.assertRaisesRegex(ValueError, "services: "):
                manifest_from_compose({"services": services})

    def test_a_broken_variable_is_named_without_its_text(self):
        for item in ("PASSWORD: s3cret", {"TOKEN": "s3cret"}, {"URL": "http://a?b=s3cret"}, ["TOKEN=s3cret"], 5):
            with self.subTest(item=item):
                manifest, unmapped = self.import_app(environment=["discovery.type=single-node", item, "Strings:Main=Host=db"])
                self.assertEqual(manifest["environment"], {"discovery.type": "single-node", "Strings:Main": "Host=db"})
                self.assertEqual(unmapped, ["web environment entry 2"])

    def test_an_included_file_is_named(self):
        self.assertEqual(manifest_from_compose({"include": ["other.yml"]})[1], ["include"])

    def test_a_store_with_a_web_address_is_the_app_when_nothing_else_publishes(self):
        manifest, _ = manifest_from_compose({"services": {
            "files": {"image": "minio/minio:1", "ports": ["9000:9000"]}, "buckets": {"image": "minio/mc:1"},
        }})
        self.assertEqual((manifest["name"], manifest["port"]), ("files", 9000))
        manifest, unmapped = manifest_from_compose({"services": {
            "db": {"image": "mongo:7", "ports": ["27017:27017"]}, "job": {"image": "acme/job:1"},
        }})
        self.assertEqual(("name" in manifest, unmapped), (False, ["db", "job"]))

    def test_no_published_port_leaves_app_fields_empty(self):
        manifest, unmapped = manifest_from_compose({"services": {"job": {"image": "acme/job:1"}}})
        self.assertNotIn("name", manifest)
        self.assertEqual(unmapped, ["job"])


if __name__ == "__main__":
    unittest.main()
