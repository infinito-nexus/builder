import re
from itertools import pairwise

from .secret import holds_secret

DEFAULTED = re.compile(r"(?<!\$)\$\{(\w+):?-([^{}]*)\}")
UNRESOLVED = re.compile(r"\$\{[^{}]*\}")
SHAPE = re.compile(r"[\w.-]+(?::[\w.-]+)*")
HOST_KEY = re.compile(r"(?:HOST|HOSTS|HOSTNAME|SERVER|SERVERS|ADDR|ADDRESS|URL|URI|ENDPOINT|NODES|BROKER|BROKERS)$")
NAME = re.compile("[A-Z_][A-Z0-9_]*")
PLAIN = (str, int, float)
SHARED_KEY = re.compile("(?:USER|USERNAME|NAME|DBNAME|DATABASE|DB|PORT)$")
LOCAL = re.compile(r"(?:^|//|@)(?:localhost|127\.0\.0\.1|\[::1\]|(?:host|gateway)\.docker\.internal)(?:[:/]|$)")


def resolve(text):
    """
    Args:
        text: a compose value.

    Returns:
        The text with the default of each ${NAME:-default}, and a bare $ for
        each other ${...}, so that no colon of a variable is left to split at.
    """
    for pattern, put in ((DEFAULTED, lambda match: match[2]), (UNRESOLVED, "$")):
        found = True
        while found:
            text, found = pattern.subn(put, text)
    return text


def _defaults(text):
    """
    Args:
        text: a compose value.

    Returns:
        The name and the default of each ${NAME:-default}, from the inside
        out.
    """
    found = []
    while pairs := DEFAULTED.findall(text):
        found += pairs
        text = DEFAULTED.sub(lambda match: match[2], text)
    return found


def _is_name(key, value):
    """
    Args:
        key: what stands at the place of a name.
        value: its value, None when there is none.

    Returns:
        Whether it is a name, and no value that slipped there: the sign in
        KEY:c2VjcmV0= belongs to the value.
    """
    parts = key.split(":")
    slipped = parts[1:] and (value in (None, "", "=") or any(holds_secret(*pair) for pair in pairwise(parts)))
    return bool(SHAPE.fullmatch(key)) and not slipped


def _split(item):
    key, sign, text = item.partition("=") if isinstance(item, str) else ("", "", "")
    return key, text if sign else None


def _pairs(env):
    """
    Args:
        env: the environment of a service, as a mapping or a list.

    Returns:
        The value of each variable, None for one that comes from the shell,
        and None under "entry <place>" for an entry of another form.
    """
    items = [(str(key), value) for key, value in env.items()] if isinstance(env, dict) else map(_split, env)
    return dict((key, value) if _is_name(key, value) else (f"entry {place}", None) for place, (key, value) in enumerate(items, 1))


def _text(value):
    """
    Args:
        value: the value of a variable.

    Returns:
        Its text, None when there is none or it is a list, a mapping or
        another value that is no text.
    """
    if isinstance(value, bool):
        return str(value).lower()
    return str(value) if isinstance(value, PLAIN) else None


def _strange(key, value):
    return None if value is None or isinstance(value, PLAIN) else f"{key}, is no text"


def has_secret_default(text):
    """
    Args:
        text: a compose value.

    Returns:
        Whether the default of a ${NAME:-default} is a secret by the name it
        stands under.
    """
    return any(holds_secret(*pair) for part in text.split("$$") for pair in _defaults(part))


def _hidden(key, text):
    """
    Args:
        key: the name of the variable.
        text: its text before a default of the shell takes its place.

    Returns:
        The line that names the variable as left out when such a default is
        a secret, else None.
    """
    return f"{key}, holds a secret" if has_secret_default(text) else None


def _value(text):
    if text is None:
        return None
    parts = [resolve(part) for part in text.split("$$")]
    return None if any("$" in part for part in parts) else "$".join(parts)


def _service_in(key, text, hosts):
    """
    Args:
        key: the name of the variable.
        text: its resolved text.
        hosts: the names the other services answer to, each with its service.

    Returns:
        The service whose address the text holds, None when it holds none.
    """
    listed = re.split(r"[,\s]+", text) if HOST_KEY.search(key.upper()) else []
    for host, service in hosts.items():
        name = re.escape(host)
        address = rf"(?:^|//|[@,(\s]){name}:\d|(?://|@){name}(?:[:/?,]|$)|(?:^|[;\s])(?:host|server)={name}(?:[;,:\s]|$)"
        if host in listed or re.search(address, text, re.IGNORECASE):
            return service
    return None


def _groups(named):
    """
    Args:
        named: the variables that hold an address of a service, each with it.

    Returns:
        The start that the variables about one service share, BLOG_DB_ for
        BLOG_DB_HOST, each with the service.
    """
    starts = {HOST_KEY.sub("", key.upper()): service for key, service in named.items() if HOST_KEY.search(key.upper())}
    return {start: service for start, service in starts.items() if start}


def _group_of(name, groups):
    return next((start for start in groups if name.startswith(start) and SHARED_KEY.fullmatch(name.removeprefix(start))), None)


def _reason(key, text, named, groups):
    """
    Args:
        key: the name of the variable.
        text: its resolved text, None when it comes from the shell.
        named: the variables that hold an address of a service, each with it.
        groups: the start of the variables about one service, each with it.

    Returns:
        The line that names the variable as left out, None for one that holds.
    """
    start = _group_of(key.upper(), groups)
    reasons = (
        (text is None, ""),
        (key in named, f", names the service {named.get(key)}"),
        (holds_secret(key, text or ""), ", holds a secret"),
        (start, f", belongs to the service {groups.get(start)}"),
        (LOCAL.search(text or ""), ", names the local machine"),
        (not NAME.fullmatch(key), ", is no name of upper-case letters, digits and underscores"),
    )
    return next((key + reason for holds, reason in reasons if holds), None)


def _named(values, hosts):
    """
    Args:
        values: the text of each variable, None when it comes from the shell.
        hosts: the names the other services answer to, each with its service.

    Returns:
        The variables that hold an address of a service, each with it.
    """
    found = {key: _service_in(key, text, hosts) for key, text in values.items() if text is not None}
    return {key: service for key, service in found.items() if service}


def taken_over(env, hosts):
    """
    Args:
        env: the environment of the application, as a mapping or a list.
        hosts: the names the other services answer to, each with its service.

    Returns:
        (values, left_out): the text of each variable that holds in the role
        too, and one line for each other one: its name alone when its text
        comes from the shell, else its name and the reason, without its text.
    """
    pairs = _pairs(env)
    texts = {key: _text(value) for key, value in pairs.items()}
    values = {key: _value(text) for key, text in texts.items()}
    named = _named(values, hosts)
    reasons = {
        key: _strange(key, pairs[key]) or _reason(key, text, named, _groups(named)) or _hidden(key, texts[key])
        for key, text in values.items()
    }
    return {key: text for key, text in values.items() if not reasons[key]}, [line for line in reasons.values() if line]
