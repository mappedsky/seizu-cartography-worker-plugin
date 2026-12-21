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
│ this plugin: form, workflows │ ───────────▶ │ module registry, CLI,    │
│                              │  task queue  │ credentials              │
└──────────────────────────────┘              └──────────────────────────┘
```

The plugin has no list of cartography's modules. The worker describes what it can
run, over the [`seizu-cartography/1`](protocol/README.md) protocol, and the form
follows. Upgrading cartography means running a newer worker image; Seizu and this
plugin stay as they are.

## Installing

Seizu's published image already includes this plugin: run the worker and it is
ready. In an image of your own, install it for both the web service and the
Temporal worker:

```bash
uv pip install seizu-cartography-worker-plugin
```

It needs a Seizu with workflow plugin API 1, and a worker that speaks
`seizu-cartography/1`.

## Settings

Set these on Seizu's web service and Temporal worker. The worker's own settings
are in [its README](https://github.com/mappedsky/seizu-cartography-worker#configuration).

| Variable | Default | What it controls |
|---|---|---|
| `CARTOGRAPHY_TASK_QUEUE` | `seizu-cartography` | The Temporal task queue the cartography worker polls. Set the same value on the worker |
| `CARTOGRAPHY_MODULE_TIMEOUT_SECONDS` | `3600` | Limit for one module run, unless the activity sets its own |
| `CARTOGRAPHY_MODULE_WAIT_SECONDS` | `3600` | How long a run waits for an overlapping run of the same module |
| `CARTOGRAPHY_SYNC_RETRY_ATTEMPTS` | `2` | Attempts for one module run. Configuration errors are never retried |

`CARTOGRAPHY_ENABLED_MODULES` is set on the worker only. The form offers what the
worker allows.

## How runs behave

- A sync's module runs execute one at a time, in order. For parallel runs, put
  several `cartography_sync` activities in one workflow stage.
- Two runs of the same module never overlap, whichever workflow or schedule they
  belong to: concurrent runs would delete each other's data. The second waits.
- A failed module run is recorded and the sync continues, unless **Stop on
  failure** is set. A param the worker refuses is a failed module run.

## When the form has no modules

The form says why. The usual reasons:

| Message | What to do |
|---|---|
| No cartography worker is polling task queue … | Start the worker, and check that `CARTOGRAPHY_TASK_QUEUE`, `TEMPORAL_ADDRESS` and `TEMPORAL_NAMESPACE` match on both sides |
| The worker … does not support `seizu-cartography/1` | Replace Seizu's former `ghcr.io/mappedsky/seizu-cartography` image with `ghcr.io/mappedsky/seizu-cartography-worker` |

A new or changed worker is noticed within a few minutes; reload the page to see
its modules. Saved workflows keep running whether or not the form can be filled.

## Developing

```bash
make test     # unit tests, against a local Temporal server
make lint     # pre-commit on every file, including mypy
make schema   # regenerate the protocol's JSON Schema
```

Tests read Seizu's plugin API from the commit in `SEIZU_REF`.
`SEIZU_SRC=../seizu make test` uses a local checkout.
