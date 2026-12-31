import subprocess
from pathlib import Path

import yaml


def _git(target, *args):
    try:
        proc = subprocess.run(["git", *args], cwd=target, capture_output=True, text=True, check=False)
    except FileNotFoundError:
        return ""
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _without_login(url):
    """
    Args:
        url: the address of a git remote.

    Returns:
        The address without a password and a query, with the user only where
        ssh needs one, and "" when a query and a login cannot be told apart.
    """
    scheme, sign, rest = url.partition("://")
    if not sign:
        return url
    host, slash, path = rest.partition("/")
    login, at, place = host.rpartition("@")
    if "?" in login:
        return ""
    user = login.partition(":")[0] + at if "ssh" in scheme.lower() else ""
    return f"{scheme}://{user}{place}{slash}{path}".partition("?")[0]


def _version(target, rel):
    """
    Args:
        target: the application repository root.
        rel: the path of the role below it.

    Returns:
        The tag of the current commit when it holds the role as it lies there,
        else "".
    """
    changed = _git(target, "status", "--porcelain", "--ignored", "--untracked-files=all", "--", rel)
    if changed or not _git(target, "ls-tree", "HEAD", "--", rel):
        return ""
    return _git(target, "describe", "--tags", "--exact-match")


def inventory_snippet(role, target):
    """Return the 046 inventory snippet that declares a rendered role.

    Args:
        role: the rendered role directory.
        target: the application repository root the role lives in.
    """
    rel = Path(role).resolve().relative_to(Path(target).resolve()).as_posix()
    url = _without_login(_git(target, "config", "--get", "remote.origin.url"))
    source = {
        "url": url or "<git url of this repository>",
        "version": _version(target, rel) or "<tag or full commit sha>",
        "path": rel,
    }
    return yaml.safe_dump(
        {"applications": {Path(role).name: {"custom": True, "source": source}}}, sort_keys=False
    )
