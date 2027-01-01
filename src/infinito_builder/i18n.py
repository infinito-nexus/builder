import json
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

import yaml

DOMAIN = "builder"
SOURCE = "en"
LOCALE = Path(__file__).resolve().parent / "locale"
FIELDS = ("msgctxt", "msgid", "msgstr")


class Language(NamedTuple):
    code: str
    direction: str
    text: Callable[[str], str]


def source(locale):
    """Return the source strings of the builder domain by key.

    Args:
        locale: the locale directory holding builder.yml and the catalogs.
    """
    return yaml.safe_load((locale / f"{DOMAIN}.yml").read_text(encoding="utf-8"))


def catalog(path):
    """Return the filled translations of one gettext catalog.

    Args:
        path: the .po file of one language.

    Returns:
        The msgstr of every entry under a builder msgctxt that is set and not
        fuzzy, by key.
    """
    prefix = f"{DOMAIN}:"
    found = {}
    for block in path.read_text(encoding="utf-8").split("\n\n"):
        lines = block.strip().splitlines()
        if any(line.startswith("#,") and "fuzzy" in line for line in lines):
            continue
        fields, field = {}, None
        for line in lines:
            if line.startswith('"') and field:
                fields[field] += json.loads(line)
                continue
            name, _, rest = line.partition(" ")
            if name in FIELDS:
                field = name
                fields[field] = json.loads(rest)
        context = fields.get("msgctxt", "")
        if context.startswith(prefix) and fields.get("msgstr"):
            found[context[len(prefix):]] = fields["msgstr"]
    return found


def _lookup(strings, path):
    filled = catalog(path) if path.is_file() else {}
    return lambda key: filled.get(key) or strings[key]


def load(locale, languages):
    """Return every served language by code, each with its string lookup.

    Args:
        locale: the locale directory holding builder.yml and the catalogs.
        languages: core meta/languages.yml, a mapping of code to name, native
            name and direction.
    """
    strings = source(locale)
    return {
        code: Language(code, meta["direction"], _lookup(strings, locale / code / "LC_MESSAGES" / f"{DOMAIN}.po"))
        for code, meta in languages.items()
    }
