import re
from pathlib import Path, PurePosixPath

DATABASE_IMAGES = {"postgres": "postgres", "postgresql": "postgres", "mariadb": "mariadb", "mysql": "mariadb",
                   "mysql-server": "mariadb", "percona": "mariadb", "percona-server": "mariadb"}
FEATURE_IMAGES = {"redis": "redis", "valkey": "redis"}
WEB_STORES = {"clickhouse", "clickhouse-server", "couchdb", "elasticsearch", "influxdb", "meilisearch", "minio", "neo4j",
              "opensearch", "qdrant", "rabbitmq", "typesense"}
OTHER_STORES = {"cassandra", "cockroach", "dragonfly", "etcd", "keydb", "memcached", "mongo", "mongodb", "nats", "pgvector",
                "postgis", "redis-stack", "redis-stack-server", "timescaledb", "timescaledb-ha"}
PROXY_IMAGES = {"caddy", "envoy", "haproxy", "nginx", "nginx-proxy", "nginx-proxy-manager", "oauth2-proxy",
                "openresty", "swag", "traefik"}
REQUIRED = ("name", "description", "homepage", "license", "image", "port")
MAPPED_KEYS = {"environment", "image", "ports", "volumes"}
PLATFORM_KEYS = {"container_name", "depends_on", "healthcheck", "hostname", "init", "logging", "networks", "platform",
                 "profiles", "pull_policy", "restart", "stdin_open", "stop_grace_period", "tty"}
SYSTEM_PATHS = {"bin", "boot", "dev", "etc", "lib", "lib64", "proc", "run", "sbin", "sys", "usr"}
DEFAULTED = re.compile(r"(?<!\$)\$\{\w+:?-([^{}]*)\}")
VARIABLE = re.compile(r"(?:(?!: )[^={}])+=.*|[^\s:={}]+", re.DOTALL)
HOST_FOLDER = re.compile(r"\$(?:\{(?:PWD|HOME)(?::?[-?][^{}]*)?\}|(?:PWD|HOME)\b)")
UNRESOLVED = re.compile(r"\$\{[^{}]*\}")


class ManifestError(ValueError):
    pass


def _resolve(text):
    """
    Args:
        text: a compose value.

    Returns:
        The text with the default of each ${NAME:-default}, and a bare $ for
        each other ${...}, so that no colon of a variable is left to split at.
    """
    found = True
    while found:
        text, found = DEFAULTED.subn(lambda match: match[1], text)
    found = True
    while found:
        text, found = UNRESOLVED.subn("$", text)
    return text


def _image_base(image):
    return image.rsplit("/", 1)[-1].split(":", 1)[0].split("@", 1)[0]


def _port(entry):
    """
    Args:
        entry: one entry of ports, in the short or the long form.

    Returns:
        (port, over_tcp): the text of the container port, and whether it
        speaks TCP, as an entry without a protocol does.
    """
    if isinstance(entry, dict):
        port, protocol = _resolve(str(entry.get("target", ""))), _resolve(str(entry.get("protocol") or ""))
    else:
        port, _, protocol = _resolve(str(entry)).partition("/")
    return port.rsplit(":", 1)[-1], not protocol or protocol.lower() == "tcp"


def _container_port(entry):
    port, over_tcp = _port(entry)
    return int(port) if over_tcp and re.fullmatch("[0-9]{1,5}", port) else None


def _publishes(service):
    return any(_port(entry)[1] for entry in service["ports"])


def _listed_environment(items):
    """
    Args:
        items: the entries of the list form.

    Returns:
        The text of each variable, None for one that comes from the shell,
        and None under "entry <place>" for an entry of another form.
    """
    named = [item if isinstance(item, str) and VARIABLE.fullmatch(item) else f"entry {place}"
             for place, item in enumerate(items, 1)]
    return {key: text if sign else None for key, sign, text in (item.partition("=") for item in named)}


def _environment(env):
    """
    Args:
        env: the environment of a service, as a mapping or a list.

    Returns:
        The text of each variable, None for one that comes from the shell.
    """
    if not isinstance(env, dict):
        return _listed_environment(env)
    texts = {str(key): str(value).lower() if isinstance(value, bool) else str(value) for key, value in env.items()}
    return {**texts, **{str(key): None for key, value in env.items() if value is None}}


def _value(text):
    if text is None:
        return None
    parts = [_resolve(part) for part in text.split("$$")]
    return None if any("$" in part for part in parts) else "$".join(parts)


def _mount(entry):
    """
    Args:
        entry: one entry of volumes, in the short or the long form.

    Returns:
        (source, target, read_only, kind): the paths as resolved text, and the
        type of the long form, None in the short form.
    """
    if isinstance(entry, dict):
        source, target = (_resolve(HOST_FOLDER.sub(".", str(entry.get(key) or ""))) for key in ("source", "target"))
        return source, target, bool(entry.get("read_only")), entry.get("type")
    parts = _resolve(HOST_FOLDER.sub(".", str(entry))).split(":")
    source, target = parts[:2] if len(parts) > 1 else ("", parts[0])
    return source, target, "ro" in ",".join(parts[2:]).split(","), None


def _is_system(path):
    return path.parts[1:3] == ("var", "run") or not SYSTEM_PATHS.isdisjoint(path.parts[1:2])


def _is_written(path):
    return path.name == "data" or path.parts[1:3] == ("usr", "src") and len(path.parts) > 4


def _from_host(source, target, read_only, folder):
    """
    Args:
        source: the resolved source of a bind mount.
        target: the path in the container.
        read_only: whether the container may not write there.
        folder: the folder of the compose file.

    Returns:
        Whether the mount brings a file or a system folder of the host, which
        an empty volume would hide.
    """
    path, inside = PurePosixPath(source), PurePosixPath(target)
    system = path.is_absolute() and _is_system(path) or _is_system(inside) and not _is_written(inside)
    unnamed = not path.name or path.name.startswith((".", "~"))
    return read_only or system or unnamed or bool(path.suffix or inside.suffix) or Path(folder, source).is_file()


def _volume(entry, folder):
    source, target, read_only, kind = _mount(entry)
    if kind not in (None, "bind", "volume") or not target.startswith("/") or "$" in target:
        return None
    bind = kind == "bind" or "/" in source or source.startswith((".", "~", "$"))
    return None if bind and _from_host(source, target, read_only, folder) else target


def missing(manifest):
    """Return the required fields of a container manifest that are not filled.

    Args:
        manifest: the builder manifest as a dict.
    """
    return [field for field in REQUIRED if not manifest.get(field)]


def mapping(value, where):
    """
    Args:
        value: a parsed YAML value.
        where: the file or the key it comes from.

    Returns:
        The value, an empty dict for none.

    Raises:
        ManifestError: the value is something else.
    """
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ManifestError(f"{where}: is not a mapping")
    return value


def _service(body, name):
    """
    Args:
        body: the parsed body of a service, or None.
        name: its name.

    Returns:
        The body with a list for ports and volumes, and a list or a mapping
        for environment.

    Raises:
        ManifestError: one of them is something else.
    """
    service = {"ports": None, "volumes": None, "environment": None, **mapping(body, f"services: {name}")}
    lists = {key: service[key] or [] for key in ("ports", "volumes", "environment")}
    for key, value in lists.items():
        if not isinstance(value, (list, dict) if key == "environment" else list):
            raise ManifestError(f"services: {name}: {key} is not a list")
    return {**service, **lists}


def _services(compose):
    return {name: _service(body, name) for name, body in mapping(compose.get("services"), "services").items()}


def _stores(bases):
    """
    Args:
        bases: the image name of each service beside the application.

    Returns:
        (fields, unmapped): the database and the features, and the services
        that are neither.
    """
    fields, unmapped = {"database": "none", "login": "none", "features": []}, []
    for name, base in bases.items():
        if base in DATABASE_IMAGES and fields["database"] == "none":
            fields["database"] = DATABASE_IMAGES[base]
        elif base in FEATURE_IMAGES and FEATURE_IMAGES[base] not in fields["features"]:
            fields["features"].append(FEATURE_IMAGES[base])
        else:
            unmapped.append(name)
    return fields, unmapped


def _image_part(service):
    image = _resolve(str(service.get("image") or ""))
    if "$" in image:
        return {}, [f"image {service['image']}"]
    return {"image": image} if image else {}, []


def _port_part(service):
    ports = [(entry, _container_port(entry)) for entry in service["ports"]]
    readable = [port for _, port in ports if port is not None]
    if not readable:
        return {}, [f"port {entry}" for entry, _ in ports]
    chosen = min(readable, key=lambda port: (port == 22, port == 443))
    return {"port": chosen}, [f"port {entry}" for entry, port in ports if port != chosen]


def _environment_part(service):
    values = {key: _value(text) for key, text in _environment(service["environment"]).items()}
    taken = {key: text for key, text in values.items() if text is not None}
    return {"environment": taken}, [f"environment {key}" for key in values if key not in taken]


def _volume_part(service, folder):
    volumes = [(entry, _volume(entry, folder)) for entry in service["volumes"]]
    taken = [path for _, path in volumes if path is not None]
    return {"volumes": taken}, [f"volume {entry}" for entry, path in volumes if path is None]


def _application(service, folder):
    """
    Args:
        service: the body of the application service.
        folder: the folder of the compose file.

    Returns:
        (fields, unmapped): the manifest fields it fills, and what of it maps
        onto nothing.
    """
    fields, unmapped = {}, []
    for filled, rest in (_image_part(service), _port_part(service), _volume_part(service, folder), _environment_part(service)):
        fields.update(filled)
        unmapped += rest
    known = MAPPED_KEYS | PLATFORM_KEYS
    filled = [str(key) for key, value in service.items() if value is not None and value is not False and value not in ([], {})]
    return fields, unmapped + [key for key in filled if key not in known]


def manifest_from_compose(compose, folder):
    """Map a parsed compose file onto a builder manifest.

    Args:
        compose: the compose file as parsed by yaml.safe_load.
        folder: the folder it lies in, where a relative mount starts.

    Returns:
        (manifest, unmapped): the manifest dict and what maps onto nothing: the
        names of the services in compose order, "include" when the file
        includes others, then "<app> image|port|volume
        <value>", "<app> environment <NAME>" for each value of the application
        that cannot be taken over, and "<app> <key>" for each other key it
        holds, except PLATFORM_KEYS.

    Raises:
        ManifestError: the services do not have the form of a compose file.
    """
    services = _services(compose)
    images = {name: _resolve(str(service.get("image") or "")) for name, service in services.items()}
    bases = {name: _image_base(image) for name, image in images.items()}
    stores = {*DATABASE_IMAGES, *FEATURE_IMAGES, *WEB_STORES, *OTHER_STORES}
    proxies = [name for name in services if bases[name] in PROXY_IMAGES]
    others = [name for name in services if bases[name] not in stores | PROXY_IMAGES]
    last = [name for name in services if bases[name] in WEB_STORES]
    app = next((name for name in others + proxies + last if _publishes(services[name])), None)
    manifest, unmapped = _stores({name: base for name, base in bases.items() if name != app})
    unmapped += ["include"] if compose.get("include") else []
    if app is None:
        return manifest, unmapped
    fields, rest = _application(services[app], folder)
    return {**manifest, "name": app, **fields}, unmapped + [f"{app} {entry}" for entry in rest]
