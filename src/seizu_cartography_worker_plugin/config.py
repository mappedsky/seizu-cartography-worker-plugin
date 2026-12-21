"""The ``cartography_sync`` activity's configuration.

The config is an ordered ``module_runs`` list, each entry a module and its
params. Runs execute one at a time, in order; parallelism comes from placing
several cartography activities in one workflow stage. ``create-indexes`` and
``analysis`` are ordinary modules the user places.

Checks here are for the person editing the workflow. The worker validates every
run again, against its own registry, and is the only place that has to.
"""

import json
import re
from typing import Any

from pydantic import BaseModel, Field, ValidationError
from reporting.workflow_plugins import ActionConfigFieldDef, WorkflowInputContext

from seizu_cartography_worker_plugin import catalog, settings
from seizu_cartography_worker_plugin.description import (
    BOOLEAN,
    ENUM,
    NUMBER,
    STRING,
    STRING_LIST,
    ModuleDescription,
    ParamDescription,
)
from seizu_cartography_worker_plugin.payloads import CartographyModuleRun, CartographyStage, CartographySyncInput

_MAX_TIMEOUT_MINUTES = 24 * 60
_FIELD_TYPES = {BOOLEAN: "boolean", NUMBER: "number", ENUM: "select", STRING_LIST: "string_list"}


class ModuleRunConfig(BaseModel):
    module: str
    params: dict[str, Any] = Field(default_factory=dict)


def _param_field(param: ParamDescription) -> ActionConfigFieldDef:
    return ActionConfigFieldDef.model_validate(
        {
            "name": param.name,
            "label": param.name.replace("_", " ").capitalize(),
            "type": _FIELD_TYPES.get(param.type, "string"),
            "required": False,
            "description": param.description or None,
            "default": param.default,
            "options": param.choices if param.type in (ENUM, STRING_LIST) else None,
            "minimum": param.minimum,
            "maximum": param.maximum,
        }
    )


def config_fields() -> list[ActionConfigFieldDef]:
    description = catalog.current()
    modules = sorted(description.modules, key=lambda module: module.name) if description is not None else []
    return [
        ActionConfigFieldDef(
            name="module_runs",
            label="Intel modules",
            type="module_runs",
            required=True,
            description=(
                "Ordered module runs, executed sequentially. Place create-indexes"
                " before ingestion modules and analysis after them."
                if description is not None
                else f"No modules to choose from. {catalog.problem()}"
            ),
            options=[module.name for module in modules],
            item_schemas={module.name: [_param_field(param) for param in module.params] for module in modules},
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
        runs.append(CartographyModuleRun(module=run.module, params=dict(run.params)))
    return runs, errors


def _matches(pattern: str | None, value: str) -> bool:
    if pattern is None:
        return True
    try:
        return re.fullmatch(pattern, value) is not None
    except re.error:
        # Not ours to judge; the worker checks the value again.
        return True


def _value_error(param: ParamDescription, value: object, value_pattern: str | None) -> str | None:
    if param.type == BOOLEAN:
        return None if isinstance(value, bool) else f"param '{param.name}' must be a boolean"
    if param.type == NUMBER:
        if isinstance(value, bool) or not isinstance(value, int):
            return f"param '{param.name}' must be an integer"
        if param.minimum is not None and value < param.minimum:
            return f"param '{param.name}' must be >= {param.minimum}"
        if param.maximum is not None and value > param.maximum:
            return f"param '{param.name}' must be <= {param.maximum}"
        return None
    if param.type == STRING_LIST:
        if not isinstance(value, list) or not value or not all(isinstance(item, str) and item for item in value):
            return f"param '{param.name}' must be a non-empty list of strings"
        if not all(_matches(value_pattern, item) for item in value):
            return f"param '{param.name}' contains characters outside the allowed set"
        if param.choices and not set(value) <= set(param.choices):
            return f"param '{param.name}' values must be one of {sorted(param.choices)}"
        return None
    if param.type in (STRING, ENUM):
        if not isinstance(value, str) or not value:
            return f"param '{param.name}' must be a non-empty string"
        if not _matches(value_pattern, value):
            return f"param '{param.name}' contains characters outside the allowed set"
        if param.type == ENUM and value not in param.choices:
            return f"param '{param.name}' must be one of {sorted(param.choices)}"
        if not _matches(param.pattern, value):
            return f"param '{param.name}' does not match the allowed pattern"
    return None


def _run_errors(
    run: CartographyModuleRun, modules: dict[str, ModuleDescription], value_pattern: str | None
) -> list[str]:
    module = modules.get(run.module)
    if module is None:
        return [f"module '{run.module}' is not enabled (enabled: {sorted(modules)})"]
    params = {param.name: param for param in module.params}
    errors: list[str] = []
    for name, value in run.params.items():
        if name not in params:
            errors.append(f"module '{run.module}' does not allow param '{name}' (allowed: {sorted(params) or 'none'})")
        elif error := _value_error(params[name], value, value_pattern):
            errors.append(f"module '{run.module}': {error}")
    return errors


def validate_config(action_config: dict[str, Any]) -> str | None:
    """Check a submitted config against what the worker offers."""
    runs, errors = _parse_module_runs(action_config)
    if not errors:
        description = catalog.current()
        if description is None:
            return f"module runs cannot be checked. {catalog.problem()}"
        modules = {module.name: module for module in description.modules}
        errors = [
            f"module run {index}: {error}"
            for index, run in enumerate(runs, start=1)
            for error in _run_errors(run, modules, description.value_pattern)
        ]
    if errors:
        return "; ".join(errors)
    timeout_minutes = action_config.get("timeout_minutes")
    if timeout_minutes is not None:
        if not isinstance(timeout_minutes, (int, float)) or isinstance(timeout_minutes, bool):
            return "'timeout_minutes' must be a number"
        if not 1 <= timeout_minutes <= _MAX_TIMEOUT_MINUTES:
            return f"'timeout_minutes' must be between 1 and {_MAX_TIMEOUT_MINUTES}"
    return None


def build_input(context: WorkflowInputContext) -> CartographySyncInput:
    """Build the workflow input from a saved config.

    Checks its shape only. A scheduled run must not depend on this process
    having reached the worker, which rejects what it does not allow.
    """
    runs, errors = _parse_module_runs(context.action_config)
    if errors:
        raise ValueError("; ".join(errors))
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
        retry_attempts=settings.retry_attempts(),
        stop_on_failure=context.action_config.get("stop_on_failure") is True,
    )


def migrate_parameters(parameters: dict[str, Any]) -> dict[str, Any]:
    """Convert a superseded cartography config (modules/pipeline) to module_runs.

    Materializes the previously-implicit create-indexes (first) and analysis
    (last) runs so migrated schedules keep their behavior. A pipeline's
    within-stage parallelism is conservatively flattened to sequential order —
    parallelism now belongs to top-level workflow stages. Unparseable configs
    are returned untouched; validation and dispatch report them clearly.
    """
    if "module_runs" in parameters:
        return parameters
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
        *runs,
        {"module": "analysis", "params": {}},
    ]
    return migrated
