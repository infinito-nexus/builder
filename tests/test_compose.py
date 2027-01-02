import datetime
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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

    def test_a_port_that_does_not_exist_is_never_the_one_of_the_app(self):
        for ports, port, rest in (
            (["80:0", "80:3000"], 3000, ["80:0"]),
            (["70000", "443:443"], 443, ["70000"]),
            ([{"target": 65536}, "80:65535"], 65535, [{"target": 65536}]),
            (["99999:1"], 1, []),
        ):
            with self.subTest(ports=ports):
                manifest, unmapped = self.import_app(ports=ports)
                self.assertEqual((manifest["port"], unmapped), (port, [f"web port {entry}" for entry in rest]))
        manifest, unmapped = self.import_app(ports=["80:0"])
        self.assertEqual(("port" in manifest, unmapped), (False, ["web port 80:0"]))

    def test_an_image_that_is_no_text_is_refused_by_name(self):
        for image in ({"name": "acme/web:1"}, ["acme/web:1"], 5, True, 0, []):
            for name in ("web", "jobs"):
                services = {"web": {"image": "acme/web:1", "ports": ["80:80"]}, "jobs": {"image": "acme/jobs:1"}}
                services[name]["image"] = image
                with self.subTest(image=image, name=name), self.assertRaisesRegex(ValueError, f"^services: {name}: image is no text$"):
                    manifest_from_compose({"services": services})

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
                       "./html:/usr/share/nginx/html", "/var/run/dbus:/dbus", "/var/lib/docker/containers:/var/lib/docker/containers", "/var/log:/logs",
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

    def test_a_file_below_the_home_folder_is_named(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"HOME": home}):
            Path(home, "users").touch()
            Path(home, "files").mkdir()
            for source in ("~/users", "$HOME/users", "${HOME}/users", "${HOME:-/root}/users"):
                with self.subTest(source=source):
                    manifest, unmapped = self.import_app(volumes=[f"{source}:/users", f"{source[:-5]}files:/files"])
                    self.assertEqual((manifest["volumes"], unmapped), (["/files"], [f"web volume {source}:/users"]))

    def test_a_mount_nobody_can_look_at_is_named(self):
        asked = os.stat

        def refusing(path, *args, **more):
            if str(path).endswith("closed/users"):
                raise PermissionError(13, "Permission denied")
            return asked(path, *args, **more)

        with mock.patch.object(os, "stat", refusing):
            manifest, unmapped = self.import_app(volumes=["./closed/users:/users", "./later:/later"])
        self.assertEqual((manifest["volumes"], unmapped), (["/later"], ["web volume ./closed/users:/users"]))

    def test_a_mount_that_is_neither_file_nor_folder_is_named(self):
        with tempfile.TemporaryDirectory() as folder:
            os.mkfifo(Path(folder, "pipe"))
            Path(folder, "round").symlink_to("round")
            volumes = ["./pipe:/pipe", "./round:/round", "./a\0b:/zero"]
            service = {"ports": ["80:80"], "volumes": volumes}
            manifest, unmapped = importer.manifest_from_compose({"services": {"web": service}}, folder)
        self.assertEqual((manifest["volumes"], unmapped), ([], [f"web volume {volume}" for volume in volumes]))

    def test_a_path_with_a_template_is_named_and_not_taken_over(self):
        for target in ("/data/{{ x }}", "/data/{% x %}", "/data/{# x #}"):
            for volume in (f"data:{target}", {"type": "volume", "source": "data", "target": target}):
                with self.subTest(volume=volume):
                    manifest, unmapped = self.import_app(volumes=[volume])
                    self.assertEqual((manifest["volumes"], unmapped), ([], [f"web volume {volume}"]))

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
                manifest, unmapped = self.import_app(environment=["DISCOVERY=single-node", item, "MAIN=Host=db"])
                self.assertEqual(manifest["environment"], {"DISCOVERY": "single-node", "MAIN": "Host=db"})
                self.assertEqual(unmapped, ["web environment entry 2"])

    def test_a_variable_that_is_no_text_is_named_without_what_it_holds(self):
        for value in ({"token": "s3cret"}, ["s3cret"], {}, [], b"s3cret", {"s3cret"}, datetime.date(2026, 12, 31)):
            with self.subTest(value=value):
                manifest, unmapped = self.import_app(environment={"A": 1, "DEEP": value, "B": True, "C": 1.5})
                self.assertEqual(manifest["environment"], {"A": "1", "B": "true", "C": "1.5"})
                self.assertEqual(unmapped, ["web environment DEEP, is no text"])

    def test_a_name_the_core_refuses_is_named(self):
        manifest, unmapped = self.import_app(environment=["discovery.type=single-node", "Strings:Main=Host=db", "MODE=prod"])
        self.assertEqual(manifest["environment"], {"MODE": "prod"})
        reason = "is no name of upper-case letters, digits and underscores"
        self.assertEqual(unmapped, [f"web environment discovery.type, {reason}", f"web environment Strings:Main, {reason}"])

    def test_a_secret_is_left_out_under_every_name_and_in_every_form(self):
        for item in ("SECRET_KEY_BASE=0a1b2c", "WORDPRESS_AUTH_SALT=0a1b2c", "API_TOKENS=0a1b2c", "APP_SECRETS=0a1b2c", "ADMIN_PASSWORD_HASH=0a1b2c",
                     "ADMINPASS=0a1b2c", "SESSION_SECRET_1=0a1b2c", "API_KEYS=0a1b2c", "API_KEY_2=0a1b2c", "BASIC_AUTH=admin:0a1b2c",
                     "DSN=forum:0a1b2c@tcp(store:3306)/forum", "JDBC=jdbc:mysql://store/shop?user=shop&password=0a1b2c",
                     "JAVA_OPTS=-Xmx1g -Ddb.password=0a1b2c", 'SETTINGS={"password": "0a1b2c"}', "STORE=postgres://shop:0a/1b2c@store/shop",
                     "HOOK=https://example.org/?access_token=0a1b2c", "FILE_TOKEN_SECRET=0a1b2c", "MAX_FILE_ENCRYPTION_KEY=0a1b2c",
                     "CONFIG=rails['smtp_password'] = \"0a1b2c\"", "CONFIG=rails['smtp_password'] => '0a1b2c'", "STORE=Name=shop;AccountKey=0a1b2c",
                     'SETTINGS={"pass":"0a1b2c"}', "NOTIFY=discord://0a1b2c@channel", "CACHE=redis://0a1b2c@store/0", "TS_AUTHKEY=0a1b2c", "SMTP_PW=0a1b2c",
                     "HOOK=https://hooks.slack.com/services/T0/B0/0a1b2c", "HOOK=https://discord.com/api/webhooks/1/0a1b2c", "ACCESS_CODE=0a1b2c",
                     "HEADERS=Authorization=Basic 0a1b2c", "HEADERS=Authorization: Basic 0a1b2c", "HTTP_AUTHORIZATION=Basic 0a1b2c",
                     "USERS=admin:$$2a$$10$$0a1b2c", "ERLANG_COOKIE=0a1b2c", "BASICAUTH=0a1b2c", "CLAIM=claim-0a1b2c0a1b2c", "ADMIN_PASSWORD=12345678",
                     "EXTRA=define('DB_PASSWORD', '0a1b2c');", 'EXTRA=define( "AUTH_SALT", "0a1b2c" );', "SSHKEY=0a1b2c", "SESSIONKEY=0a1b2c",
                     "USERS=admin:0a1b2c", "PAY=sk_live_0a1b2c", "GIT=ghp_0a1b2c", "CLOUD=AKIA0A1B2C0A"):
            with self.subTest(item=item):
                manifest, unmapped = self.import_app(environment=[item])
                self.assertEqual((manifest["environment"], unmapped), ({}, [f"web environment {item.partition('=')[0]}, holds a secret"]))

    def test_a_secret_in_a_default_of_the_shell_is_left_out(self):
        for text in ("admin:${ADMIN_PASSWORD:-0a1b2c}", "${ADMIN_PASSWORD:-0a1b2c}", "${SMTP_PASSWORD-0a1b2c}", "${LOGIN:-${SMTP_PASSWORD:-0a1b2c}}", "$$${API_KEY:-0a1b2c}",
                     "${ADMIN_PASSWORD:-${X:-0a1b2c}}", "${ADMIN_PASSWORD:-${X:-${Y:-0a1b2c}}}"):
            for environment in ([f"USERS={text}"], {"USERS": text}):
                with self.subTest(environment=environment):
                    manifest, unmapped = self.import_app(environment=environment)
                    self.assertEqual((manifest["environment"], unmapped), ({}, ["web environment USERS, holds a secret"]))
        settings = {"LOGIN": "${SMTP_PASSWORD:-}", "SHORTEST": "${PASSWORD_MIN_LENGTH:-8}", "RAW": "$${SMTP_PASSWORD-x}"}
        manifest, unmapped = self.import_app(environment=settings)
        self.assertEqual((manifest["environment"], unmapped), ({"LOGIN": "", "SHORTEST": "8", "RAW": "${SMTP_PASSWORD-x}"}, []))

    def test_a_value_at_the_place_of_a_name_is_never_shown(self):
        for environment in (["API_KEY:0a1b2c=="], ["API_KEY:0a1b2c="], ["API_KEY 0a1b2c=="], ["API_KEY:0a1b2c=x"], ["DSN:shop:0a1b2c@store/shop?tls=1"],
                            ["LOGIN:0a1b2c"], ["LOGIN:0a1b2c="], ["LOGIN:0a1b2c=="], ["Smtp:Pw:0a1b2c=x"], ["Mail:Access_Code:0a1b2c=x"],
                            {"API_KEY=0a1b2c": None}, {"API_KEY:0a1b2c": None}, {"API_KEY 0a1b2c": "x"}, {"DSN=shop:0a1b2c@store": ["x"]}):
            with self.subTest(environment=environment):
                manifest, unmapped = self.import_app(environment=environment)
                self.assertEqual((manifest["environment"], unmapped), ({}, ["web environment entry 1"]))

    def test_a_login_in_a_mount_is_never_shown(self):
        for volume in ("//shop:0a1b2c@store/files:/etc/files", {"type": "cifs", "source": "//shop:0a1b2c@store/files", "target": "/files"},
                       {"type": "cifs", "source": "//store/files", "target": "/files", "o": "username=shop,password=0a1b2c"},
                       "//store/files:/files:ro,username=shop,password=0a1b2c", "API_KEY=0a1b2c", "files:/files:${ADMIN_PASSWORD:-0a1b/2c}",
                       "files:/files:0a1b/2c", "files:${ADMIN_PASSWORD:-0a1b2c}"):
            with self.subTest(volume=volume):
                manifest, unmapped = self.import_app(volumes=["data:/data", volume])
                self.assertEqual((manifest["volumes"], unmapped), (["/data"], ["web volume entry 2"]))

    def test_a_login_cut_at_the_wrong_colon_never_reaches_the_manifest(self):
        for volume in ("//shop:/0a1b2c@store/files:/files", "//shop:/0a1b2c@store/files", "//shop:/0a1b2c/@store/files", "//shop:/0a:1b2c@store",
                       "smb://shop:/0a1b2c@store/files:/files", "smb://0a1b2c@store/files", "shop:/0a1b2c@store/files",
                       "${SHARE:-//shop:/0a1b2c@store/files}:/files"):
            with self.subTest(volume=volume):
                manifest, unmapped = self.import_app(volumes=["data:/data", volume])
                self.assertEqual((manifest["volumes"], unmapped), (["/data"], ["web volume entry 2"]))

    def test_a_folder_with_an_at_sign_becomes_a_volume(self):
        volumes = ["./data/@scope:/srv/@scope", "./home:/srv/shop@home:rw,z", "/srv/web:/srv/web@1", "modules:/app/node_modules/@acme", "/srv/a@b"]
        manifest, unmapped = self.import_app(volumes=volumes)
        self.assertEqual((manifest["volumes"], unmapped), (["/srv/@scope", "/srv/shop@home", "/srv/web@1", "/app/node_modules/@acme", "/srv/a@b"], []))

    def test_a_setting_beside_a_secret_carries_over(self):
        settings = {"PASSWORD_RESET_ENABLED": "1", "DISABLE_PASSWORD_AUTH": "0", "SMTP_AUTH": "login", "LDAP_AUTH": "simple", "MAX_TOKENS": "4096",
                    "OIDC_TOKEN_ENDPOINT": "https://sso.example.org/token", "SSL_KEY": "/certs/key.pem", "DB_PASSWORD": "/run/secrets/db",
                    "CSRF_TOKEN_NAME": "csrf", "SOURCE": "ssh://git@example.org/shop.git",
                    "PASSWORD_MIN_LENGTH": "8", "TOKEN_TTL": "3600", "PASSWORD_LOGIN": "false", "AUTH_SERVER": "sso.example.org:8443",
                    "MAIL_TO": "mailto:shop@example.org", "PROFILE": "https://example.org/@shop", "KEYBOARD": "de", "EMPTY": '{"password": ""}',
                    "HOTKEY": "ctrl+k", "RUN_AS_USER": "1000:1000", "EXTRA": "define('WP_DEBUG', 'x');", "REGION": "asiapacific1"}
        manifest, unmapped = self.import_app(environment=settings)
        self.assertEqual((manifest["environment"], unmapped), (settings, []))

    def test_a_service_is_known_by_every_name_it_answers_to(self):
        stores = {"db": {"image": "mariadb:11", "networks": {"back": {"aliases": ["database"]}, "front": None}}, "relay": {"image": "acme/relay:1"}}
        web = {"image": "acme/web:1", "ports": ["80:80"], "links": ["relay:mailrelay", "db"], "environment": ["DB_HOST=database", "SMTP_HOST=mailrelay"]}
        manifest, unmapped = manifest_from_compose({"services": {"web": web, **stores}})
        self.assertEqual((manifest["environment"], unmapped[1:]), ({}, ["web environment DB_HOST, names the service db", "web environment SMTP_HOST, names the service relay"]))
        _, unmapped = self.import_app(environment=["OLLAMA_BASE_URL=http://host.docker.internal:11434"])
        self.assertEqual(unmapped, ["web environment OLLAMA_BASE_URL, names the local machine"])

    def test_an_address_in_brackets_names_its_service(self):
        manifest, unmapped = manifest_from_compose({"services": {
            "web": {"image": "acme/web:1", "ports": ["80:80"], "environment": ["DSN=tcp(db:3306)/shop"]}, "db": {"image": "mariadb:11"},
        }})
        self.assertEqual((manifest["environment"], unmapped), ({}, ["web environment DSN, names the service db"]))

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
