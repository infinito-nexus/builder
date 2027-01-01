import re
import subprocess
from pathlib import Path

import yaml


def _git(target, *args):
    """
    Args:
        target: the folder git runs in.
        args: the command and its arguments.

    Returns:
        What it prints, None when it fails or there is no git.
    """
    try:
        proc = subprocess.run(["git", *args], cwd=target, capture_output=True, text=True, check=False)
    except FileNotFoundError:
        return None
    return proc.stdout.strip() if proc.returncode == 0 else None


def _short_form(url):
    login, at, _ = url.partition("@")
    return "" if at and re.search("[:/?#]", login) else url


def _long_form(scheme, rest):
    host, slash, path = rest.partition("/")
    login, at, place = host.rpartition("@")
    if re.search("[?#]", login) or not at and "@" in path:
        return ""
    user = login.partition(":")[0] + at if "ssh" in scheme.lower() else ""
    return f"{scheme}://{user}{place}{slash}{path}"


def _without_login(url):
    """
    Args:
        url: the address of a git remote.

    Returns:
        The address without a password, a query and a fragment, with the user
        only where ssh needs one, and "" when a login cannot be told from the
        rest.
    """
    scheme, sign, rest = url.partition("://")
    address = _long_form(scheme, rest) if sign else _short_form(url)
    return re.split("[?#]", address)[0]


def _is_as_committed(target, rel):
    """
    Args:
        target: the application repository root.
        rel: the path of the role below it.

    Returns:
        Whether git knows the role, sees no change in it and looks at every
        file of it.
    """
    changed = _git(target, "status", "--porcelain", "--ignored", "--untracked-files=all", "--", rel)
    known = _git(target, "ls-files", "-v", "--", rel)
    return changed == "" and bool(known) and all(line.startswith("H ") for line in known.splitlines())


def _version(target, rel):
    """
    Args:
        target: the application repository root.
        rel: the path of the role below it.

    Returns:
        The tag of the current commit when it holds the role as it lies there,
        else None.
    """
    return _git(target, "describe", "--tags", "--exact-match") if _is_as_committed(target, rel) else None


def inventory_snippet(role, target):
    """Return the 046 inventory snippet that declares a rendered role.

    Args:
        role: the rendered role directory.
        target: the application repository root the role lives in.
    """
    rel = Path(role).resolve().relative_to(Path(target).resolve()).as_posix()
    url = _without_login(_git(target, "config", "--get", "remote.origin.url") or "")
    source = {
        "url": url or "<git url of this repository>",
        "version": _version(target, rel) or "<tag or full commit sha>",
        "path": f"{_git(target, 'rev-parse', '--show-prefix') or ''}{rel}",
    }
    return yaml.safe_dump(
        {"applications": {Path(role).name: {"custom": True, "source": source}}}, sort_keys=False
    )
