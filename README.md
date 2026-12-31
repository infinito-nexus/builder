# Infinito.Nexus Builder 🧱

Make your app Infinito.Nexus compatible: turn an existing web application into a `web-app-cst-<name>` role that the Infinito.Nexus framework deploys, from a few answers or from your `compose.yml`.

Scope and decisions: [001 - Builder](docs/requirements/001-builder.md).

## How it works

Core owns the role format. The builder fills a manifest, `infinito-builder.yml`, and renders it with the role skeleton of the core version you choose, so the generated role always matches the core that deploys it.

## Install

```sh
pip install git+https://github.com/infinito-nexus/builder
```

## Usage

```sh
infinito-builder import compose.yml
infinito-builder new --manifest infinito-builder.yml
infinito-builder new
```

`import` maps the compose file onto a manifest and lists what it could not map and which required fields are still missing. A mount from the host that brings a file or a system folder or covers a system folder of the container, a second port, a variable that comes from the shell, and every other key of the application that the platform does not set itself, such as `command`, `env_file` or `devices`, stay out of the manifest and are named in that list, as is a top-level `include`. A named volume or one without a source becomes a volume at any path, `/etc` included. Neither `import` nor the wizard replaces an existing manifest without `--force`. A compose file never holds `description`, `homepage` and `license`: add them to `infinito-builder.yml` before you run `new --manifest`. `new` renders `ansible/roles/web-app-cst-<name>/` into the current repository and prints the inventory snippet that tells Infinito.Nexus where to pull the role from. Without `--manifest`, `new` first asks for the kind, `container` for an application image or `static` for a site of the Infinito.Nexus family on the shared brand kit, and then only for the fields of that kind.

`infinito-builder serve` runs the web form of builder.infinito.nexus on <http://127.0.0.1:8000/>: the same fields, hidden without JavaScript where they do not belong to the chosen kind, answered with a zip of the role, its manifest and the inventory snippet. It accepts no uploads. Every language of core `meta/languages.yml` is served under `/<code>/`; the strings live in `src/infinito_builder/locale/builder.yml` with one catalog per language at `src/infinito_builder/locale/<code>/LC_MESSAGES/builder.po`, and an entry without a translation renders the English source.

`--core <tag>` renders with that core release, `--core <path>` with a local core checkout; without it the latest release is used. Fetched releases are cached under `~/.cache/infinito-builder/core/`. The role skeleton is on the main branch of core since 19 December 2026. Releases tagged before that, `v17.0.0` among them, do not hold it and are refused; while the latest release is one of them, pass a checkout of core's main branch with `--core <path>`.

## Development

```sh
PYTHONPATH=src python3 -m unittest discover -s tests
```

## License

[Infinito.Nexus Community License (Non-Commercial)](LICENSE.md).

## Author

Kevin Veen-Birkenbach <kevin@veen.world>
