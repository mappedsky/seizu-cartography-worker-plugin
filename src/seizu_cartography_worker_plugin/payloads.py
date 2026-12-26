"""Workflow and activity payloads.

Standard library only: Temporal's workflow sandbox and the worker import this
module. The two can have different versions of it, and every payload is durable
history, so fields are only ever added, with defaults. Temporal ignores a field the receiver does not declare.
"""

from dataclasses import dataclass, field
from typing import Any

RUN_MODULE_ACTIVITY = "run_cartography_module"

# ``ApplicationError.type`` values the worker raises.
CONFIG_ERROR = "CartographyConfigError"
MODULE_FAILED = "CartographyModuleFailed"
VERSION_MISMATCH = "CartographyVersionMismatch"
# Raised by the workflow when no worker picks a run up.
WORKER_UNAVAILABLE = "CartographyWorkerUnavailable"

# CartographySyncResult.status values.
STATUS_COMPLETED = "completed"
STATUS_COMPLETED_WITH_ERRORS = "completed_with_errors"
STATUS_STOPPED_ON_FAILURE = "stopped_on_failure"


@dataclass
class CartographyModuleRun:
    """One module run: a module name and its params."""

    module: str
    params: dict[str, Any] = field(default_factory=dict)
    config_error: str | None = None


@dataclass
class CartographyStage:
    """One sequential stage, with parallel runs except for hosts in an OCI query."""

    runs: list[CartographyModuleRun] = field(default_factory=list)
    oci_registry_query: bool = False


@dataclass
class CartographySyncInput:
    scheduled_query_id: str
    stages: list[CartographyStage] = field(default_factory=list)
    # The queue the cartography worker polls.
    activity_task_queue: str = "seizu-cartography"
    module_timeout_seconds: int = 3600
    # How long a module run may wait for an overlapping run of the same module
    # (from any pipeline or schedule) to finish before failing.
    module_wait_seconds: int = 3600
    heartbeat_timeout_seconds: int = 120
    retry_attempts: int = 2
    # When True, a failed module run skips all remaining stages.
    stop_on_failure: bool = False
    # The version of this package that built the input. The worker accepts its own and
    # the older ones it lists as compatible.
    plugin_version: str = ""
    # How long an attempt may wait for a worker to pick it up.
    queue_wait_seconds: int = 600


@dataclass
class CartographyModuleRunRequest:
    """Input of the ``cartography_module`` child workflow (one module run)."""

    module: str
    params: dict[str, Any] = field(default_factory=dict)
    timeout_seconds: int = 3600
    activity_task_queue: str = "seizu-cartography"
    heartbeat_timeout_seconds: int = 120
    retry_attempts: int = 2
    plugin_version: str = ""
    queue_wait_seconds: int = 600


@dataclass
class CartographyModuleActivityInput:
    module: str
    params: dict[str, Any] = field(default_factory=dict)
    # The worker stops the run itself after this long; the activity's
    # start-to-close timeout is set slightly above it.
    timeout_seconds: int = 3600
    plugin_version: str = ""


@dataclass
class CartographyModuleResult:
    module: str
    status: str  # completed | failed | skipped
    exit_code: int = 0
    duration_seconds: float = 0.0
    # The end of the run's output, or the failure text when there is none.
    output_tail: str = ""


@dataclass
class CartographyStageResult:
    results: list[CartographyModuleResult] = field(default_factory=list)


@dataclass
class CartographySyncResult:
    stages: list[CartographyStageResult] = field(default_factory=list)
    status: str = STATUS_COMPLETED
