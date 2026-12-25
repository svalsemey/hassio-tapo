# Contributing

Thank you for your interest in improving Tapo / Kasa for Home Assistant.

## Code style and quality

- Python 3.14 only, strongly typed everywhere; every overriding method carries
  `@override`.
- No bare `except` and no `except Exception`; catch explicit exceptions and
  raise translated Home Assistant exceptions with `from err`.
- Docstrings for every module, class and function; comments explain why, in
  English.
- Prefer Home Assistant helpers to home-grown abstractions (`DataUpdateCoordinator`,
  entity descriptions, `icons.json`, translated exceptions).
- Keep the `client` package free of any Home Assistant import, and independent
  of the device family: it is tested on its own.
- Never log credentials, session keys nor stream URLs holding them, and keep
  them out of the diagnostics.
- The integration is released under the MIT license: never copy code from a
  project whose license is not compatible with it, such as a GPL library.
- Keep `quality_scale.yaml` in sync: update the status of a rule in the same
  pull request that implements it.

## Static checks and linters

- Ruff, with the rules of Home Assistant core, which apply when the repository
  is checked out as the `config` folder of a core checkout (`tests/ruff.toml`
  extends the rules of the core tests): `ruff check .` and `ruff format .`
- mypy, with the strict options of Home Assistant configured in
  `pyproject.toml`: `mypy`
- hassfest: `python3 -m script.hassfest --integration-path config/custom_components/tapo_kasa`,
  from the root of the Home Assistant core checkout

## Tests

- Tests use [`pytest-homeassistant`](https://pypi.org/project/pytest-homeassistant/),
  released with Home Assistant; its version in `requirements_test.txt` matches
  the minimum supported Home Assistant version (`homeassistant` in `hacs.json`).
  Renovate only proposes its patch releases; raise it by hand together with that
  minimum version, and regenerate the snapshots.
- The devices are simulated at the HTTP level: the real client runs on a session
  answered by the HTTP mock of Home Assistant. `tests/fake_device.py` describes
  what a device answers, and the `tests/wire_*.py` fakes perform the login and
  the cipher of each transport. Device fixtures live in `tests/fixtures`, with
  made-up credentials, addresses and names: never commit data from a real
  device.
- Entities and diagnostics are checked with snapshots (`tests/snapshots`); after
  an intended change, regenerate them with `pytest --snapshot-update` and review
  the diff.
- Run them in a dedicated virtual environment:

  ```shell
  uv venv .venv --python 3.14
  VIRTUAL_ENV=.venv uv pip install -r requirements_test.txt
  .venv/bin/mypy
  .venv/bin/pytest --cov
  ```

- `tests/test_faults.py` replays the setup, a refresh, writes and a cycle of
  trigger logs with one fault at one step: one fault of each family per class
  of step runs with the other tests, and every fault at every step only with
  the `exhaustive` marker, which the nightly workflow selects:

  ```shell
  .venv/bin/pytest -m exhaustive tests/test_faults.py
  ```

- Branch coverage stays at 100% for every module of the integration: the
  validation workflow fails as soon as one module has a line or a branch that
  no test runs.

## Documentation

The [`docs`](docs/README.md) folder has two parts:

- The user guide, in [`docs/guide`](docs/README.md#user-guide), explains in
  detail how to set up and use the integration: supported devices,
  configuration, entities, examples, data updates, known limitations,
  troubleshooting, test status, security and privacy. The README at the root
  sums it up.
- The technical reference, in the rest of [`docs`](docs/README.md#technical-reference),
  describes what each Tapo and Kasa device type exposes and how it works:
  discovery, transports, logins, requests with their members and values,
  events, media, device behaviours and limits, and how the integration maps
  each feature to an entity.

Read the documents of a device type before working on it, and keep both
parts in step with the code: a change of behaviour updates the matching
documents of the user guide and of the technical reference, and the README
when it sums up what changed, in the same pull request.

## Supporting a new device

Support is added from what the device reports, which its diagnostics file
shows, or the debug logs of the setup when it cannot be added yet. Describe
the new entities in the platform they belong to, add their names to
`strings.json` and the translations and their icons to `icons.json`, add or
extend an anonymized fixture in `tests/fixtures`, update the entity tables
of `docs/guide/entities.md`, the support tables of `docs/guide/devices.md`
and of the README, and the summary of the README when a device type gains a
kind of entity, and record what the device exposes in the document of its
device type in `docs`.

## Translations

`strings.json` holds the English texts and is copied to `translations/en.json`.
Every change of `strings.json` updates all the files of `translations/` in the
same pull request, with natural wording following the official Home Assistant
translation of each language.

## Commit and pull request guidelines

- One feature or fix per pull request, with its tests and documentation
  (README, docs/guide, docs, translations).
- Commit subject in the imperative mood, capitalized, without prefix nor final
  period; the body explains what changed and why.
- The `version` of `manifest.json` is raised in the commit changing the
  integration; a release is published by pushing the matching `vX.Y.Z` tag.

## Reporting issues

Use the issue forms: they ask for the versions, the device model and firmware,
the device kind and the diagnostics file, which is what most issues need.
