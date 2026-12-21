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
- **The worker runs only its own version's payloads**, so a module, param or default
  can change between versions without compatibility code. Any change to them needs a
  new version. The worker has to read a payload to refuse it, so `plugin_version`
  never moves. Checks in Seizu are a courtesy.
- **A param never names** an environment variable, a path, a command or the graph
  database. Those are `fixed_argv`. Credentials go through cartography's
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
