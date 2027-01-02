import math
import re
from collections import Counter
from io import StringIO
from pathlib import Path

import yaml

LARGEST = 10_000_000
RETYPED = {f"tag:yaml.org,2002:{kind}" for kind in ("bool", "int", "float", "timestamp")}
MERGE = "tag:yaml.org,2002:merge"
PLAIN_KEY = re.compile("[A-Za-z0-9_.-]+")


class ManifestError(ValueError):
    pass


class ComposeLoader(yaml.SafeLoader):
    """
    Args:
        yaml_implicit_resolvers: without a number, a date, on and off, which
            stay the text that stands there.

    Raises:
        ComposerError: a key stands twice.
    """

    def compose_mapping_node(self, anchor):
        node = super().compose_mapping_node(anchor)
        keys = [key for key, _ in node.value if isinstance(key, yaml.ScalarNode) and key.tag != MERGE]
        names = Counter(key.value for key in keys)
        for key in keys:
            if names[key.value] > 1:
                shown = key.value if PLAIN_KEY.fullmatch(key.value) else "a key"
                raise yaml.composer.ComposerError(None, None, f"{shown} stands twice", key.start_mark)
        return node


ComposeLoader.yaml_implicit_resolvers = {
    first: [(tag, pattern) for tag, pattern in resolvers if tag not in RETYPED]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
ComposeLoader.add_implicit_resolver("tag:yaml.org,2002:bool", re.compile("true|True|TRUE|false|False|FALSE"), list("tTfF"))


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


def escaped(text):
    return "".join(sign if sign.isprintable() else sign.encode("unicode_escape").decode("ascii") for sign in str(text))


def _written_out(node, known):
    """
    Args:
        node: a composed YAML node.
        known: the results so far by the id of their node, filled here.

    Returns:
        How many characters and nodes it holds once every alias is written
        out, a number with the square of its length, which reading it
        costs, endless above LARGEST and for a node that holds itself.
    """
    if id(node) not in known:
        known[id(node)] = math.inf
        if isinstance(node, yaml.ScalarNode):
            size = len(node.value)
        elif isinstance(node, yaml.MappingNode):
            size = sum([_written_out(part, known) for pair in node.value for part in pair])
        else:
            size = sum([_written_out(part, known) for part in node.value])
        known[id(node)] = math.inf if size > LARGEST else size ** (2 if node.tag in RETYPED else 1) + 1
    return known[id(node)]


def _load(path, loader):
    try:
        stream = StringIO(Path(path).read_bytes().decode("utf-8"), newline=None)
    except UnicodeDecodeError as exc:
        raise ManifestError(f"{path}: {exc}") from None
    stream.name = path
    reader = loader(stream)
    try:
        node = reader.get_single_node()
        if node and _written_out(node, {}) > LARGEST:
            raise yaml.composer.ComposerError(None, None, "holds too much to read, use fewer aliases and shorter values", node.start_mark)
        value = reader.construct_document(node) if node else None
    except (ValueError, LookupError, AttributeError):
        raise ManifestError(f"{path}: holds a value that cannot be read") from None
    return mapping(value, path)


def load_manifest(path):
    """
    Args:
        path: a YAML file that holds a mapping.

    Raises:
        ManifestError: the file holds something else, or a value that does
            not fit its tag.
    """
    return _load(path, yaml.SafeLoader)


def load_compose(path):
    """
    Args:
        path: a compose file.

    Raises:
        ManifestError: the file holds no mapping, or a value that does not
            fit its tag.
    """
    return _load(path, ComposeLoader)
