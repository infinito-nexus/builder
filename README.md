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
infinito-builder check
```

`import` maps the compose file onto a manifest and lists what it could not map and which required fields are still missing. The application is the first service that publishes a port a browser can open, with a proxy, a database tool or a store taken only when nothing else does; a service called `app`, `server` or `web` gives the role the name of the project or of its image. These stay out of the manifest and are named in that list:

- a mount from the host that brings a file or a system folder or covers a system folder of the container
- a mount from the host that is read-only, or whose source or target ends like the name of a file, such as `./data-1.2:/data`
- a mount in the short form that can be an address with a login, such as `//shop:/…@store/files:/files` or `shop:/a@b`
- a mount whose path in the container holds `{{`, `{%` or `{#`, which `new` and the page refuse too
- a second port
- an image without a tag, and the digest beside a tag
- a variable that comes from the shell, holds a list or a mapping, holds a secret, names another service or the local machine, or holds the user, the database or the port that go with such a name: the platform has values of its own for them
- a variable with a name the core refuses, such as `discovery.type`: it takes upper-case letters, digits and underscores
- every other key of the application that the platform does not set itself, such as `command`, `env_file` or `devices`
- the image of a database that brings an extension, and a top-level `include`

A variable or a mount whose text could show a secret is named by its place, such as `entry 3`.

A named volume or one without a source becomes a volume at any other path, `/etc` included.

A secret is known by the name of its variable, such as `API_TOKEN` or `SECRET_KEY_BASE`, or by the form of its text, such as `user:password@host`. One that shows in neither carries over: read the manifest before you commit it.

Neither `import` nor the wizard replaces an existing manifest without `--force`. A compose file never holds `description`, `homepage` and `license`: add them to `infinito-builder.yml` before you run `new --manifest`. `new` renders `ansible/roles/web-app-cst-<name>/` into the current repository and prints the inventory snippet that tells Infinito.Nexus where to pull the role from. Without `--manifest`, `new` first asks for the kind, `container` for an application image or `static` for a site of the Infinito.Nexus family on the shared brand kit, and then only for the fields of that kind.

`check` runs the tests of the core, `make test`, on every `ansible/roles/web-app-cst-<name>/` of the current repository. The core pulls the roles through an inventory, as a deploy does, into a copy of its last commit below `~/.local/share/worktrees/`, the folder its test container mounts. `INFINITO_WORKTREE_ROOTS` names another folder for it; one inside a checkout of the core is passed over. The copy is deleted at the end, also when the run is broken off, and a checkout named with `--core <path>` is only read. The test container of the core writes as root: where your user may not delete its files, `check` names the folder that stays, and a run you break off can go on inside the container until it ends. The tests run in the test container of the core; `INFINITO_TEST_RUNNER=host` runs them without Docker. In a GitHub workflow of your own, run them without Docker, set `INFINITO_GHCR_MIRROR_REPOSITORY=infinito-nexus/core`, where the core keeps its copies of the images, and install the Codex client as `.github/workflows/core.yml` does. The first check of a release fetches the whole history of the core, more than a gigabyte, because its tests read the release tags; `--core <path>` uses the history you have. No other command runs these tests.

`infinito-builder serve` runs the web form of builder.infinito.nexus on <http://127.0.0.1:8000/>: the same fields, hidden without JavaScript where they do not belong to the chosen kind, answered with a zip of the role, its manifest and the inventory snippet. It accepts no uploads. `INFINITO_BUILDER_SITE` hands the page its nav and its sky as JSON: `{"nav": [{"name": "…", "url": "https://…"}], "cosmos": {"module": "/…/cosmos.js", "cookie_domain": "…"}}`; without it there is neither. Every language of core `meta/languages.yml` is served under `/<code>/`; the strings live in `src/infinito_builder/locale/builder.yml` with one catalog per language at `src/infinito_builder/locale/<code>/LC_MESSAGES/builder.po`, and an entry without a translation renders the English source.

For a public address run the page behind waitress. The proxy in front of it sets `X-Forwarded-For`, takes in a whole request before it passes it on, and limits the connections of one address:

```sh
pip install waitress
INFINITO_BUILDER_CORE=v18.0.0 INFINITO_BUILDER_PORT=8000 python -m infinito_builder.public
```

`ansible/roles/web-app-cst-builder/` does this in an image of its own. What a visitor can use up has a limit, and each limit has an answer:

| Limit | Value | Answer |
| --- | --- | --- |
| size of a form | 64 KiB | 413 |
| entries of one field | 200, each up to 4096 characters | 400, the page names the field |
| roles built at the same time | 1 | the next one waits |
| forms waiting for their role | 4 | 503 with `Retry-After` |
| forms of one visitor, an address or an IPv6 network of 64 bits | 2 | 503 with `Retry-After` |
| time for one role | 60 seconds | 503 with `Retry-After` |
| silence of a connection | 10 seconds | the connection ends |
| time for a request to arrive | 30 seconds | 408, behind waitress the connection ends |
| time for a visitor to take an answer | 30 seconds, 10 seconds in `serve` | the connection ends |
| open connections, `serve` | 32 | 503 with `Retry-After` |
| open connections, waitress | 100 | the next one waits in the queue of the system |

The log names the kind of an error and its place in the code, never an address, a path or an answer of a visitor.

`--core <tag>` renders with that core release, `--core <path>` with a local core checkout; without it the latest release is used. A text like `v18.0.0` is always the release; a folder of that name is reached by `./v18.0.0`. Fetched releases are cached under `~/.cache/infinito-builder/core/`, those of `check` under `~/.cache/infinito-builder/checkout/`. `v18.0.0` is the first release that holds the role skeleton; an older one is refused.

## Development

```sh
PYTHONPATH=src python3 -m unittest discover -s tests
PYTHONPATH=src python3 -m unittest discover -s tests/release
```

The second line renders with a real core: the latest release, or the checkout or tag in `INFINITO_BUILDER_CORE`.

The linter and the build tools are pinned in `tests/requirements.txt`, and `tests/sample/infinito-builder.yml` is the manifest whose role goes through `make test` and `make lint` of the core.

## License

[Infinito.Nexus Community License (Non-Commercial)](LICENSE.md).

## Author

Kevin Veen-Birkenbach <kevin@veen.world>
