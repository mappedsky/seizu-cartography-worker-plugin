"""Workflow and activity payloads.

Imported inside Temporal's workflow sandbox: standard-library dataclasses only.
``CartographyModuleActivityInput``, ``CartographyModuleResult`` and
``DescribeWorkerInput`` cross to the worker and are part of the
``seizu-cartography/1`` protocol. Every payload is also durable history, so
fields are only ever added, with defaults.
"""

from dataclasses import dataclass, field
from typing import Any

PROTOCOL = "seizu-cartography/1"

RUN_MODULE_ACTIVITY = "run_cartography_module"
DESCRIBE_WORKER_ACTIVITY = "describe_cartography_worker"

# ``ApplicationError.type`` values the worker raises.
CONFIG_ERROR = "CartographyConfigError"
MODULE_FAILED = "CartographyModuleFailed"

# CartographySyncResult.status values.
STATUS_COMPLETED = "completed"
STATUS_COMPLETED_WITH_ERRORS = "completed_with_errors"
STATUS_STOPPED_ON_FAILURE = "stopped_on_failure"


@dataclass
class CartographyModuleRun:
    """One module run: a module name and its params."""

    module: str
    params: dict[str, Any] = field(default_factory=dict)


@dataclass
class CartographyStage:
    """Module runs executed in parallel; stages themselves run sequentially."""

    runs: list[CartographyModuleRun] = field(default_factory=list)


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


@dataclass
class CartographyModuleRunRequest:
    """Input of the ``cartography_module`` child workflow (one module run)."""

    module: str
    params: dict[str, Any] = field(default_factory=dict)
    timeout_seconds: int = 3600
    activity_task_queue: str = "seizu-cartography"
    heartbeat_timeout_seconds: int = 120
    retry_attempts: int = 2


@dataclass
class CartographyModuleActivityInput:
    module: str
    params: dict[str, Any] = field(default_factory=dict)
    # The worker stops the run itself after this long; the activity's
    # start-to-close timeout is set slightly above it.
    timeout_seconds: int = 3600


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


@dataclass
class DescribeWorkerInput:
    # The protocol versions the caller understands.
    protocols: list[str] = field(default_factory=lambda: [PROTOCOL])


@dataclass
class DescribeWorkerRequest:
    """Input of the ``cartography_describe_worker`` workflow."""

    activity_task_queue: str = "seizu-cartography"
