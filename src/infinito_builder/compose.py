import re

DATABASE_IMAGES = {"postgres": "postgres", "postgresql": "postgres", "mariadb": "mariadb", "mysql": "mariadb",
                   "mysql-server": "mariadb"}
FEATURE_IMAGES = {"redis": "redis", "valkey": "redis"}
OTHER_STORES = {"memcached", "mongo", "mongodb", "pgvector", "postgis", "redis-stack", "redis-stack-server",
                "timescaledb"}
PROXY_IMAGES = {"caddy", "envoy", "haproxy", "nginx", "nginx-proxy", "openresty", "traefik"}
REQUIRED = ("name", "description", "homepage", "license", "image", "port")
DEFAULTED = re.compile(r"(?<!\$)\$\{\w+:?-([^{}]*)\}")
UNRESOLVED = re.compile(r"\$\{[^{}]*\}")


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


def _container_port(entry):
    target = entry.get("target", "") if isinstance(entry, dict) else entry
    port = _resolve(str(target)).split("/", 1)[0].rsplit(":", 1)[-1]
    return int(port) if re.fullmatch("[0-9]{1,5}", port) else None


def _environment(env):
    if isinstance(env, dict):
        return {str(k): "" if v is None else str(v).lower() if isinstance(v, bool) else str(v) for k, v in env.items()}
    return dict(item.split("=", 1) if "=" in item else (item, "") for item in env or [])


def _value(text):
    parts = [_resolve(part) for part in text.split("$$")]
    return None if any("$" in part for part in parts) else "$".join(parts)


def _volume(entry):
    if isinstance(entry, dict):
        path = _resolve(str(entry.get("target", "")))
    else:
        parts = _resolve(str(entry)).split(":")
        path = parts[1] if len(parts) > 1 else parts[0]
    return path if path.startswith("/") and "$" not in path else None


def missing(manifest):
    """Return the required fields of a container manifest that are not filled.

    Args:
        manifest: the builder manifest as a dict.
    """
    return [field for field in REQUIRED if not manifest.get(field)]


def manifest_from_compose(compose):
    """Map a parsed compose file onto a builder manifest.

    Args:
        compose: the compose file as parsed by yaml.safe_load.

    Returns:
        (manifest, unmapped): the manifest dict and what maps onto nothing: the
        names of the services in compose order, then "<app> image|port|volume
        <value>" and "<app> environment <NAME>" for each value of the
        application that cannot be read.
    """
    services = compose.get("services") or {}
    images = {name: _resolve(service.get("image") or "") for name, service in services.items()}
    bases = {name: _image_base(image) for name, image in images.items()}
    stores = {*DATABASE_IMAGES, *FEATURE_IMAGES, *OTHER_STORES}
    proxies = [name for name in services if bases[name] in PROXY_IMAGES]
    others = [name for name in services if bases[name] not in stores | PROXY_IMAGES]
    app = next((name for name in others + proxies if services[name].get("ports")), None)
    manifest = {"database": "none", "login": "none", "features": []}
    unmapped = []
    for name, base in bases.items():
        if name == app:
            continue
        if base in DATABASE_IMAGES and manifest["database"] == "none":
            manifest["database"] = DATABASE_IMAGES[base]
        elif base in FEATURE_IMAGES and FEATURE_IMAGES[base] not in manifest["features"]:
            manifest["features"].append(FEATURE_IMAGES[base])
        else:
            unmapped.append(name)
    if app is None:
        return manifest, unmapped
    service = services[app]
    manifest["name"] = app
    if "$" in images[app]:
        unmapped.append(f"{app} image {service['image']}")
    elif images[app]:
        manifest["image"] = images[app]
    ports = [(entry, _container_port(entry)) for entry in service["ports"]]
    volumes = [(entry, _volume(entry)) for entry in service.get("volumes") or []]
    unmapped += [f"{app} port {entry}" for entry, port in ports if port is None]
    unmapped += [f"{app} volume {entry}" for entry, path in volumes if path is None]
    environment = {key: _value(text) for key, text in _environment(service.get("environment")).items()}
    unmapped += [f"{app} environment {key}" for key, text in environment.items() if text is None]
    if readable := [port for _, port in ports if port is not None]:
        manifest["port"] = readable[0]
    manifest["environment"] = {key: text for key, text in environment.items() if text is not None}
    manifest["volumes"] = [path for _, path in volumes if path is not None]
    return manifest, unmapped
