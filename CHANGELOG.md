# Changelog

## [0.1.0] - 2027-01-02

First release: the builder turns an existing web application into a
`web-app-cst-<name>` role that Infinito.Nexus deploys.

- `infinito-builder import` maps a `compose.yml` onto a manifest and names
  everything it leaves out, such as host mounts of system folders and variables
  that hold a secret.
- `infinito-builder new` renders the role with the skeleton of the core release
  you choose, from a manifest or from a few questions. Core v18.0.0 is the first
  release that holds the skeleton.
- `infinito-builder check` runs the tests of the core on your roles, in a copy
  of the core that it deletes afterwards.
- `infinito-builder serve` shows the same questions as a web page and answers
  with the role as a zip. Every language of the core is offered; a text without
  a translation shows in English.
- `python -m infinito_builder.public` runs that page behind waitress for a
  public address, with limits for what a visitor can use up.
- The role `web-app-cst-builder` deploys the page on Infinito.Nexus.
