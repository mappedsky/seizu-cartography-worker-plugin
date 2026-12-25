# seizu-cartography-worker-plugin

A [Seizu](https://github.com/mappedsky/seizu) workflow plugin that runs
[cartography](https://github.com/cartography-cncf/cartography) on a schedule. It
adds the `cartography_sync` activity to Seizu's workflow editor and orchestrates
the runs. Cartography itself runs in a separate container,
[seizu-cartography-worker](https://github.com/mappedsky/seizu-cartography-worker),
which holds the credentials.

```
Seizu web + Temporal worker                    seizu-cartography-worker
┌──────────────────────────────┐   Temporal   ┌──────────────────────────┐
│ this plugin: form, checks,   │ ───────────▶ │ checks again, then runs  │
│ workflows                    │  task queue  │ cartography. Credentials │
└──────────────────────────────┘              └──────────────────────────┘
```

The plugin holds the list of cartography modules and options a sync may use, so
the form works without the worker. The worker installs this same package and checks
every run against it.

## Versions

A version is the cartography release the plugin is for, with an optional fourth
number for our own fixes: `0.145.0`, then `0.145.0.1`. The worker image has the same
versions, and each Seizu release names a matching pair.

**Upgrade the worker first, then Seizu.** Each worker accepts its own plugin version
and the older ones [it lists as
compatible](https://github.com/mappedsky/seizu-cartography-worker#versions), so syncs
keep running in between. It refuses any other version, such as a plugin newer than
itself: the sync fails with an error saying what to upgrade, and the next scheduled
run after that works as usual.

## Installing

Seizu's published image and package already include this plugin. To run another
version, build an image on Seizu's and use it for both the web service and the
Temporal worker, after moving the worker to the same version:

```dockerfile
FROM ghcr.io/mappedsky/seizu:<version>
USER root
RUN uv pip install --system seizu-cartography-worker-plugin==0.146.0.1
USER seizu
```

It needs a Seizu with workflow plugin API 1.

## Settings

Set these on Seizu's web service and Temporal worker. The worker's own settings
are in [its README](https://github.com/mappedsky/seizu-cartography-worker#configuration).

| Variable | Default | What it controls |
|---|---|---|
| `CARTOGRAPHY_ENABLED_MODULES` | all | Comma-separated modules a workflow may use. Set the same value on the worker, which enforces it |
| `CARTOGRAPHY_OCI_REGISTRY_IDS` | empty | Comma-separated registry IDs to expose in the OCI registry picker. Configure the same IDs on the Cartography worker |
| `CARTOGRAPHY_OCI_QUERY_REGISTRY_IDS` | empty | Registry IDs that take their full repository list from a query input |
| `CARTOGRAPHY_TASK_QUEUE` | `seizu-cartography` | The Temporal task queue the cartography worker polls. Set the same value on the worker |
| `CARTOGRAPHY_MODULE_TIMEOUT_SECONDS` | `3600` | Limit for one module run, unless the activity sets its own |
| `CARTOGRAPHY_MODULE_WAIT_SECONDS` | `3600` | How long a run waits for an overlapping run of the same module |
| `CARTOGRAPHY_QUEUE_WAIT_SECONDS` | `600` | How long a module run waits for a cartography worker to pick it up. The sync then fails, so set it above the time a worker restart takes |
| `CARTOGRAPHY_SYNC_RETRY_ATTEMPTS` | `2` | Attempts for one module run. Configuration errors are never retried |

When `CARTOGRAPHY_OCI_REGISTRY_IDS` is set, each `oci_registry` run selects one registry. Add an
`oci_registry` run for each registry to inventory. The worker owns endpoints and credentials and
decides which registries accept query results. For a query-backed registry, connect a query that
returns one `details` map per registry with `registry` and a non-empty `repositories` list.
When enabling profiles, replace existing OCI runs with runs that select a registry.

[docs/modules.md](docs/modules.md) lists the modules, their params, and the
credentials and files each one needs on the worker.

## How runs behave

- A sync's module runs execute one at a time, in order. For parallel runs, put
  several `cartography_sync` activities in one workflow stage.
- Two runs of the same module never overlap, whichever workflow or schedule they
  belong to: concurrent runs would delete each other's data. The second waits.
- A failed module run is recorded and the sync continues, unless **Stop on
  failure** is set. A param the worker refuses is a failed module run.

## Developing

```bash
make test       # unit tests, against a local Temporal server
make lint       # pre-commit on every file, including mypy
make contract   # check the registry against the cartography image it is for
make docs       # regenerate docs/modules.md
```

Tests read Seizu's plugin API from the commit in `SEIZU_REF`.
`SEIZU_SRC=../seizu make test` uses a local checkout.

### Upgrading cartography

1. Change the release and digest in `contract/Dockerfile`, `CARTOGRAPHY_VERSION` in
   `registry.py`, and the version in `pyproject.toml`. Run `uv lock`.
2. Run `make contract`. It lists every module and flag that was added, renamed or
   removed, and has the new CLI parse every module's default command.
3. Review each one, following
   [Adding a module or param](AGENTS.md#adding-a-module-or-param). An option that is a
   credential, a path or an address is never a param.
4. Run `make docs`, merge, and tag `v<version>`.
5. Release the [worker](https://github.com/mappedsky/seizu-cartography-worker) with the
   same version. A fix here alone needs a worker release too.
