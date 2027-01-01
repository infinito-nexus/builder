import contextlib
import logging
import os
import shutil
import signal
import subprocess
import tempfile
from pathlib import Path

import yaml

from . import core

LOG = logging.getLogger(__name__)
PASSED_ON = {"INFINITO_GHCR_MIRROR_REPOSITORY", "INFINITO_TEST_RUNNER", "INFINITO_WORKTREE_ROOTS"}
OF_ANOTHER_CHECKOUT = ("INFINITO_", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
                       "MAKEFLAGS", "MAKELEVEL", "MFLAGS", "PYTHON", "VIRTUAL_ENV", "VENV", "BASH_ENV", "ENV_SH")
ENDINGS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
SECONDS_TO_END = 10


def _environment(venv):
    """
    Args:
        venv: the folder of the Python environment the core fills.

    Returns:
        The environment of the caller without what a loaded core checkout, a
        git hook or an outer make has set in it.
    """
    kept = {name: text for name, text in os.environ.items() if name in PASSED_ON or not name.startswith(OF_ANOTHER_CHECKOUT)}
    return {**{name: text for name, text in kept.items() if name != "PIP"}, "VENV": str(venv)}


def _copy(source, folder, env):
    """
    Args:
        source: the core checkout, which is only read.
        folder: the folder that takes a copy of its last commit.
        env: the environment of git.
    """
    core.git("clone", "--quiet", "--shared", "--no-checkout", source, folder, env=env)
    core.git("checkout", "--quiet", "--detach", core.git("rev-parse", "HEAD", cwd=source, env=env), cwd=folder, env=env)


def _write_inventory(folder, names, target):
    """
    Args:
        folder: the folder that becomes the inventory.
        names: the names of the roles.
        target: the application repository root the roles live in.
    """
    hosts = {"all": {"children": {name: {"hosts": {"localhost": None}} for name in names}}}
    source = {name: {"custom": True, "source": {"url": str(target), "path": f"ansible/roles/{name}"}} for name in names}
    (folder / "group_vars").mkdir(parents=True)
    (folder / "hosts.yml").write_text(yaml.safe_dump(hosts), encoding="utf-8")
    (folder / "group_vars" / "all.yml").write_text(yaml.safe_dump({"applications": source}), encoding="utf-8")


def _break_off(number, _frame):
    for ending in ENDINGS:
        signal.signal(ending, signal.SIG_IGN)
    raise KeyboardInterrupt(number)


@contextlib.contextmanager
def _ended_by_signals():
    before = {ending: signal.signal(ending, _break_off) for ending in ENDINGS}
    try:
        yield
    finally:
        for ending, handler in before.items():
            signal.signal(ending, handler)


@contextlib.contextmanager
def _throwaway(place):
    """
    Args:
        place: the folder that takes a new folder.

    Returns:
        The new folder, deleted at the end; a warning names it when files of
        another owner, as a container writes them, keep it there.
    """
    folder = Path(tempfile.mkdtemp(prefix="infinito-builder-", dir=place))
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)
        if folder.exists():
            LOG.warning("%s holds files of another owner, delete it by hand", folder)


def _run(command, folder, env):
    """
    Args:
        command: the command and its arguments.
        folder: the folder it runs in.
        env: its environment.

    Returns:
        Its exit code; every process it has started ends with it.
    """
    child = subprocess.Popen(command, cwd=folder, env=env, start_new_session=True)
    try:
        return child.wait()
    finally:
        for number in (signal.SIGTERM, signal.SIGKILL):
            with contextlib.suppress(ProcessLookupError):
                os.killpg(child.pid, number)
            with contextlib.suppress(subprocess.TimeoutExpired):
                child.wait(SECONDS_TO_END)


def roles(target):
    """
    Args:
        target: the application repository root.

    Returns:
        The names of the roles below it.

    Raises:
        ValueError: it holds none.
    """
    folder = Path(target) / "ansible" / "roles"
    names = sorted(path.name for path in folder.glob("web-app-cst-*") if path.is_dir())
    if not names:
        raise ValueError(f"{folder}: holds no web-app-cst-<name>, render it with `new` first")
    return names


def uncommitted(core_path):
    """
    Args:
        core_path: a core checkout.

    Returns:
        Whether it holds changes that are not committed.
    """
    return bool(core.git("--no-optional-locks", "status", "--porcelain", cwd=core_path, env=_environment("")))


def _is_in_a_core(folder, core_path):
    return any(parent == core_path or (parent / core.SPARSE_FILE).is_file() for parent in (folder, *folder.parents))


def _place(core_path):
    """
    Args:
        core_path: a core checkout, which is only read.

    Returns:
        The first folder for worktrees that lies in no checkout of the core.

    Raises:
        ValueError: each of them does.
    """
    roots = os.environ.get("INFINITO_WORKTREE_ROOTS") or str(Path.home() / ".local/share/worktrees")
    outside = [root for root in map(Path, filter(None, roots.split(":"))) if not _is_in_a_core(root.resolve(), Path(core_path).resolve())]
    if not outside:
        raise ValueError(f"{roots}: lies in a core checkout, name a folder outside of it in INFINITO_WORKTREE_ROOTS")
    return outside[0]


def check(target, core_path):
    """
    Args:
        target: the application repository root, whose roles the core pulls.
        core_path: a core checkout, which is only read; a copy of its last
            commit lies in the folder its test container mounts and is
            deleted at the end, also when the run is broken off.

    Returns:
        The exit code of `make test`.
    """
    names, target, place = roles(target), Path(target).resolve(), _place(core_path)
    place.mkdir(parents=True, exist_ok=True)
    with _ended_by_signals(), _throwaway(place) as folder:
        copy, inventory, env = folder / "core", folder / "inventory", _environment(folder / "venv")
        _copy(core_path, copy, env)
        _write_inventory(inventory, names, target)
        return _run(["make", "test", f"inventory={inventory}"], copy, env)
