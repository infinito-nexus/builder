import re

DATABASES = {"postgres": "postgres", "postgresql": "postgres", "pgvector": "postgres", "postgis": "postgres",
             "timescaledb": "postgres", "timescaledb-ha": "postgres", "mariadb": "mariadb", "mysql": "mariadb",
             "mysql-server": "mariadb", "percona": "mariadb", "percona-server": "mariadb"}
FEATURES = {"redis": "redis", "valkey": "redis", "maildev": "email", "mailhog": "email", "mailpit": "email",
            "mailcatcher": "email", "postfix": "email", "smtp": "email"}
EXTENSION = re.compile("vector|postgis|timescale|citus")
WEB_STORES = {"clickhouse", "clickhouse-server", "couchdb", "elasticsearch", "influxdb", "meilisearch", "minio", "neo4j",
              "opensearch", "qdrant", "rabbitmq", "rustfs", "typesense"}
OTHER_STORES = {"cassandra", "cockroach", "dragonfly", "etcd", "keydb", "memcached", "mongo", "mongodb", "nats",
                "redis-stack", "redis-stack-server"}
PROXIES = {"caddy", "envoy", "haproxy", "nginx", "nginx-proxy", "nginx-proxy-manager", "oauth2-proxy", "openresty",
           "swag", "traefik"}
TOOLS = {"adminer", "cloudbeaver", "mongo-express", "pgadmin4", "phpmyadmin", "redis-commander", "redisinsight"}
RANKS = ((PROXIES, 1), (TOOLS | WEB_STORES, 2), ({*DATABASES, *FEATURES} | OTHER_STORES, None))
GENERIC_NAMES = {"", "app", "application", "backend", "core", "frontend", "library", "main", "server", "service",
                 "webapp", "webserver", "www"}
TAG = re.compile("[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")


def base(image):
    """
    Args:
        image: a resolved image reference.

    Returns:
        Its last part without a tag and a digest.
    """
    return image.rsplit("/", 1)[-1].split(":", 1)[0].split("@", 1)[0]


def rank(image):
    """
    Args:
        image: a resolved image reference.

    Returns:
        How late its service is taken for the application, 0 first; None for
        an image that is never one.
    """
    return next((place for names, place in RANKS if base(image) in names), 0)


def has_extension(image):
    """
    Args:
        image: a resolved image reference.

    Returns:
        Whether it is a database image that brings an extension.
    """
    return base(image) in DATABASES and bool(EXTENSION.search(image))


def _owner(image):
    parts = image.split("/")[:-1]
    return parts[-1] if parts and not re.search("[.:]|^localhost$", parts[-1]) else ""


def role_name(service, project, image):
    """
    Args:
        service: the name of the application service.
        project: the name of the compose project, or None.
        image: the resolved image of the service.

    Returns:
        The first of these names that says which software it is, written as a
        role name: the service, the project, the image, its owner; the one of
        the service when none does.
    """
    project = "" if project is None or "$" in str(project) else str(project)
    names = [re.sub("[^a-z0-9]+", "-", name.lower()).strip("-") for name in (service, project, base(image), _owner(image))]
    unclear = (GENERIC_NAMES | {"web"}, GENERIC_NAMES, GENERIC_NAMES | PROXIES, GENERIC_NAMES)
    return next((name for name, generic in zip(names, unclear, strict=True) if name not in generic), names[0])


def pinned(image):
    """
    Args:
        image: a resolved image reference.

    Returns:
        (image, left_out): the reference with its tag alone, None when it has
        no tag, and the part that a role cannot hold, None when there is none.
    """
    tagged, _, digest = image.partition("@")
    if not TAG.fullmatch(tagged.rsplit("/", 1)[-1].partition(":")[2]):
        return None, image or None
    return tagged, digest or None
