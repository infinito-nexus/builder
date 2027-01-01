import html
import io
import logging
import re
import sys
import tempfile
import zipfile
from typing import NamedTuple
from urllib.parse import parse_qs

import yaml

from . import core, i18n, render
from .fields import applies, coerce, refused
from .place import place
from .site import NOTHING, Site
from .snippet import inventory_snippet
from .turns import Busy, Turns

LOG = logging.getLogger(__name__)
BRAND = "/_infinito/cdn/roles/web-app-cst-brand/latest/v1/"
MAX_BODY = 64 * 1024
WAITING = 4
ENTRIES = 200
LONGEST = 4096
AGAIN = ("Retry-After", "60")
SKY = """html[data-cosmos-mode="full"] body { background: transparent; color: var(--cosmos-text); }
html[data-cosmos-legible="top"] main { background: var(--design-surface-1); color: var(--design-text); }
"""
LENGTH = re.compile(rf"[0-9]{{1,{sys.int_info.str_digits_check_threshold}}}")
FORM_TYPE = "application/x-www-form-urlencoded"


class Frame(NamedTuple):
    schema: list
    codes: list
    site: Site = NOTHING


def _sent(field, form):
    """
    Args:
        field: the schema entry of the field.
        form: the parsed form, as parse_qs returns it.

    Returns:
        What the visitor sent for the field, a list when it takes several.

    Raises:
        ValueError: the field holds more than ENTRIES entries, or one of more
            than LONGEST characters.
    """
    values = form.get(field["name"], [])
    if not field.get("multiple"):
        return values[0] if values else ""
    if not field.get("choices"):
        values = [line for value in values for line in value.splitlines() if line.strip()]
    if len(values) > ENTRIES or any(len(value) > LONGEST for value in values):
        raise ValueError(f"more than {ENTRIES} entries, or one of more than {LONGEST} characters")
    return values


def manifest_from_form(schema, form):
    """Build a manifest from a submitted form.

    Args:
        schema: the core skeleton schema.
        form: the parsed form, as parse_qs returns it.

    Raises:
        ValueError: a field holds what it cannot take, too many entries or
            one that is too long.
    """
    manifest = {}
    for field in schema:
        if not applies(field, manifest.get("kind")):
            continue
        try:
            value = coerce(field, _sent(field, form))
        except ValueError as exc:
            raise ValueError(f"{field['name']}: {exc}") from None
        if value is not None:
            manifest[field["name"]] = value
    return manifest


def _control(field, value):
    name = html.escape(field["name"])
    kinds = _kinds(field)
    choices = field.get("choices")
    if choices and field.get("multiple"):
        boxes = "".join(
            f'<label><input type="checkbox" name="{name}" value="{html.escape(c)}"'
            f'{" checked" if c in (value or []) else ""}> {html.escape(c)}</label> '
            for c in choices
        )
        return f"<fieldset{kinds}><legend>{html.escape(field['help'])}</legend>{boxes}</fieldset>"
    label = f'<p{kinds}><label for="{name}">{html.escape(field["help"])}</label><br>'
    if choices:
        options = "" if field.get("default") else '<option value=""></option>'
        options += "".join(
            f'<option value="{html.escape(c)}"{" selected" if c == value else ""}>{html.escape(c)}</option>'
            for c in choices
        )
        return f'{label}<select id="{name}" name="{name}">{options}</select></p>'
    if field.get("multiple"):
        text = "\n".join(value or [])
        return f'{label}<textarea id="{name}" name="{name}" rows="3">{html.escape(text)}</textarea></p>'
    kind = "number" if field.get("type") == "integer" else "text"
    shown = "" if value is None else html.escape(str(value))
    return f'{label}<input id="{name}" type="{kind}" name="{name}" value="{shown}"></p>'


def _kinds(field):
    kinds = field.get("kinds")
    return f' data-kinds="{html.escape(" ".join(kinds))}"' if kinds else ""


def _alternates(codes):
    links = [f'<link rel="alternate" hreflang="{html.escape(c)}" href="/{html.escape(c)}/">' for c in codes]
    return "\n".join([*links, '<link rel="alternate" hreflang="x-default" href="/">'])


def _nav(site):
    if not site.nav:
        return ""
    entries = "".join(f'<li><a href="{html.escape(entry["url"])}">{html.escape(entry["name"])}</a></li>' for entry in site.nav)
    return f'<nav class="brand-nav" aria-label="Infinito.Nexus"><ul>{entries}</ul></nav>\n'


def _sky(site):
    """
    Args:
        site: what the deployment around the page decides.

    Returns:
        (module, element) of the sky, both empty without cosmos.
    """
    if not site.cosmos:
        return "", ""
    names = (("cookie-domain", "cookie_domain"), ("hotkey", "hotkey"))
    told = "".join(f' {name}="{html.escape(site.cosmos[key])}"' for name, key in names if site.cosmos.get(key))
    return f'<script type="module" src="{html.escape(site.cosmos["module"])}"></script>\n', f"<cosmos-sky{told}></cosmos-sky>\n"


def page(frame, language, values=None, errors=()):
    """Render the builder page: the form, and the errors of a failed render.

    Args:
        frame: the schema, the languages and the settings of the site.
        language: the i18n.Language the page is rendered in.
        values: the values to prefill, by field name; defaults otherwise.
        errors: the error lines to show above the form.
    """
    schema, codes, site = frame
    text = language.text
    name = html.escape(text("site.name"))
    code = html.escape(language.code)
    heading = html.escape(text("page.heading"))
    intro = html.escape(text("page.intro")).replace("{role}", "<code>web-app-cst</code>")
    submit = html.escape(text("form.submit"))
    values = values or {}
    controls = "".join(_control(f, values.get(f["name"], f.get("default"))) for f in schema)
    kinds = next((f.get("choices", []) for f in schema if f["name"] == "kind"), [])
    hide = "".join(
        f'form:has(#kind option[value="{html.escape(k)}"]:checked) '
        f'[data-kinds]:not([data-kinds~="{html.escape(k)}"]) {{ display: none; }}\n'
        for k in kinds
    )
    problems = "".join(f"<li>{html.escape(e)}</li>" for e in errors)
    alert = f'<ul role="alert">{problems}</ul>' if problems else ""
    module, element = _sky(site)
    return f"""<!DOCTYPE html>
<html lang="{code}" dir="{html.escape(language.direction)}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{name}</title>
{_alternates(codes)}
<link rel="stylesheet" href="{BRAND}tokens.css">
<link rel="stylesheet" href="{BRAND}brand.css">
{module}<style>
{hide}{SKY}</style>
</head>
<body>
{element}<header class="brand-header">
<svg class="brand-motif" data-motif="builder" viewBox="0 0 32 32" aria-hidden="true"><use href="{BRAND}motifs.svg#motif-builder"></use><use class="brand-motif-motion" href="{BRAND}motifs.svg#motif-builder-motion"></use></svg>
<strong class="brand-logo">{name}</strong>
{_nav(site)}<svg class="brand-avatar" aria-hidden="true"><use href="{BRAND}beaver.svg#beaver"></use></svg>
</header>
<main>
<h1>{heading}</h1>
<p>{intro}</p>
{alert}
<form method="post" action="/{code}/render">
{controls}
<p><button type="submit">{submit}</button></p>
</form>
</main>
<footer class="brand-footer"><p>{name}</p></footer>
</body>
</html>
"""


def _zip(manifest, core_path, render):
    with tempfile.TemporaryDirectory(prefix="infinito-builder-") as tmp:
        role = render(manifest, core_path, tmp, False)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(role.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(tmp).as_posix())
            archive.writestr("infinito-builder.yml", yaml.safe_dump(manifest, sort_keys=False))
            archive.writestr("inventory-snippet.yml", inventory_snippet(role, tmp))
        return role.name, buffer.getvalue()


class Unreadable(Exception):
    pass


def _form(environ):
    try:
        declared = (environ.get("CONTENT_LENGTH") or "0").strip(" \t")
        if not LENGTH.fullmatch(declared):
            raise ValueError(declared)
        length = int(declared)
        if length > MAX_BODY:
            raise Unreadable("413 Content Too Large", "error.too_large")
        body = environ["wsgi.input"].read(length)
        if len(body) < length:
            raise TimeoutError
        return parse_qs(body.decode("utf-8"), keep_blank_values=True)
    except ValueError:
        raise Unreadable("400 Bad Request", "error.invalid_form") from None
    except TimeoutError:
        raise Unreadable("408 Request Timeout", "error.too_slow") from None


def _route(served, path):
    code, _, rest = path.lstrip("/").partition("/")
    if code in served:
        return served[code], rest
    return served[i18n.SOURCE], path.lstrip("/")


class App:
    """
    Args:
        core_path: the core checkout whose skeleton renders the roles.
        render: the function that renders a manifest into a repository root.
        frame: what every page shows around the form.
        served: every language by its code.
    """

    def __init__(self, core_path, render, frame, served):
        self._core_path, self._render = core_path, render
        self._frame, self._served = frame, served
        self._turns = Turns(WAITING)

    def __call__(self, environ, start_response):
        language, rest = _route(self._served, environ.get("PATH_INFO", "/"))
        try:
            answer = self._answer(environ, language, rest)
        except Exception as exc:
            where = place(exc)
            LOG.exception("no role was built, %s", where, exc_info=False)
            answer = _said(language, "500 Internal Server Error", "error.not_built")
        start_response(answer.status, [("Content-Type", answer.kind), ("Content-Length", str(len(answer.data))), *answer.more])
        return [] if environ.get("REQUEST_METHOD") == "HEAD" else [answer.data]

    def _answer(self, environ, language, rest):
        method = environ.get("REQUEST_METHOD")
        if rest == "" and method in ("GET", "HEAD"):
            return Answer("200 OK", page(self._frame, language).encode("utf-8"))
        if rest != "render" or method != "POST":
            return _said(language, "404 Not Found", "error.not_found")
        if not environ.get("CONTENT_TYPE", "").startswith(FORM_TYPE):
            return _said(language, "415 Unsupported Media Type", "error.form_only")
        try:
            return self._built(_form(environ), language, environ.get("REMOTE_ADDR"))
        except Unreadable as exc:
            return _said(language, *exc.args)
        except (Busy, core.TooSlow) as exc:
            LOG.warning("no role was built, %s", place(exc))
            return _said(language, "503 Service Unavailable", "error.busy", (AGAIN,))

    def _built(self, form, language, visitor):
        """
        Args:
            form: the parsed form.
            language: the language of the page.
            visitor: the address of the visitor, None when the server knows none.
        """
        schema = self._frame.schema
        try:
            manifest = manifest_from_form(schema, form)
            with self._turns.turn(visitor):
                name, data = _zip(manifest, self._core_path, self._render)
        except core.TooSlow:
            raise
        except (ValueError, core.CoreError) as exc:
            fields = refused(schema, str(exc))
            LOG.warning("%s, %s", "a form was refused" if fields else "no role was built", place(exc))
            shown = page(self._frame, language, _submitted(schema, form), _problems(fields, language.text))
            return Answer("400 Bad Request", shown.encode("utf-8"))
        return Answer("200 OK", data, "application/zip", (("Content-Disposition", f'attachment; filename="{name}.zip"'),))


class Answer(NamedTuple):
    status: str
    data: bytes
    kind: str = "text/html; charset=utf-8"
    more: tuple = ()


def _said(language, status, key, more=()):
    return Answer(status, language.text(key).encode("utf-8"), "text/plain; charset=utf-8", more)


def make_app(core_path, schema=None, render=render, languages=None, site=NOTHING):
    """Return the WSGI application of builder.infinito.nexus.

    Args:
        core_path: the core checkout whose skeleton renders the roles.
        schema: the core skeleton schema; read from core_path when omitted.
        render: the function that renders a manifest into a repository root.
        languages: core meta/languages.yml; read from core_path when omitted.
        site: what the deployment around the page decides, its nav and cosmos.
    """
    schema = schema if schema is not None else core.schema(core_path)
    languages = languages if languages is not None else core.languages(core_path)
    served = i18n.load(i18n.LOCALE, languages)
    return App(core_path, render, Frame(schema, list(served), site), served)


def _problems(fields, text):
    """
    Args:
        fields: the schema entries of the refused fields.
        text: the string lookup of the language the page is rendered in.

    Returns:
        the lines for the visitor.
    """
    if not fields:
        return [text("error.not_built")]
    return [text("error.field_refused").replace("{field}", field["help"]) for field in fields]


def _submitted(schema, form):
    return {
        f["name"]: form.get(f["name"], []) if f.get("multiple") else form.get(f["name"], [""])[0]
        for f in schema
    }
