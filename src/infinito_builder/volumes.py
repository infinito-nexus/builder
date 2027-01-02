import os
import re
import stat
from pathlib import PurePosixPath

from .environment import resolve

TEMPLATE = re.compile(r"\{[{%#]")
SYSTEM_PATHS = {"bin", "boot", "dev", "etc", "lib", "lib64", "proc", "run", "sbin", "sys", "usr"}
SYSTEM_FOLDERS = (("var", "log"), ("var", "spool"), ("var", "lib", "docker"))
HOST_FOLDERS = ((".", re.compile(r"\$(?:\{PWD(?::?[-?][^{}]*)?\}|PWD\b)")), ("~", re.compile(r"\$(?:\{HOME(?::?[-?][^{}]*)?\}|HOME\b)")))


def _path(text):
    for folder, variable in HOST_FOLDERS:
        text = variable.sub(folder, text)
    return resolve(text)


def _short(entry):
    """
    Args:
        entry: one entry of volumes in the short form.

    Returns:
        (source, target, options): its parts as resolved text, the source
        None when a path stands alone.
    """
    source, *rest = _path(str(entry)).split(":")
    return (source, rest[0], ",".join(rest[1:])) if rest else (None, source, "")


def can_hold_login(entry):
    """
    Args:
        entry: one entry of volumes in the short form.

    Returns:
        Whether its colons can be those of an address with a login, such as
        //user:/password@host/files:/files.
    """
    source, target, options = _short(entry)
    if re.search("[/@]", options):
        return True
    if target.startswith("//") or source is not None and source.startswith("//"):
        return "@" in target
    return source is not None and not source.startswith((".", "~", "/")) and bool(re.search("[^/]@", target))


def _mount(entry):
    """
    Args:
        entry: one entry of volumes, in the short or the long form.

    Returns:
        (source, target, read_only, kind): the paths as resolved text, the
        target empty when the entry can hold a login, and the type of the long
        form, None in the short form.
    """
    if isinstance(entry, dict):
        source, target = (_path(str(entry.get(key) or "")) for key in ("source", "target"))
        return source, target, bool(entry.get("read_only")), entry.get("type")
    source, target, options = _short(entry)
    return source or "", "" if can_hold_login(entry) else target, "ro" in options.split(","), None


def _is_system(path):
    return path.parts[1:3] == ("var", "run") or not SYSTEM_PATHS.isdisjoint(path.parts[1:2])


def _is_of_host(path):
    known = _is_system(path) or any(path.parts[1:len(folder) + 1] == folder for folder in SYSTEM_FOLDERS)
    return path.is_absolute() and known


def _is_written(path):
    return path.name == "data" or path.parts[1:3] == ("usr", "src") and len(path.parts) > 4


def _is_no_folder(folder, source):
    """
    Args:
        folder: the folder of the compose file.
        source: the resolved source of a bind mount.

    Returns:
        Whether something else than a folder lies there, or nobody can tell.
    """
    try:
        found = os.stat(os.path.join(folder, os.path.expanduser(source)))
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return True
    return not stat.S_ISDIR(found.st_mode)


def _from_host(source, target, read_only):
    """
    Args:
        source: the resolved source of a bind mount.
        target: the path in the container.
        read_only: whether the container may not write there.

    Returns:
        Whether the mount brings a file or a system folder of the host, which
        an empty volume would hide.
    """
    path, inside = PurePosixPath(source), PurePosixPath(target)
    system = _is_of_host(path) or _is_system(inside) and not _is_written(inside)
    unnamed = not path.name or path.name.startswith((".", "~"))
    return read_only or system or unnamed or bool(path.suffix or inside.suffix)


def kept_path(entry, folder):
    """
    Args:
        entry: one entry of volumes, in the short or the long form.
        folder: the folder of the compose file.

    Returns:
        The container path the role keeps in a volume, None when the entry
        brings something of the host or cannot be read.
    """
    source, target, read_only, kind = _mount(entry)
    if kind not in (None, "bind", "volume") or not target.startswith("/") or "$" in target or TEMPLATE.search(target):
        return None
    bind = kind == "bind" or "/" in source or source.startswith((".", "~", "$"))
    return None if bind and (_is_no_folder(folder, source) or _from_host(source, target, read_only)) else target
