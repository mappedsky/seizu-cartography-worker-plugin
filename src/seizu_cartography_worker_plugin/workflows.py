"""Cartography sync pipeline workflows.

Deterministic orchestration only: stages run sequentially. Module runs within
a stage run in parallel unless they inventory hosts from an OCI query.
Each module run is a ``cartography_module`` child
workflow whose fixed workflow ID (``seizu-cartography-module:{module}``) is
the per-module mutex. Temporal allows one open workflow per ID, so overlapping
runs of one module (across stages, schedules and worker replicas) serialize on
it, and a crashed run releases it the moment Temporal closes the workflow. The
child executes the run_cartography_module activity on the cartography worker's
own task queue.

A failed module run records a failed result; by default later stages still
execute, unless the pipeline was configured with stop_on_failure. A worker that is
missing, or has another version of this package, would fail every later run too, so
the sync itself fails there, with that error.

Workflow type names, the mutex ID and activity names are durable: changing one
strands running syncs and lets old and new runs of a module overlap.
"""

import asyncio
from datetime import timedelta
from typing import Any

from temporalio import workflow
from temporalio.common import RetryPolicy, WorkflowIDReusePolicy
from temporalio.exceptions import (
    ActivityError,
    ApplicationError,
    TimeoutType,
    WorkflowAlreadyStartedError,
)
from temporalio.exceptions import TimeoutError as TemporalTimeoutError

with workflow.unsafe.imports_passed_through():
    from seizu_cartography_worker_plugin.payloads import (
        CONFIG_ERROR,
        RUN_MODULE_ACTIVITY,
        STATUS_COMPLETED,
        STATUS_COMPLETED_WITH_ERRORS,
        STATUS_STOPPED_ON_FAILURE,
        VERSION_MISMATCH,
        WORKER_UNAVAILABLE,
        CartographyModuleActivityInput,
        CartographyModuleResult,
        CartographyModuleRun,
        CartographyModuleRunRequest,
        CartographyStage,
        CartographyStageResult,
        CartographySyncInput,
        CartographySyncResult,
    )

MODULE_MUTEX_ID_PREFIX = "seizu-cartography-module:"
# How often a pipeline retries starting a module run that is blocked by an
# overlapping run of the same module.
_MODULE_WAIT_POLL_SECONDS = 30
# Failures of the worker rather than of a module.
_WORKER_FAILURES = frozenset({VERSION_MISMATCH, WORKER_UNAVAILABLE})


@workflow.defn(name="cartography_module")
class CartographyModuleWorkflow:
    """One cartography module run; its fixed workflow ID is the mutex."""

    @workflow.run
    async def run(self, request: CartographyModuleRunRequest) -> CartographyModuleResult:
        try:
            result: CartographyModuleResult = await workflow.execute_activity(
                RUN_MODULE_ACTIVITY,  # by name: registered on the cartography worker
                CartographyModuleActivityInput(
                    module=request.module,
                    params=request.params,
                    timeout_seconds=request.timeout_seconds,
                    plugin_version=request.plugin_version,
                ),
                result_type=CartographyModuleResult,
                task_queue=request.activity_task_queue,
                # Bounds the wait for a worker on every attempt. Without it a missing
                # worker leaves this workflow open, holding the module's mutex.
                schedule_to_start_timeout=timedelta(seconds=request.queue_wait_seconds),
                # Slightly above the activity's own subprocess watchdog so the
                # in-activity timeout (with its output excerpt) wins.
                start_to_close_timeout=timedelta(seconds=request.timeout_seconds + 60),
                heartbeat_timeout=timedelta(seconds=request.heartbeat_timeout_seconds),
                retry_policy=RetryPolicy(
                    maximum_attempts=max(1, request.retry_attempts),
                    non_retryable_error_types=[CONFIG_ERROR, VERSION_MISMATCH],
                ),
            )
        except ActivityError as exc:
            if isinstance(exc.cause, TemporalTimeoutError) and exc.cause.type == TimeoutType.SCHEDULE_TO_START:
                raise ApplicationError(
                    f"no cartography worker picked up module '{request.module}' from task queue"
                    f" '{request.activity_task_queue}' within {request.queue_wait_seconds}s. Check that the"
                    " worker is running, and that its CARTOGRAPHY_TASK_QUEUE and TEMPORAL_NAMESPACE are Seizu's",
                    type=WORKER_UNAVAILABLE,
                    non_retryable=True,
                ) from None
            raise
        return result


@workflow.defn(name="cartography_sync")
class CartographySyncWorkflow:
    @workflow.run
    async def run(self, sync_input: CartographySyncInput) -> CartographySyncResult:
        stage_results: list[CartographyStageResult] = []
        had_failure = False
        stopped = False
        for stage_number, stage in enumerate(sync_input.stages, start=1):
            modules = [run.module for run in stage.runs]
            if stopped:
                workflow.logger.info(
                    "Skipping stage %d/%d (%s): earlier stage failed", stage_number, len(sync_input.stages), modules
                )
                stage_results.append(self._skipped_stage(stage))
                continue
            workflow.logger.info("Starting stage %d/%d: %s", stage_number, len(sync_input.stages), modules)
            settled = await self._run_stage(sync_input, stage)
            results: list[CartographyModuleResult] = []
            worker_failure: ApplicationError | None = None
            for run, outcome in zip(stage.runs, settled, strict=True):
                if isinstance(outcome, BaseException):
                    failure = self._failure_text(outcome)
                    workflow.logger.error("Cartography module %s failed: %s", run.module, failure)
                    had_failure = True
                    if worker_error := self._worker_failure(outcome):
                        worker_failure = worker_error
                    results.append(CartographyModuleResult(module=run.module, status="failed", output_tail=failure))
                else:
                    if outcome.status == "failed":
                        had_failure = True
                    results.append(outcome)
            if stage.oci_registry_query and results and all(result.status == "skipped" for result in results):
                had_failure = True
                message = "None of the OCI registry hosts returned by the query are on the worker allowlist"
                workflow.logger.error(message)
                results.append(CartographyModuleResult(module="oci_registry", status="failed", output_tail=message))
            workflow.logger.info(
                "Finished stage %d/%d: %s",
                stage_number,
                len(sync_input.stages),
                [(r.module, r.status) for r in results],
            )
            if worker_failure is not None:
                raise ApplicationError(worker_failure.message, type=worker_failure.type, non_retryable=True)
            stage_results.append(CartographyStageResult(results=results))
            if had_failure and sync_input.stop_on_failure:
                stopped = True

        if stopped:
            status = STATUS_STOPPED_ON_FAILURE
        elif had_failure:
            status = STATUS_COMPLETED_WITH_ERRORS
        else:
            status = STATUS_COMPLETED
        return CartographySyncResult(stages=stage_results, status=status)

    @staticmethod
    def _root_cause(exc: BaseException) -> BaseException:
        # Child workflow / activity errors carry generic messages; the
        # ApplicationError with the output excerpt is the root cause.
        while exc.__cause__ is not None:
            exc = exc.__cause__
        return exc

    @classmethod
    def _failure_text(cls, exc: BaseException) -> str:
        return str(cls._root_cause(exc))

    @classmethod
    def _worker_failure(cls, exc: BaseException) -> ApplicationError | None:
        root = cls._root_cause(exc)
        if isinstance(root, ApplicationError) and root.type in _WORKER_FAILURES:
            return root
        return None

    @staticmethod
    def _skipped_stage(stage: CartographyStage) -> CartographyStageResult:
        return CartographyStageResult(
            results=[
                CartographyModuleResult(
                    module=run.module, status="skipped", output_tail="skipped: earlier stage failed"
                )
                for run in stage.runs
            ]
        )

    async def _run_stage(
        self, sync_input: CartographySyncInput, stage: CartographyStage
    ) -> list[CartographyModuleResult | BaseException]:
        async def run_module(run: CartographyModuleRun) -> CartographyModuleResult:
            if run.config_error:
                return CartographyModuleResult(module=run.module, status="failed", output_tail=run.config_error)
            return await self._run_module(sync_input, run.module, run.params)

        if not stage.oci_registry_query:
            return await asyncio.gather(*(run_module(run) for run in stage.runs), return_exceptions=True)

        results: list[CartographyModuleResult | BaseException] = []
        for run in stage.runs:
            (result,) = await asyncio.gather(run_module(run), return_exceptions=True)
            if isinstance(result, BaseException) and (failure := self._worker_failure(result)):
                # Existing histories may already have started the next host.
                if workflow.patched("oci-registry-stop-on-worker-failure"):
                    workflow.logger.error("Cartography module %s failed: %s", run.module, failure)
                    raise ApplicationError(failure.message, type=failure.type, non_retryable=True) from None
            results.append(result)
        return results

    @staticmethod
    async def _run_module(
        sync_input: CartographySyncInput, module: str, params: dict[str, Any]
    ) -> CartographyModuleResult:
        request = CartographyModuleRunRequest(
            module=module,
            params=params,
            timeout_seconds=sync_input.module_timeout_seconds,
            activity_task_queue=sync_input.activity_task_queue,
            heartbeat_timeout_seconds=sync_input.heartbeat_timeout_seconds,
            retry_attempts=sync_input.retry_attempts,
            plugin_version=sync_input.plugin_version,
            queue_wait_seconds=sync_input.queue_wait_seconds,
        )
        waited = 0
        while True:
            try:
                handle = await workflow.start_child_workflow(
                    CartographyModuleWorkflow.run,
                    request,
                    id=f"{MODULE_MUTEX_ID_PREFIX}{module}",
                    id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE,
                )
                break
            except WorkflowAlreadyStartedError:
                # An overlapping run of this module holds the mutex; wait for
                # it (bounded) rather than racing it on update tags.
                workflow.logger.info(
                    "Module %s blocked by an overlapping run; waited %ss of %ss",
                    module,
                    waited,
                    sync_input.module_wait_seconds,
                )
                if waited >= sync_input.module_wait_seconds:
                    raise ApplicationError(
                        f"another run of cartography module '{module}' was still in progress after waiting {waited}s",
                        type="CartographyModuleBusy",
                    ) from None
                await workflow.sleep(_MODULE_WAIT_POLL_SECONDS)
                waited += _MODULE_WAIT_POLL_SECONDS
        return await handle
