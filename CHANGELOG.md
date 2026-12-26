<!--
Copyright: (c) 2026, Richard Lynch
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Changelog

All notable changes to this collection are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the collection
uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.2.0] — 2026-12-26

### Added

- **`OP_CREDENTIALS_CACHE_FILE` sets where `onepassword_cached` keeps its cache.** Until now only the
  `cache_file` argument could move the file, so a role that reads secrets through the lookup always
  left them in plain text beside the project's `ansible.cfg`. An explicit argument still wins, and
  without either the path is unchanged. The file is written mode 0600 wherever it lives, as before.

### Changed

- **A refused URL's message says "unparsable URL refused".** `InvalidUrlError` from
  `module_utils/transport.py` spelt the first word with an extra "e"; only the spelling of the
  message changes.

## [1.1.2] — 2026-12-24

### Security

- **`secrets_manager` passes a secret value to `op` on stdin, never in its arguments.** `generate`,
  `ensure` and `roll` ran `op item create`/`op item edit` through a shell with the value in an
  environment variable, and the shell expanded it into op's argv, where any process on the
  controller that lists processes could read it while op ran. Create is now
  `op item create --vault V --format json -` and roll is `op item edit <title> --vault V --format json`,
  each with the item as a JSON template on stdin through the `command` module; argv carries only the
  vault, the title and flags. Items keep the same category and fields, so `get`, `list` and the
  `onepassword_cached` lookup read them unchanged. `roll` reads the whole item (`--reveal`) and
  writes it back with two values changed: the value field, matched by id (so a built-in field whose
  label was renamed is still found) and by label when no field has that id, and the role's own
  `last_rotation` (the first one in no section; one inside a section is left alone, and one is
  added when the item has none). It refuses an item that does not have exactly one value field.
  A unit test renders every `op` task with sentinel values and fails if one reaches argv or the
  task's environment (it fails on the previous role); the molecule scenario proves the same
  against a recording stub `op`.

### Fixed

- **`secrets_manager` treats an item as absent only when 1Password says it is absent.** The role
  decided whether an item existed from the lookup's exit code alone, so any failed read (a rate
  limit, a network error, an auth failure) counted as "absent", and `ensure` went on to generate a
  value and create a second item for a credential that is in use; `roll`, `remove` and `get` failed
  with a misleading "not found". The lookup now has three outcomes: present; absent, recognised
  from op's own not-found sentence on stderr; or a failed read, which fails the run naming the
  error class (`rate_limited`, `auth`, `network`, `vault_not_found`, `ambiguous_title`,
  `field_missing` or `unknown`) and op's first stderr line, never stdout, before any write and
  under `--check` too. An existing item whose value field is missing is now such a failure rather
  than a reason to create a duplicate. A unit test classifies op's own messages for each case, and
  the molecule scenario proves a rate-limited read creates nothing (it created an item on the
  previous role), a real not-found creates once, and a present item is left alone.

## [1.1.1] — 2026-11-07

### Fixed

- **`require_common` and `COMMON_API_VERSION` are a module_utils FILE (`version.py`), not code in the
  package's `__init__.py`.** AnsiballZ ships a module with the module_utils files its imports name
  and replaces every package `__init__.py` with an empty stub, so a module that did
  `from ...module_utils import require_common` passed every in-process unit test and failed on the
  target with `module ... has no attribute 'require_common'` (first live run of
  `richard_lynch.monitoring.alertmanager_silence` 1.1.0). `__init__.py` re-exports the names for
  in-process callers; a module imports `module_utils.version` by name. A unit test keeps
  `__init__.py` free of definitions.

## [1.1.0] — 2026-11-07

### Added

- **`module_utils/confined_io.py`** — confined file I/O for a root-run program that touches a tree
  another uid can write: an anchored, dir_fd-relative walk with `O_NOFOLLOW` at every component, a
  temp-file-and-rename writer, `ensure_dir`, `unlink` and `run_as`. Moved here from the IaaC hub's
  `scripts/lib/`, whose test suite (attack cases per primitive and the mutation proofs that show each
  protection is load-bearing) moved with it. A role that ships a copy to a host keeps a copy that
  must equal THIS file by code.

### Accepted

- The module library's design rules, ADR-C1..C11 in the IaaC hub's `design/COMMON_LIBRARY.md`, are
  accepted as written on their recommended answers (hub DECISIONS ADR-48..58): HTTP from the target
  through `fetch_url`; Python floor 3.9 on targets with `requires_ansible >= 2.19`; cross-collection
  import with `COMMON_API_VERSION`; doc fragment + `http_argument_spec`; `ansible-test units` layout
  with a fake server per system; the `changed/diff/resource/applied` return contract decided by
  `normalize()`; redaction by key and by value; `--check` semantics with no `*_apply` inside a
  module; per-system collections (`richard_lynch.monitoring` ships the first module built on it,
  `alertmanager_silence`); GPL-3.0-or-later; a resource-model document per resource.

## [1.0.3] — 2026-11-07

### Changed

- The CI, release and disclose callers use ansible-devkit `v0.4.0`; the disclose caller passes
  no secrets and the repository carries a `.disclose-allow`. Renovate config (the shared devkit
  preset, pinned at `v0.4.1`), `.python-version` and the dependency-check baseline
  `deps-baseline.json` are added; `devkit.toml` gains the `[dependencies]` section that names it.

### Fixed

- `secrets_manager` runs its read-only actions under `--check`. The item lookup and the vault
  listing are commands, which a check run skips, so the next task parses empty output and the
  role fails at "Record whether the item exists". Both reads are `check_mode: false` (they
  change nothing), so `get`, `list` and `ensure` of an existing item return real values in a
  check run. An action that would write (create an absent item, roll or remove an existing one)
  reports the write and ends the role, instead of returning a value that was never stored or
  failing on a backup that was never written. The molecule scenario runs the reads in check
  mode against a stub `op`, and `roll` under a real `--check`.

## [1.0.2] — 2026-11-03

### Added

- `meta/main.yml` with `galaxy_info` (author, description, license, minimum Ansible version, tags)
  for every role, so each role carries a description on Galaxy.

### Changed

- CI, disclosure and release callers use ansible-devkit v0.2.2.

## [1.0.1] — 2026-11-03

The first release published to Galaxy; 1.0.0 exists only as the git tag `v1.0.0`.

### Changed

- CI, disclosure and release callers use ansible-devkit v0.2.0; `.github/actionlint.yaml`
  added, so the repository passes `devkit conform`.

## [1.0.0] — 2026-11-02

### Added

- `module_utils` base for HTTP-API modules (`COMMON_API_VERSION = (1, 0)`):
  `transport`, `args`, `errors`, `redact` and `desired_state`, with the
  `http_connection` doc fragment.
- Lookup `onepassword_cached`: a caching wrapper around
  `community.general.onepassword`, with `missing` and `refresh` options and a
  documented cache location (beside the active `ansible.cfg`, else the working
  directory).
- Lookup `reachable_host` and its `plugin_utils.reachable_host` decision logic:
  choose the first answering DNS name of a roaming host, from a direct DNS
  query, with a run-scoped verdict cache kept in a per-user directory that is
  verified (owner, mode, no symlinks) before use.
- Filter `onepassword_refs`: list the `onepassword_cached` reads in a YAML text.
- Roles `deployment_config`, `secrets_manager`, `utils_file_download`,
  `utils_verify_connection`, `application_docker`, `config_networkd`,
  `packages_apt`, `packages_pip`, `setup_pip` and `host_baseline`, each with an
  argument spec, a README and a molecule scenario.
