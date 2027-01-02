import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

from .volumes import TEMPLATE

CORE_URL = "https://github.com/infinito-nexus/core"
SPARSE_FILE = "cli/contributing/role/skeleton/sparse.txt"
MODULE = "cli.contributing.role.skeleton"
LANGUAGES_FILE = "meta/languages.yml"
TAG = re.compile(r"v([0-9]+)\.([0-9]+)\.([0-9]+)")
SECONDS_TO_RENDER = 60


class CoreError(RuntimeError):
    pass


class TooSlow(CoreError):
    pass


def git(*args, cwd=None, env=None):
    """
    Args:
        args: the arguments of git.
        cwd: the folder it runs in.
        env: its environment.

    Returns:
        Its output.

    Raises:
        CoreError: git ended with an error, whose text it carries.
    """
    proc = subprocess.run(["git", *map(str, args)], cwd=cwd, env=env, capture_output=True, text=True, check=False)
    if proc.returncode:
        raise CoreError(proc.stderr.strip())
    return proc.stdout.strip()


def cache_dir():
    base = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(base) / "infinito-builder"


def latest_tag():
    listed = git("ls-remote", "--tags", "--refs", CORE_URL)
    tags = [line.rsplit("/", 1)[-1] for line in listed.splitlines()]
    versions = [(tuple(map(int, m.groups())), t) for t in tags if (m := TAG.fullmatch(t))]
    if not versions:
        raise CoreError(f"no vX.Y.Z tag found at {CORE_URL}")
    return max(versions)[1]


def _clone(tag, folder, *options):
    git("clone", "--quiet", "--branch", tag, *options, CORE_URL, folder)


def _patterns(tag, folder):
    """
    Args:
        tag: the release that lies in the folder.
        folder: its checkout.

    Returns:
        The patterns of the files that render a role.

    Raises:
        CoreError: the release is older than the role skeleton.
    """
    sparse_file = folder / SPARSE_FILE
    if not sparse_file.is_file():
        raise CoreError(f"core {tag} has no role skeleton; pass --core with a newer tag or a checkout")
    return sparse_file.read_text(encoding="utf-8").split()


def _clone_skeleton(tag, folder):
    _clone(tag, folder, "--depth", "1", "--filter=blob:none", "--sparse")
    git("sparse-checkout", "set", "--no-cone", f"/{SPARSE_FILE}", cwd=folder)
    git("sparse-checkout", "set", "--no-cone", *_patterns(tag, folder), cwd=folder)


def _clone_whole(tag, folder):
    _clone(tag, folder)
    _patterns(tag, folder)


def _cached(target, clone):
    """
    Args:
        target: the folder of a release below the cache; its name is the tag.
        clone: a function that fetches a tag into a folder.

    Returns:
        The folder, fetched when it is not there yet.
    """
    if target.is_dir():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f"{target.name}.", dir=target.parent))
    try:
        clone(target.name, staging)
        try:
            staging.rename(target)
        except OSError:
            if not target.is_dir():
                raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return target


def fetch(tag):
    return _cached(cache_dir() / "core" / tag, _clone_skeleton)


def fetch_whole(tag):
    return _cached(cache_dir() / "checkout" / tag, _clone_whole)


def resolve(core=None, bring=None):
    """Return a core directory that holds the skeleton renderer.

    Args:
        core: the text of a vX.Y.Z tag, which goes before a folder of that
            name, a local core checkout, as a Path always the folder, or None
            for the latest tag.
        bring: the function that fetches a tag, None for the renderer alone.
    """
    bring = bring or fetch
    if core is None:
        return bring(latest_tag())
    if isinstance(core, str) and TAG.fullmatch(core):
        return bring(core)
    if core and Path(core).is_dir():
        return Path(core).resolve()
    raise CoreError(f"--core {core}: is neither a folder nor a vX.Y.Z tag")


def _run(core_path, *args, stdin=None):
    command = [sys.executable, "-m", MODULE, *args]
    try:
        proc = subprocess.run(command, cwd=core_path, input=stdin, capture_output=True, text=True, check=False, timeout=SECONDS_TO_RENDER)
    except subprocess.TimeoutExpired:
        raise TooSlow(f"{MODULE} did not end within {SECONDS_TO_RENDER} seconds") from None
    if proc.returncode:
        raise CoreError(proc.stderr.strip() or f"{MODULE} exited {proc.returncode}")
    return proc.stdout


def schema(core_path):
    return json.loads(_run(core_path, "schema"))


def languages(core_path):
    return yaml.safe_load((Path(core_path) / LANGUAGES_FILE).read_text(encoding="utf-8"))


def render(manifest, core_path, roles_dir, force=False):
    """
    Args:
        manifest: the builder manifest as a dict.
        core_path: the core checkout whose skeleton renders the role.
        roles_dir: the folder the role goes into.
        force: replace an existing role directory.

    Returns:
        The path of the rendered role directory.

    Raises:
        CoreError: a volume holds the start of a template, or the core
            refuses the manifest.
    """
    if TEMPLATE.search(str(manifest.get("volumes"))):
        raise CoreError("volumes: a path holds {{, {% or {#")
    args = ["render", "--target", str(Path(roles_dir).absolute())] + (["--force"] if force else [])
    return Path(_run(core_path, *args, stdin=json.dumps(manifest, default=str)).strip())
