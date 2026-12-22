# Agent Guidelines

A Seizu workflow plugin that adds the `cartography_sync` activity. Cartography
runs in the image built by mappedsky/seizu-cartography-worker, which installs this
package for the modules they share.

## Layout

Under `src/seizu_cartography_worker_plugin/`:

| Path | Used by | What it is |
|---|---|---|
| `registry.py` | Seizu and the worker | Every module, param and credential variable, and how they become a command. **The security boundary** |
| `payloads.py` | Seizu and the worker | Workflow and activity payloads |
| `contract_check.py` | The worker's build, `contract/Dockerfile` | Compares the registry with an installed cartography |
| `plugin.py` | Seizu | The `WorkflowPlugin` it loads |
| `config.py`, `settings.py` | Seizu | The form, save-time checks, workflow input, and settings |
| `workflows.py` | Seizu's Temporal worker | The Temporal workflows |

`SEIZU_REF` is the Seizu commit whose `reporting.workflow_plugins` the tests and
mypy read. `docs/modules.md` is generated from the registry.

## Rules

- **The shared modules use the standard library only** and import nothing from
  Seizu. The worker imports them by name: renaming one, or a function in it, breaks
  the worker.
- **The worker accepts this version and the older ones it lists.** Changing what a
  saved sync does (a default, or what a param means) or removing a module or param
  makes older versions incompatible: say so in the release notes, for the worker's
  list. `plugin_version` in the payload never moves. Checks in Seizu are a courtesy.
- **A param never names** an environment variable, a path, a command, the graph
  database or **where cartography connects**. Workflow authors are not the operator,
  and must not be able to send the operator's credentials to a server of their own. Credentials go through cartography's
  `--*-env-var` flags with fixed `CARTOGRAPHY_*` names.
- **Every flag is accounted for:** emitted, or listed in `unsupported_flags` with
  the reason. `make contract` fails otherwise.
- **The version starts with `CARTOGRAPHY_VERSION`.** Our own fixes add a fourth
  number.
- **Durable names.** Workflow types (`cartography_sync`, `cartography_module`),
  the `seizu-cartography-module:<module>` mutex ID, activity names and payload
  fields appear in running workflows and stored definitions. Add; never rename.
- **`workflows.py` runs in Temporal's sandbox:** deterministic, no I/O, no
  `reporting` import. `__init__.py` imports nothing.
- **Import only `reporting.workflow_plugins` from Seizu**, and never list `seizu`
  as a dependency.
- **Workflows** start from `permissions: {}`, grant per job, and check out with
  `persist-credentials: false`. `zizmor` and `actionlint` run in pre-commit.

## Adding a module or param

`make contract` fails when a cartography release adds an option. Before adding it
to the registry, **read how cartography uses the value**, in
`cartography/intel/<module>`. Its name and help text are not enough: a harmless
looking account name can be built into a hostname. Then put it in the first row that
fits:

| The value | In the registry |
|---|---|
| Is a credential, or names the variable holding one | `fixed_argv` with a fixed `CARTOGRAPHY_*` name, and `required_env` or `optional_env` |
| Is a report source that can be a bucket as well as a directory | `addresses`, defaulting to the fixed container path, with the SDK's credentials in `optional_env` |
| Is a file or directory | `fixed_argv` with a fixed container path. If the file is optional, a variable the library reads instead, through `env_mappings` |
| Decides which server is contacted: a URL, host, domain, site, endpoint, region host or proxy | `addresses`, with `_address(...)`. Never a param, even for a module without credentials, and even if the default is the vendor's |
| Is part of a hostname, as in `https://{account}.vendor.com` | A param with a `pattern` of the vendor's own format, and a case in `test_params_built_into_a_hostname_cannot_change_the_host` |
| Cannot be decided from the code | `unsupported_flags`, with the reason |
| Is anything else | A param. Without a `pattern` it cannot hold `/`, `@`, `#` or `?`. Use `pattern=ANY_VALUE` only after checking that the value never reaches a hostname |

Then:

- Mark an address `required=True` if cartography skips the module without it: it
  exits successfully, so the run would look like it worked.
- If a released param becomes an address, saved workflows still have it.
  `migrate_parameters` drops it only when it is the default, since dropping another
  would send credentials to the wrong server.
- Look again at existing params when an upgrade changes how a module connects.
- A new variable also goes in the `seizu-cartography-worker` service in Seizu's
  `docker-compose.yml`, which passes only the variables it lists.

## Commands

```bash
make test       # pytest, against a local Temporal server
make lint       # pre-commit on every file, including mypy
make contract   # after changing the registry
make docs       # after changing the registry
```

`SEIZU_SRC=../seizu make …` reads the plugin API from a local checkout. After
editing `pyproject.toml`, run `uv lock` and commit both files together. README.md
has the steps for a cartography upgrade.
