import html
import io
import logging
import re
import sys
import tempfile
import threading
import zipfile
from pathlib import Path
from socketserver import ThreadingMixIn
from urllib.parse import parse_qs
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

import yaml

from . import core, i18n
from .fields import applies, coerce, refused
from .snippet import inventory_snippet

LOG = logging.getLogger(__name__)
BRAND = "/_infinito/cdn/roles/web-app-cst-brand/latest/v1/"
MAX_BODY = 64 * 1024
LENGTH = re.compile(rf"[0-9]{{1,{sys.int_info.str_digits_check_threshold}}}")
FORM_TYPE = "application/x-www-form-urlencoded"


def manifest_from_form(schema, form):
    """Build a manifest from a submitted form.

    Args:
        schema: the core skeleton schema.
        form: the parsed form, as parse_qs returns it.
    """
    manifest = {}
    for field in schema:
        if not applies(field, manifest.get("kind")):
            continue
        values = form.get(field["name"], [])
        if field.get("multiple") and not field.get("choices"):
            values = [line for value in values for line in value.splitlines()]
        raw = values if field.get("multiple") else (values[0] if values else "")
        try:
            value = coerce(field, raw)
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


def page(schema, language, codes, values=None, errors=()):
    """Render the builder page: the form, and the errors of a failed render.

    Args:
        schema: the core skeleton schema.
        language: the i18n.Language the page is rendered in.
        codes: every served language code, linked as hreflang alternates.
        values: the values to prefill, by field name; defaults otherwise.
        errors: the error lines to show above the form.
    """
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
    return f"""<!DOCTYPE html>
<html lang="{code}" dir="{html.escape(language.direction)}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{name}</title>
{_alternates(codes)}
<link rel="stylesheet" href="{BRAND}tokens.css">
<link rel="stylesheet" href="{BRAND}brand.css">
<style>
{hide}</style>
</head>
<body>
<header class="brand-header">
<svg class="brand-motif" data-motif="builder" viewBox="0 0 32 32" aria-hidden="true"><use href="{BRAND}motifs.svg#motif-builder"></use><use class="brand-motif-motion" href="{BRAND}motifs.svg#motif-builder-motion"></use></svg>
<strong class="brand-logo">{name}</strong>
<svg class="brand-avatar" aria-hidden="true"><use href="{BRAND}beaver.svg#beaver"></use></svg>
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
        role = render(manifest, core_path, Path(tmp) / "ansible" / "roles", False)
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
        return parse_qs(environ["wsgi.input"].read(length).decode("utf-8"), keep_blank_values=True)
    except ValueError:
        raise Unreadable("400 Bad Request", "error.invalid_form") from None
    except TimeoutError:
        raise Unreadable("408 Request Timeout", "error.invalid_form") from None


def _route(served, path):
    code, _, rest = path.lstrip("/").partition("/")
    if code in served:
        return served[code], rest
    return served[i18n.SOURCE], path.lstrip("/")


def make_app(core_path, schema=None, render=core.render, languages=None, locale=None):
    """Return the WSGI application of builder.infinito.nexus.

    Args:
        core_path: the core checkout whose skeleton renders the roles.
        schema: the core skeleton schema; read from core_path when omitted.
        render: the function that renders a manifest into a roles directory.
        languages: core meta/languages.yml; read from core_path when omitted.
        locale: the directory holding builder.yml and the catalogs; the
            package's locale/ when omitted.
    """
    schema = schema if schema is not None else core.schema(core_path)
    languages = languages if languages is not None else core.languages(core_path)
    served = i18n.load(locale or i18n.LOCALE, languages)
    codes = list(served)
    one_render = threading.Lock()

    def app(environ, start_response):
        method = environ.get("REQUEST_METHOD")
        language, rest = _route(served, environ.get("PATH_INFO", "/"))
        text = language.text

        def reply(status, body, content_type="text/html; charset=utf-8", extra=()):
            data = body.encode("utf-8") if isinstance(body, str) else body
            start_response(status, [("Content-Type", content_type), ("Content-Length", str(len(data))), *extra])
            return [] if method == "HEAD" else [data]

        if rest == "" and method in ("GET", "HEAD"):
            return reply("200 OK", page(schema, language, codes))
        if rest != "render" or method != "POST":
            return reply("404 Not Found", text("error.not_found"), "text/plain; charset=utf-8")
        if not environ.get("CONTENT_TYPE", "").startswith(FORM_TYPE):
            return reply("415 Unsupported Media Type", text("error.form_only"), "text/plain; charset=utf-8")
        try:
            form = _form(environ)
        except Unreadable as exc:
            status, key = exc.args
            return reply(status, text(key), "text/plain; charset=utf-8")
        try:
            manifest = manifest_from_form(schema, form)
            with one_render:
                name, data = _zip(manifest, core_path, render)
        except (ValueError, core.CoreError) as exc:
            fields = refused(schema, str(exc))
            detail = [field["name"] for field in fields] or str(exc)
            LOG.warning("no role was built, %s: %r", type(exc).__name__, detail)
            values, problems = _submitted(schema, form), _problems(fields, text)
            return reply("400 Bad Request", page(schema, language, codes, values, problems))
        disposition = ("Content-Disposition", f'attachment; filename="{name}.zip"')
        return reply("200 OK", data, "application/zip", [disposition])

    return app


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


class Handler(WSGIRequestHandler):
    timeout = 10


class Server(ThreadingMixIn, WSGIServer):
    daemon_threads = True


def listen(app, host, port, handler):
    """
    Args:
        app: the WSGI application.
        host: the address to bind.
        port: the port to bind; 0 takes a free one.
        handler: the request handler, whose timeout ends a silent connection.

    Returns:
        the server, with a thread of its own for each connection.
    """
    return make_server(host, port, app, Server, handler)


def serve(core_path, host, port):
    with listen(make_app(core_path), host, port, Handler) as server:
        print(f"builder on http://{host}:{port}/")
        server.serve_forever()
