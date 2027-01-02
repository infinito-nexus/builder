import re

from . import images
from .environment import has_secret_default, resolve, taken_over
from .loading import ManifestError, escaped, mapping
from .secret import holds_secret
from .volumes import can_hold_login, kept_path

REQUIRED = ("name", "description", "homepage", "license", "image", "port")
MAPPED_KEYS = {"environment", "image", "ports", "volumes"}
PLATFORM_KEYS = {"container_name", "depends_on", "healthcheck", "hostname", "init", "links", "logging", "networks",
                 "platform", "profiles", "pull_policy", "restart", "stdin_open", "stop_grace_period", "tty"}
TLS_PORTS = {443, 8443, 9443}
PORTS = range(1, 65536)
OTHER_PROTOCOLS = {21, 22, 23, 25, 53, 110, 111, 139, 143, 389, 445, 465, 514, 587, 636, 853, 993, 995, 1433, 1521, 1883,
                   3306, 3389, 5432, 5672, 6379, 8883, 11211, 27017}


def _port(entry):
    """
    Args:
        entry: one entry of ports, in the short or the long form.

    Returns:
        (port, over_tcp): the text of the container port, and whether it
        speaks TCP, as an entry without a protocol does.
    """
    if isinstance(entry, dict):
        port, protocol = resolve(str(entry.get("target", ""))), resolve(str(entry.get("protocol") or ""))
    else:
        port, _, protocol = resolve(str(entry)).partition("/")
    return port.rsplit(":", 1)[-1], not protocol or protocol.lower() == "tcp"


def _container_port(entry):
    port, over_tcp = _port(entry)
    known = over_tcp and re.fullmatch("[0-9]{1,5}", port) and int(port) in PORTS
    return int(port) if known else None


def _publishes(service):
    return any(_port(entry)[1] and _container_port(entry) not in OTHER_PROTOCOLS for entry in service["ports"])


def missing(manifest):
    """Return the required fields of a container manifest that are not filled.

    Args:
        manifest: the builder manifest as a dict.
    """
    return [field for field in REQUIRED if not manifest.get(field)]


def _service(body, name):
    """
    Args:
        body: the parsed body of a service, or None.
        name: its name.

    Returns:
        The body with a list for ports and volumes, and a list or a mapping
        for environment.

    Raises:
        ManifestError: one of them is something else, or the image is no
            text.
    """
    where = f"services: {escaped(name)}"
    service = {"ports": None, "volumes": None, "environment": None, "image": None, **mapping(body, where)}
    if not isinstance(service["image"], (str, type(None))):
        raise ManifestError(f"{where}: image is no text")
    lists = {key: service[key] or [] for key in ("ports", "volumes", "environment")}
    for key, value in lists.items():
        if not isinstance(value, (list, dict) if key == "environment" else list):
            raise ManifestError(f"{where}: {key} is not a list")
    return {**service, **lists}


def _image(service):
    return resolve(service["image"] or "")


def _stores(services):
    """
    Args:
        services: the services beside the application.

    Returns:
        (fields, unmapped): the database and the features, the services that
        are neither, and the image of a database that brings an extension.
    """
    fields, unmapped = {"database": "none", "login": "none", "features": []}, []
    for name, service in services.items():
        image = _image(service)
        base = images.base(image)
        if base in images.DATABASES and fields["database"] == "none":
            fields["database"] = images.DATABASES[base]
            unmapped += [f"{name} image {image}"] if images.has_extension(image) else []
        elif base in images.FEATURES and images.FEATURES[base] not in fields["features"]:
            fields["features"].append(images.FEATURES[base])
        else:
            unmapped.append(name)
    return fields, unmapped


def _image_part(service):
    resolved = _image(service)
    image, left_out = images.pinned(resolved)
    shown = service["image"] if left_out == resolved else left_out
    return {"image": image} if image else {}, [f"image {shown}"] if left_out else []


def _port_part(service):
    ports = [(entry, _container_port(entry)) for entry in service["ports"]]
    readable = [port for _, port in ports if port is not None]
    if not readable:
        return {}, [f"port {entry}" for entry, _ in ports]
    chosen = min(readable, key=lambda port: (port in OTHER_PROTOCOLS, port in TLS_PORTS))
    return {"port": chosen}, [f"port {entry}" for entry, port in ports if port != chosen]


def _shown(entry, place):
    text, in_long_form = str(entry), isinstance(entry, dict)
    known = holds_secret("", text if in_long_form else text.replace(":", " ")) or has_secret_default(text)
    return f"entry {place}" if known or "@" in text or not in_long_form and can_hold_login(entry) else entry


def _volume_part(service, folder):
    volumes = [(entry, kept_path(entry, folder)) for entry in service["volumes"]]
    taken = [path for _, path in volumes if path is not None]
    return {"volumes": taken}, [f"volume {_shown(entry, place)}" for place, (entry, path) in enumerate(volumes, 1) if path is None]


def _aliases(service):
    networks = service.get("networks")
    bodies = networks.values() if isinstance(networks, dict) else ()
    return [alias for body in bodies if isinstance(body, dict) for alias in body.get("aliases") or []]


def _hosts(services, app):
    """
    Args:
        services: every service of the file.
        app: the name of the application service.

    Returns:
        The names the other services answer to, each with its service.
    """
    links = [str(link).partition(":") for link in services[app].get("links") or []]
    hosts = {alias: name for name, _, alias in links if alias and name in services}
    for name, service in services.items():
        if name != app:
            names = (name, service.get("container_name"), service.get("hostname"), *_aliases(service))
            hosts.update({str(host): name for host in names if host})
    return hosts


def _application(service, hosts, folder):
    """
    Args:
        service: the body of the application service.
        hosts: the names the other services answer to, each with its service.
        folder: the folder of the compose file.

    Returns:
        (fields, unmapped): the manifest fields it fills, and what of it maps
        onto nothing.
    """
    fields, unmapped = {}, []
    for filled, rest in (_image_part(service), _port_part(service), _volume_part(service, folder)):
        fields.update(filled)
        unmapped += rest
    fields["environment"], left_out = taken_over(service["environment"], hosts)
    unmapped += [f"environment {line}" for line in left_out]
    known = MAPPED_KEYS | PLATFORM_KEYS
    filled = [str(key) for key, value in service.items() if value is not None and value is not False and value not in ([], {})]
    return fields, unmapped + [key for key in filled if key not in known]


def _chosen(services):
    """
    Args:
        services: every service of the file.

    Returns:
        The name of the application service, None when no service that can be
        one publishes a port a browser can open.
    """
    ranks = {name: images.rank(_image(service)) for name, service in services.items() if _publishes(service)}
    return min((name for name, rank in ranks.items() if rank is not None), key=ranks.get, default=None)


def manifest_from_compose(compose, folder):
    """Map a parsed compose file onto a builder manifest.

    Args:
        compose: the compose file as parsed by load_compose.
        folder: the folder it lies in, where a relative mount starts.

    Returns:
        (manifest, unmapped): the manifest dict and what maps onto nothing: the
        names of the services in compose order, "<service> image <image>" for a
        database that brings an extension, "include" when the file includes
        others, then "<app> image|port|volume <value>", "<app> environment
        <NAME>" for each variable that is not taken over, with the reason
        unless its value comes from the shell, and "<app> <key>" for each other
        key it holds, except PLATFORM_KEYS. "entry <place>" stands for a
        variable or a volume whose text could show a secret.

    Raises:
        ManifestError: the services do not have the form of a compose file.
    """
    services = {name: _service(body, name) for name, body in mapping(compose.get("services"), "services").items()}
    app = _chosen(services)
    manifest, unmapped = _stores({name: service for name, service in services.items() if name != app})
    unmapped += ["include"] if compose.get("include") else []
    if app is None:
        return manifest, unmapped
    fields, rest = _application(services[app], _hosts(services, app), folder)
    name = images.role_name(str(app), compose.get("name"), _image(services[app]))
    return {**manifest, "name": name, **fields}, unmapped + [f"{app} {entry}" for entry in rest]
