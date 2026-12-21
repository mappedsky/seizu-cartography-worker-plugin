# Agent Guidelines

A Seizu workflow plugin that adds the `cartography_sync` activity. Cartography
runs in the image built by mappedsky/seizu-cartography-worker; this repository
owns the protocol between them.

## Layout

| Path | What it is |
|---|---|
| `src/seizu_cartography_worker_plugin/plugin.py` | The `WorkflowPlugin` Seizu loads |
| `…/config.py` | The activity's form fields, save-time checks and workflow input |
| `…/catalog.py` | The worker's description, fetched in the background |
| `…/workflows.py`, `…/payloads.py` | Temporal workflows and their payloads |
| `protocol/` | `seizu-cartography/1`: the spec, its JSON Schema (generated) and the conformance checker |
| `SEIZU_REF` | The Seizu commit whose `reporting.workflow_plugins` the tests and mypy read |

## Rules

- **No list of cartography modules, flags or credentials here.** They belong to
  the worker, whose version is chosen separately. What the form needs comes from
  the worker's description.
- **Checks here are a courtesy.** The worker validates every payload. A saved
  sync must run without this process ever having reached the worker.
- **Durable names.** Workflow types (`cartography_sync`, `cartography_module`),
  the `seizu-cartography-module:<module>` mutex ID, activity names and payload
  fields appear in running workflows and stored definitions. Add; never rename.
- **`workflows.py` and `payloads.py` run in Temporal's sandbox:** deterministic,
  no I/O, no `reporting` import. `__init__.py` imports nothing.
- **Import only `reporting.workflow_plugins` from Seizu**, and never list `seizu`
  as a dependency.
- **Protocol changes** start in `protocol/README.md`, then `make schema`, then the
  checker, then the worker's `scripts/sync-conformance.sh`. Version 1 only grows.
- **Workflows** start from `permissions: {}`, grant per job, and check out with
  `persist-credentials: false`. `zizmor` and `actionlint` run in pre-commit.

## Commands

```bash
make test     # pytest, against a local Temporal server
make lint     # pre-commit on every file, including mypy
make schema   # after changing a payload or the description
```

`SEIZU_SRC=../seizu make …` reads the plugin API from a local checkout. After
editing `pyproject.toml`, run `uv lock` and commit both files together. To
release, set the version in `pyproject.toml`, then tag `v<version>`.
