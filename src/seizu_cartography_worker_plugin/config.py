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
    STRING,
    STRING_LIST,
    FlagSpec,
    validate_module_params,
)

_DISTRIBUTION = "seizu-cartography-worker-plugin"
_MAX_TIMEOUT_MINUTES = 24 * 60
_QUERY_HOST = "oci_registry_query_host"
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
    if "oci_registry" in item_schemas:
        item_schemas["oci_registry"] = []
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
            description="Skip later stages when a stage fails.",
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


def _parse_module_runs(
    action_config: dict[str, Any], *, defer_oci_errors: bool = False
) -> tuple[list[CartographyModuleRun], list[str]]:
    raw = action_config.get("module_runs")
    if not isinstance(raw, list) or not raw:
        return [], ["'module_runs' must be a non-empty list of module runs"]
    enabled = settings.enabled_modules()
    runs: list[CartographyModuleRun] = []
    errors: list[str] = []
    for index, value in enumerate(raw, start=1):
        try:
            run = ModuleRunConfig.model_validate(value)
        except ValidationError as exc:
            first = exc.errors()[0]
            location = ".".join(str(part) for part in first["loc"])
            error = f"module run {index}: {location + ': ' if location else ''}{first['msg']}"
            if defer_oci_errors and isinstance(value, dict) and value.get("module") == "oci_registry":
                runs.append(CartographyModuleRun(module="oci_registry", config_error=error))
            else:
                errors.append(error)
            continue
        run_errors = []
        if run.module not in enabled:
            run_errors.append(f"module '{run.module}' is not enabled (enabled: {enabled})")
        else:
            run_errors.extend(validate_module_params(run.module, run.params))
            if run.module == "oci_registry" and "oci_registry_repositories" in run.params:
                run_errors.append("connect an OCI repository query and remove oci_registry_repositories")
        if run_errors and defer_oci_errors and run.module == "oci_registry":
            runs.append(CartographyModuleRun(module=run.module, config_error="; ".join(run_errors)))
        else:
            errors.extend(f"module run {index}: {error}" for error in run_errors)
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


def _query_registry_runs(rows: list[dict[str, Any]]) -> list[CartographyModuleRun]:
    if not rows:
        return [
            CartographyModuleRun(
                module="oci_registry", config_error="OCI inventory needs a query input with at least one registry row"
            )
        ]
    repositories_by_host: dict[str, object] = {}
    malformed = False
    for row in rows:
        registry = row.get("registry")
        if not isinstance(registry, str) or not (host := registry.strip().lower().rstrip(".")):
            malformed = True
            continue
        # An ambiguous inventory must fail for an approved host. The worker
        # checks its allowlist first so rows for other hosts can still be skipped.
        repositories_by_host[host] = None if host in repositories_by_host else row.get("repositories")
    runs = [
        CartographyModuleRun(
            module="oci_registry",
            params={_QUERY_HOST: host, _QUERY_REPOSITORIES: repositories},
        )
        for host, repositories in repositories_by_host.items()
    ]
    if malformed:
        runs.append(
            CartographyModuleRun(
                module="oci_registry", config_error="Each registry query row needs a registry hostname"
            )
        )
    return runs


def build_input(context: WorkflowInputContext) -> CartographySyncInput:
    """Build the workflow input from a saved config.

    Raises ``WorkflowConfigError`` when it is no longer valid, for example after an operator
    narrowed CARTOGRAPHY_ENABLED_MODULES.
    """
    runs, errors = _parse_module_runs(context.action_config, defer_oci_errors=True)
    if errors:
        raise WorkflowConfigError("; ".join(errors))
    stages: list[CartographyStage] = []
    has_oci_query_stage = False
    for run in runs:
        if run.module == "oci_registry" and not run.config_error:
            if not has_oci_query_stage:
                stages.append(CartographyStage(runs=_query_registry_runs(context.rows), oci_registry_query=True))
                has_oci_query_stage = True
        else:
            stages.append(CartographyStage(runs=[run]))
    timeout_minutes = context.action_config.get("timeout_minutes")
    if isinstance(timeout_minutes, (int, float)) and not isinstance(timeout_minutes, bool) and timeout_minutes >= 1:
        timeout_seconds = int(timeout_minutes) * 60
    else:
        timeout_seconds = settings.module_timeout_seconds()
    return CartographySyncInput(
        scheduled_query_id=context.scheduled_query_id,
        stages=stages,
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
