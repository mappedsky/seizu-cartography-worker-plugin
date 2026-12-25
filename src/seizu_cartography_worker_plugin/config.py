"""The ``cartography_sync`` activity's configuration.

The config is an ordered ``module_runs`` list, each entry a module and its
params. Runs execute one at a time, in order; parallelism comes from placing
several cartography activities in one workflow stage. ``create-indexes`` and
``analysis`` are ordinary modules the user places.

Fields and checks come from the registry shipped in this package, so editing a
workflow never needs the worker. The worker checks every run again.
"""

import importlib.metadata
import json
from typing import Any

from pydantic import BaseModel, Field, ValidationError
from reporting.workflow_plugins import ActionConfigFieldDef, WorkflowConfigError, WorkflowInputContext

from seizu_cartography_worker_plugin import settings
from seizu_cartography_worker_plugin.payloads import CartographyModuleRun, CartographyStage, CartographySyncInput
from seizu_cartography_worker_plugin.registry import (
    BOOLEAN,
    CARTOGRAPHY_VERSION,
    ENUM,
    MODULE_REGISTRY,
    NUMBER,
    OCI_REGISTRY_ID,
    STRING,
    STRING_LIST,
    FlagSpec,
    validate_module_params,
)

_DISTRIBUTION = "seizu-cartography-worker-plugin"
_MAX_TIMEOUT_MINUTES = 24 * 60
_QUERY_REPOSITORIES = "oci_registry_query_repositories"
_FIELD_TYPES = {
    BOOLEAN: "boolean",
    NUMBER: "number",
    STRING: "string",
    ENUM: "select",
    STRING_LIST: "string_list",
}


class ModuleRunConfig(BaseModel):
    module: str
    params: dict[str, Any] = Field(default_factory=dict)


def _param_field(flag: FlagSpec) -> ActionConfigFieldDef:
    return ActionConfigFieldDef.model_validate(
        {
            "name": flag.name,
            "label": flag.name.replace("_", " ").capitalize(),
            "type": _FIELD_TYPES[flag.type],
            "required": False,
            "description": flag.description or None,
            "default": flag.default,
            "options": list(flag.choices) if flag.type in (ENUM, STRING_LIST) else None,
            "minimum": flag.min_value,
            "maximum": flag.max_value,
        }
    )


def config_fields() -> list[ActionConfigFieldDef]:
    modules = settings.enabled_modules()
    item_schemas = {name: [_param_field(flag) for flag in MODULE_REGISTRY[name].flags] for name in modules}
    if "oci_registry" in item_schemas and (registries := settings.oci_registry_ids()):
        query_registries = settings.oci_query_registry_ids()
        description = "Inventory the repositories configured for this registry."
        if query_registries:
            description = (
                "Connect a repository query to the activity's input for these registries: "
                + ", ".join(query_registries)
                + "."
            )
        item_schemas["oci_registry"] = [
            ActionConfigFieldDef(
                name=OCI_REGISTRY_ID,
                label="Registry",
                type="select",
                required=True,
                options=registries,
                description=description,
            ),
        ]
    return [
        ActionConfigFieldDef(
            name="module_runs",
            label="Intel modules",
            type="module_runs",
            required=True,
            description=(
                f"Ordered module runs of cartography {CARTOGRAPHY_VERSION}, executed"
                " sequentially. Place create-indexes before ingestion modules and"
                " analysis after them."
            ),
            options=modules,
            item_schemas=item_schemas,
        ),
        ActionConfigFieldDef(
            name="stop_on_failure",
            label="Stop on failure",
            type="boolean",
            required=False,
            default=False,
            description="Stop before the next module run if one fails.",
        ),
        ActionConfigFieldDef(
            name="timeout_minutes",
            label="Per-module timeout (minutes)",
            type="number",
            required=False,
            default=max(1, settings.module_timeout_seconds() // 60),
            description="Maximum runtime for each module run.",
        ),
    ]


def _parse_module_runs(action_config: dict[str, Any]) -> tuple[list[CartographyModuleRun], list[str]]:
    raw = action_config.get("module_runs")
    if not isinstance(raw, list) or not raw:
        return [], ["'module_runs' must be a non-empty list of module runs"]
    enabled = settings.enabled_modules()
    registries = settings.oci_registry_ids()
    runs: list[CartographyModuleRun] = []
    errors: list[str] = []
    for index, value in enumerate(raw, start=1):
        try:
            run = ModuleRunConfig.model_validate(value)
        except ValidationError as exc:
            first = exc.errors()[0]
            location = ".".join(str(part) for part in first["loc"])
            errors.append(f"module run {index}: {location + ': ' if location else ''}{first['msg']}")
            continue
        if run.module not in enabled:
            errors.append(f"module run {index}: module '{run.module}' is not enabled (enabled: {enabled})")
            continue
        errors.extend(f"module run {index}: {error}" for error in validate_module_params(run.module, run.params))
        if run.module == "oci_registry":
            registry = run.params.get(OCI_REGISTRY_ID)
            if (registries or OCI_REGISTRY_ID in run.params) and registry not in registries:
                errors.append(f"module run {index}: choose a configured OCI registry")
        runs.append(CartographyModuleRun(module=run.module, params=dict(run.params)))
    return runs, errors


def validate_config(action_config: dict[str, Any]) -> str | None:
    """Why a submitted config cannot be saved, or None."""
    _, errors = _parse_module_runs(action_config)
    if errors:
        return "; ".join(errors)
    timeout_minutes = action_config.get("timeout_minutes")
    if timeout_minutes is not None:
        if not isinstance(timeout_minutes, (int, float)) or isinstance(timeout_minutes, bool):
            return "'timeout_minutes' must be a number"
        if not 1 <= timeout_minutes <= _MAX_TIMEOUT_MINUTES:
            return f"'timeout_minutes' must be between 1 and {_MAX_TIMEOUT_MINUTES}"
    return None


def _query_repositories(rows: list[dict[str, Any]], registry: str) -> list[str]:
    matching = [row.get("repositories") for row in rows if row.get("registry") == registry]
    if len(matching) != 1:
        raise WorkflowConfigError(f"OCI registry '{registry}' needs one query input row for its registry ID")
    repositories = matching[0]
    if (
        not isinstance(repositories, list)
        or not repositories
        or any(not isinstance(name, str) or not name for name in repositories)
    ):
        raise WorkflowConfigError(f"OCI registry '{registry}' needs a non-empty repositories list in its query row")
    return sorted(set(repositories))


def build_input(context: WorkflowInputContext) -> CartographySyncInput:
    """Build the workflow input from a saved config.

    Raises ``WorkflowConfigError`` when it is no longer valid, for example after an operator
    narrowed CARTOGRAPHY_ENABLED_MODULES.
    """
    runs, errors = _parse_module_runs(context.action_config)
    if errors:
        raise WorkflowConfigError("; ".join(errors))
    query_registries = settings.oci_query_registry_ids()
    for run in runs:
        registry = run.params.get(OCI_REGISTRY_ID)
        if run.module == "oci_registry" and isinstance(registry, str) and registry in query_registries:
            run.params[_QUERY_REPOSITORIES] = _query_repositories(context.rows, registry)
    timeout_minutes = context.action_config.get("timeout_minutes")
    if isinstance(timeout_minutes, (int, float)) and not isinstance(timeout_minutes, bool) and timeout_minutes >= 1:
        timeout_seconds = int(timeout_minutes) * 60
    else:
        timeout_seconds = settings.module_timeout_seconds()
    return CartographySyncInput(
        scheduled_query_id=context.scheduled_query_id,
        # One run per stage: sequential, and never two runs of one module
        # waiting on each other within a sync.
        stages=[CartographyStage(runs=[run]) for run in runs],
        activity_task_queue=settings.task_queue(),
        module_timeout_seconds=timeout_seconds,
        module_wait_seconds=settings.module_wait_seconds(),
        queue_wait_seconds=settings.queue_wait_seconds(),
        retry_attempts=settings.retry_attempts(),
        stop_on_failure=context.action_config.get("stop_on_failure") is True,
        plugin_version=importlib.metadata.version(_DISTRIBUTION),
    )


def _without_default_addresses(run: Any) -> Any:
    params = run.get("params") if isinstance(run, dict) else None
    spec = MODULE_REGISTRY.get(str(run.get("module"))) if isinstance(run, dict) else None
    if spec is None or not isinstance(params, dict):
        return run
    defaults = {address.name: address.default for address in spec.addresses if address.default is not None}
    kept = {name: value for name, value in params.items() if name not in defaults or value != defaults[name]}
    return {**run, "params": kept}


def migrate_parameters(parameters: dict[str, Any]) -> dict[str, Any]:
    """Convert a superseded cartography config (modules/pipeline) to module_runs.

    Materializes the previously-implicit create-indexes (first) and analysis
    (last) runs so migrated schedules keep their behavior. A pipeline's
    within-stage parallelism is conservatively flattened to sequential order —
    parallelism now belongs to top-level workflow stages. Unparseable configs
    are returned untouched; validation and dispatch report them clearly.

    Service addresses were params once, and the form saved their defaults. A
    default is dropped; any other is left for validation to refuse, since the
    worker would otherwise send the credentials somewhere else.
    """
    if "module_runs" in parameters:
        stored = parameters["module_runs"]
        if not isinstance(stored, list):
            return parameters
        return {**parameters, "module_runs": [_without_default_addresses(run) for run in stored]}
    modules = parameters.get("modules")
    pipeline = parameters.get("pipeline")
    runs: list[dict[str, Any]] | None = None
    if isinstance(modules, list) and modules and all(isinstance(module, str) for module in modules):
        runs = [{"module": module, "params": {}} for module in modules]
    elif isinstance(pipeline, str) and pipeline.strip():
        try:
            runs = [
                {"module": run["module"], "params": dict(run.get("params") or {})}
                for stage in json.loads(pipeline)["stages"]
                for run in stage["runs"]
            ]
        except (json.JSONDecodeError, TypeError, KeyError):
            runs = None
    if runs is None:
        return parameters
    migrated = {key: value for key, value in parameters.items() if key not in ("modules", "pipeline")}
    migrated["module_runs"] = [
        {"module": "create-indexes", "params": {}},
        *(_without_default_addresses(run) for run in runs),
        {"module": "analysis", "params": {}},
    ]
    return migrated
