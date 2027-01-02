import argparse
import re
import subprocess
import sys
from pathlib import Path

import yaml

from . import core, load_compose, load_manifest, manifest_from_compose, render
from .check import check, roles, uncommitted
from .compose import missing
from .fields import applies, coerce, refused
from .server import serve
from .snippet import inventory_snippet

MANIFEST = "infinito-builder.yml"
SAME_REFUSALS = 3
BROKEN_OFF = 130
QUOTED = re.compile(r"(['\"]).*\1", re.DOTALL)


def _ask(field):
    choices = field.get("choices")
    hint = f" [{'/'.join(choices)}]" if choices else ""
    default = field.get("default")
    shown = ",".join(default) if isinstance(default, list) else default
    listed = field.get("multiple") and not choices
    if listed:
        hint = " [one per line, an empty line ends the list]"
    elif field.get("multiple"):
        hint += " [separated by commas]"
    prompt = f"{field['help']}{hint}{f' ({shown})' if shown not in (None, '') else ''}: "
    while True:
        try:
            value = coerce(field, _lines(prompt) if listed else input(prompt))
            _check(field, value)
            return value
        except ValueError as exc:
            print(f"{field['name']}: {exc}", file=sys.stderr)


def _lines(prompt):
    lines = [input(prompt)]
    while lines[-1].strip():
        lines.append(input("> "))
    return lines


def _check(field, value):
    if value is None and "default" not in field:
        raise ValueError("required")
    choices = field.get("choices")
    unknown = [v for v in (value if isinstance(value, list) else [value]) if choices and v not in choices]
    if unknown:
        raise ValueError(f"{', '.join(map(str, unknown))} is not one of {', '.join(choices)}")


def _free(path, force):
    if (path.exists() or path.is_symlink()) and not force:
        raise FileExistsError(f"{path} exists; pass --force to replace it")


def _answers(schema):
    manifest = {}
    for field in schema:
        if applies(field, manifest.get("kind")):
            manifest[field["name"]] = _ask(field)
    return manifest


def _wizard(core_path, target, force):
    _free(target / MANIFEST, force)
    target.mkdir(parents=True, exist_ok=True)
    schema = core.schema(core_path)
    manifest = _answers(schema)
    told, times = None, 0
    while True:
        (target / MANIFEST).write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")
        try:
            return render(manifest, core_path, target, force)
        except core.CoreError as exc:
            again = [f for f in refused(schema, str(exc)) if f["name"] in manifest]
            times = times + 1 if str(exc) == told else 1
            told = str(exc)
            if not again or times == SAME_REFUSALS:
                print(f"correct the answers in {target / MANIFEST} and pass it with --manifest", file=sys.stderr)
                raise
            print(told, file=sys.stderr)
        for field in again:
            manifest[field["name"]] = _ask(field)


def cmd_new(args):
    core_path = core.resolve(args.core)
    target = Path(args.target)
    if args.manifest:
        role = render(load_manifest(args.manifest), core_path, target, args.force)
    else:
        role = _wizard(core_path, target, args.force)
    print(f"rendered {role}")
    print("inventory snippet (core requirement 046):")
    print(inventory_snippet(role, target))


def _escaped(text):
    return "".join(sign if sign.isprintable() else sign.encode("unicode_escape").decode("ascii") for sign in str(text))


def cmd_import(args):
    _free(Path(args.output), args.force)
    manifest, unmapped = manifest_from_compose(load_compose(args.compose), Path(args.compose).parent)
    Path(args.output).write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")
    print(f"wrote {args.output}")
    if "name" not in manifest:
        print("no application service publishes a port", file=sys.stderr)
    for entry in unmapped:
        print(f"unmapped: {_escaped(entry)}", file=sys.stderr)
    if absent := missing(manifest):
        print(f"still required, add to {args.output} before `new`: {', '.join(absent)}", file=sys.stderr)


def cmd_check(args):
    names = roles(args.target)
    core_path = core.resolve(args.core, core.fetch_whole)
    if uncommitted(core_path):
        print(f"{core_path}: what is not committed there takes no part in the check", file=sys.stderr)
    print(f"checking {', '.join(names)} in a copy of {core_path}", flush=True)
    try:
        return check(args.target, core_path)
    except KeyboardInterrupt:
        print("broken off, the core checkout is as it was", file=sys.stderr)
        return BROKEN_OFF


def cmd_serve(args):
    serve(core.resolve(args.core), args.host, args.port)


def _told(exc):
    """
    Args:
        exc: the error that ends the command.

    Returns:
        Its text; of a YAML error the place and the kind, without what
        stands there, which can be a secret.
    """
    if not isinstance(exc, yaml.MarkedYAMLError):
        return exc
    mark = exc.problem_mark
    kind = f"{exc.problem} ({exc.context})" if exc.context else exc.problem
    return f"{mark.name}, line {mark.line + 1}: {QUOTED.sub('…', kind)}"


def main(argv=None):
    parser = argparse.ArgumentParser(prog="infinito-builder")
    sub = parser.add_subparsers(dest="command", required=True)
    new = sub.add_parser("new", help="render a web-app-cst role from a manifest or the wizard")
    new.add_argument("--manifest", help=f"manifest file; without it the wizard asks and writes {MANIFEST}")
    new.add_argument("--core", help="local core checkout or vX.Y.Z tag (default: latest tag)")
    new.add_argument("--target", default=".", help="application repository root")
    new.add_argument("--force", action="store_true", help=f"replace an existing role directory and {MANIFEST}")
    new.set_defaults(func=cmd_new)
    imp = sub.add_parser("import", help="write a manifest from a compose file")
    imp.add_argument("compose", help="compose file")
    imp.add_argument("--output", default=MANIFEST, help="manifest file to write")
    imp.add_argument("--force", action="store_true", help="replace an existing manifest file")
    imp.set_defaults(func=cmd_import)
    chk = sub.add_parser("check", help="run the tests of the core on the rendered roles, in a copy of the core")
    chk.add_argument("--core", help="local core checkout or vX.Y.Z tag (default: latest tag)")
    chk.add_argument("--target", default=".", help="application repository root")
    chk.set_defaults(func=cmd_check)
    srv = sub.add_parser("serve", help="serve the builder web form locally")
    srv.add_argument("--core", help="local core checkout or vX.Y.Z tag (default: latest tag)")
    srv.add_argument("--host", default="127.0.0.1", help="address to listen on")
    srv.add_argument("--port", type=int, default=8000, help="port to listen on")
    srv.set_defaults(func=cmd_serve)
    args = parser.parse_args(argv)
    try:
        return args.func(args) or 0
    except (core.CoreError, subprocess.CalledProcessError, OSError, ValueError, yaml.YAMLError) as exc:
        print(*map(_escaped, str(_told(exc)).split("\n")), sep="\n", file=sys.stderr)
        return 2
    except RecursionError:
        print("the file is nested too deeply, flatten it", file=sys.stderr)
        return 2
    except EOFError:
        print("the input ended before the last question", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
