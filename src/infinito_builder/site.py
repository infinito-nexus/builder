import json
import re
from collections.abc import Sequence
from typing import NamedTuple

VARIABLE = "INFINITO_BUILDER_SITE"
ADDRESS = re.compile(r"https?://[^\s]+")
PATH = re.compile(r"/[^/\s][^\s]*")
COSMOS = {"module", "cookie_domain"}


class Site(NamedTuple):
    """
    Args:
        nav: the entries of the header, each with name and url.
        cosmos: module, cookie_domain and, when one is set, hotkey of the
            cosmos role; none while its service flag is off.
    """

    nav: Sequence = ()
    cosmos: dict | None = None


NOTHING = Site()


def _entry(entry):
    return isinstance(entry, dict) and entry.keys() == {"name", "url"} and bool(entry["name"]) and bool(ADDRESS.fullmatch(entry["url"]))


def _sky(cosmos):
    if not cosmos:
        return True
    return COSMOS <= cosmos.keys() <= COSMOS | {"hotkey"} and bool(PATH.fullmatch(cosmos["module"]))


def from_environment(environ):
    """
    Args:
        environ: the environment; INFINITO_BUILDER_SITE holds the settings as
            JSON, without it the page has neither nav nor sky.

    Raises:
        ValueError: the settings are not of the form above.
    """
    if VARIABLE not in environ:
        return Site()
    try:
        site = Site(**json.loads(environ[VARIABLE]))
        sound = all(map(_entry, site.nav)) and _sky(site.cosmos)
    except (AttributeError, TypeError, ValueError):
        sound = False
    if not sound:
        raise ValueError(f"{VARIABLE}: is no JSON object of nav, a list of name and url, and cosmos, with module and cookie_domain")
    return site
