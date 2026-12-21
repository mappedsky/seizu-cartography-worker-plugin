"""The last description received from the cartography worker.

One copy per process. The editor's fields and save-time checks read it
synchronously; ``refresh``, which Seizu runs in the background, replaces it. A
failed refresh keeps the previous copy: a worker that is restarting has not
stopped supporting its modules.
"""

import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError
from temporalio.api.enums.v1 import TaskQueueType
from temporalio.api.taskqueue.v1 import TaskQueue
from temporalio.api.workflowservice.v1 import DescribeTaskQueueRequest
from temporalio.client import Client, WorkflowExecutionStatus, WorkflowFailureError
from temporalio.common import WorkflowIDConflictPolicy, WorkflowIDReusePolicy
from temporalio.exceptions import ApplicationError
from temporalio.service import RPCError, RPCStatusCode

from seizu_cartography_worker_plugin import settings
from seizu_cartography_worker_plugin.description import WorkerDescription
from seizu_cartography_worker_plugin.payloads import PROTOCOL, DescribeWorkerRequest

if TYPE_CHECKING:
    from reporting.workflow_plugins import WorkflowPluginHost

logger = logging.getLogger(__name__)

# How often each process asks for a description it already has.
REFRESH_SECONDS = 120
# A description another process received this recently is reused, so replicas
# share one workflow run instead of each starting their own.
_SHARED_RESULT_SECONDS = 100
_DESCRIBE_TIMEOUT = timedelta(seconds=60)
_WORKER_IMAGE = "ghcr.io/mappedsky/seizu-cartography-worker"


@dataclass
class _State:
    description: WorkerDescription | None = None
    problem: str | None = None
    refreshed_at: float | None = None


_state = _State()


def current() -> WorkerDescription | None:
    return _state.description


def problem() -> str:
    """Why there is no description, for the user configuring a sync."""
    return _state.problem or "The cartography worker has not been contacted yet; try again in a minute."


def set_description(description: WorkerDescription) -> None:
    previous = _state.description
    _state.description = description
    _state.problem = None
    _state.refreshed_at = time.monotonic()
    if previous is None or (previous.worker_version, previous.cartography_version) != (
        description.worker_version,
        description.cartography_version,
    ):
        logger.info(
            "Cartography worker %s offers %d modules of cartography %s",
            description.worker_version,
            len(description.modules),
            description.cartography_version,
        )


def reset() -> None:
    """Forget everything, for tests."""
    global _state
    _state = _State()


def _set_problem(message: str) -> None:
    if message != _state.problem:
        logger.info("%s", message)
    _state.problem = message


async def refresh(host: "WorkflowPluginHost") -> None:
    """Fetch the worker's description, unless this process has a recent one."""
    if _state.refreshed_at is not None and time.monotonic() - _state.refreshed_at < REFRESH_SECONDS:
        return
    client = await host.temporal_client()
    queue = settings.task_queue()
    if not await _worker_is_polling(client, queue):
        # Ordinary, not an error: Seizu may be deployed without cartography.
        _set_problem(f"No cartography worker is polling task queue '{queue}'.")
        return
    try:
        raw = await _describe(client, host.task_queue, queue)
    except WorkflowFailureError as exc:
        _set_problem(_failure_text(exc, queue))
        return
    protocol = raw.get("protocol")
    if protocol != PROTOCOL:
        _set_problem(
            f"The cartography worker on task queue '{queue}' speaks {protocol!r}, not {PROTOCOL!r}."
            " Install matching versions of the worker and seizu-cartography-worker-plugin."
        )
        return
    try:
        set_description(WorkerDescription.model_validate(raw))
    except ValidationError as exc:
        _set_problem(f"The cartography worker on task queue '{queue}' sent an invalid description: {exc}")


async def _worker_is_polling(client: Client, queue: str) -> bool:
    response = await client.workflow_service.describe_task_queue(
        DescribeTaskQueueRequest(
            namespace=client.namespace,
            task_queue=TaskQueue(name=queue),
            task_queue_type=TaskQueueType.TASK_QUEUE_TYPE_ACTIVITY,
        )
    )
    return bool(response.pollers)


async def _describe(client: Client, seizu_queue: str, queue: str) -> dict[str, Any]:
    workflow_id = f"seizu-cartography-describe:{queue}"
    latest = client.get_workflow_handle(workflow_id, result_type=dict[str, Any])
    try:
        execution = await latest.describe()
    except RPCError as exc:
        if exc.status != RPCStatusCode.NOT_FOUND:
            raise
    else:
        if (
            execution.status == WorkflowExecutionStatus.COMPLETED
            and execution.close_time is not None
            and datetime.now(UTC) - execution.close_time < timedelta(seconds=_SHARED_RESULT_SECONDS)
        ):
            shared: dict[str, Any] = await latest.result()
            return shared
    result: dict[str, Any] = await client.execute_workflow(
        "cartography_describe_worker",
        DescribeWorkerRequest(activity_task_queue=queue),
        result_type=dict[str, Any],
        id=workflow_id,
        task_queue=seizu_queue,
        id_conflict_policy=WorkflowIDConflictPolicy.USE_EXISTING,
        id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE,
        execution_timeout=_DESCRIBE_TIMEOUT,
    )
    return result


def _failure_text(exc: WorkflowFailureError, queue: str) -> str:
    cause: BaseException = exc
    while cause.__cause__ is not None:
        cause = cause.__cause__
    if isinstance(cause, ApplicationError) and cause.type == "NotFoundError":
        # What Temporal reports for an activity the worker does not register.
        return (
            f"The worker on task queue '{queue}' does not support {PROTOCOL}."
            f" Run {_WORKER_IMAGE} instead of Seizu's former cartography image."
        )
    return f"The cartography worker on task queue '{queue}' could not describe its modules: {cause}"
