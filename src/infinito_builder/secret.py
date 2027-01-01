import re

SECRET_NAME = re.compile(
    r"PASSWORD|PASSWD|PASSPHRASE|SECRET|CREDENTIALS?|(?:TOKENS?|SALT|PWD|(?<!BY)(?<!COM)PASS)(?![A-Z])"
    r"|(?<!HOT)(?<!MON)(?<!TUR)KEYS?(?![A-Z])"
    r"|(?:ACCESS|PASS)_?CODE|(?<![A-Z])PW(?![A-Z])|(?:(?<![A-Z])(?:BASIC)?AUTH|(?<![A-Z])JWT|COOKIE|AUTHORIZATION)$"
)
SETTING_NAME = re.compile(
    r"(?<![A-Z])(?:MIN|MAX|LENGTH|SIZE|TTL|LIFETIME|EXPIRY|EXPIRES|EXPIRATION|TIMEOUT|DAYS|HOURS|MINUTES|SECONDS|ROUNDS|ITERATIONS"
    r"|ALGORITHM|POLICY|PREFIX|HEADER|FILE|URL|ENDPOINT|NAME|PATH|DIR|TYPE|FIELD|ENABLED)(?![A-Z])"
)
PUBLIC_NAME = re.compile(r"PUBLIC_?KEY$")
SWITCHES = {"", "0", "1", "true", "false", "yes", "no", "on", "off", "none", "enabled", "disabled"}
KINDS_OF_LOGIN = {"plain", "login", "simple", "basic", "cram-md5", "xoauth2"}
PATH_OF_FILE = re.compile(r"(?:/[\w.-]+)+\.(?:pem|key|crt|cert|json|txt)|/run/secrets/[\w.-]+")
SECRET_TEXT = re.compile(
    r"://[^/@\s]*:[^@\s]+@|(?<!ssh)://[^/@\s]+@|(?:^|[\s\"'=,;])(?!(?:mailto|sips?|acct|xmpp):)[^\s/:@\"']+:(?!//)[^\s@]+@"
    r"|(?:password|passwd|pwd|passphrase|secret|token|(?<![a-z])pass|(?:api|access|account|private)[_-]?key)[\"'\]]*\s*(?:=>|[=:])\s*[\"']?[^\s\"';&,}]"
    r"|(?:^|\s)--?[\w.-]*(?:password|token|secret)\s+\S|\bbearer\s+\S|authorization[\"']?\s*[=:]\s*[\"']?[^\s\"']|-----BEGIN [A-Z ]*PRIVATE KEY"
    r"|hooks\.slack\.com/services/|/api/webhooks/|\$(?:2[abxy]|apr1|argon2\w*|[156])\$|\bclaim-[\w-]{10}"
    r"|define\(\s*[\"'][^\"']*(?:pass|secret|token|key|salt)[^\"']*[\"']\s*,\s*[\"'][^\"']"
    r"|\b(?:[sr]k_(?:live|test)_|gh[oprsu]_|github_pat_|glpat-|xox[abprs]-)\w|(?-i:\b(?:AKIA|ASIA)[0-9A-Z]{8})",
    re.IGNORECASE,
)
LOGIN_NAME = re.compile(r"(?<![A-Z])(?:USER|LOGIN|ACCOUNT|ADMIN)S?$")
LOGIN_TEXT = re.compile(r"(?!\d+:\d+$)[^\s:/]+:[^\s:/]")


def _is_setting(name, text):
    """
    Args:
        name: the name of a variable in capital letters.
        text: its text.

    Returns:
        Whether the name speaks of a secret without the text being one: a
        switch, a number of tokens, the path of a file, or a property such as
        the length that the end of the name tells.
    """
    last = list(SECRET_NAME.finditer(name))[-1]
    kind = last[0].endswith("AUTH") and text.lower() in KINDS_OF_LOGIN
    counted = last[0] == "TOKENS" and text.isdigit()
    known = PUBLIC_NAME.search(name) or SETTING_NAME.search(name, last.end())
    return bool(kind or counted or known or text.lower() in SWITCHES or PATH_OF_FILE.fullmatch(text))


def holds_secret(key, text):
    """
    Args:
        key: the name of a variable.
        text: its text.

    Returns:
        Whether its name or the form of its text tells of a secret.
    """
    name = key.upper()
    named = SECRET_NAME.search(name) and not _is_setting(name, text)
    login = LOGIN_NAME.search(name) and LOGIN_TEXT.match(text)
    return bool(named or login or SECRET_TEXT.search(text))
