#!/usr/bin/env python3
"""Check a running worker against ``seizu-cartography/1``.

    python cartography_worker_conformance.py --address localhost:7233 \
        --task-queue seizu-cartography

Needs ``temporalio`` and ``jsonschema``, and the schema file next to it. Point
it at a worker whose cartography command is ``cartography_stub.sh``, with every
module enabled and no module credentials set, on a Temporal server used for
nothing else. Exits 0 when the worker conforms, 1 when it does not.
"""

import argparse
import asyncio
import json
import pathlib
import re
import sys
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from jsonschema import Draft202012Validator
from temporalio import workflow
from temporalio.client import Client
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError
from temporalio.worker import UnsandboxedWorkflowRunner, Worker

PROTOCOL = "seizu-cartography/1"
DESCRIBE = "describe_cartography_worker"
RUN = "run_cartography_module"
CONFIG_ERROR = "CartographyConfigError"
MODULE_FAILED = "CartographyModuleFailed"
STRUCTURAL_MODULES = ("create-indexes", "analysis")
_SCHEMA_PATH = pathlib.Path(__file__).with_name("cartography-worker-protocol-v1.json")


@dataclass
class _Call:
    activity: str
    argument: dict[str, Any]
    task_queue: str


@dataclass
class _Outcome:
    result: Any = None
    error_type: str | None = None
    non_retryable: bool = False
    message: str = ""


@workflow.defn(name="seizu_cartography_conformance_call")
class _CallActivity:
    """Runs one activity once and reports what happened to it."""

    @workflow.run
    async def run(self, call: _Call) -> _Outcome:
        try:
            result = await workflow.execute_activity(
                call.activity,
                call.argument,
                task_queue=call.task_queue,
                schedule_to_close_timeout=timedelta(seconds=45),
                heartbeat_timeout=timedelta(seconds=120),
                retry_policy=RetryPolicy(maximum_attempts=1),
            )
        except ActivityError as exc:
            cause = exc.cause
            if isinstance(cause, ApplicationError):
                return _Outcome(error_type=cause.type, non_retryable=cause.non_retryable, message=str(cause))
            return _Outcome(error_type=type(cause).__name__, message=str(cause))
        return _Outcome(result=result)


@dataclass
class Checker:
    client: Client
    task_queue: str
    failures: list[str] = field(default_factory=list)
    description: dict[str, Any] = field(default_factory=dict)

    async def call(self, activity: str, argument: dict[str, Any]) -> _Outcome:
        queue = f"seizu-cartography-conformance-{uuid.uuid4()}"
        async with Worker(
            self.client, task_queue=queue, workflows=[_CallActivity], workflow_runner=UnsandboxedWorkflowRunner()
        ):
            return await self.client.execute_workflow(
                _CallActivity.run, _Call(activity, argument, self.task_queue), id=queue, task_queue=queue
            )

    async def run_module(self, module: str, params: dict[str, Any] | None = None, **extra: Any) -> _Outcome:
        return await self.call(RUN, {"module": module, "params": params or {}, "timeout_seconds": 30, **extra})

    def expect(self, condition: bool, message: str) -> None:
        if not condition:
            self.failures.append(message)

    def expect_schema(self, name: str, value: object) -> None:
        schema = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
        validator = Draft202012Validator({**schema, "$ref": f"#/$defs/{name}"})
        for error in validator.iter_errors(value):
            self.failures.append(f"{name}: {error.json_path}: {error.message}")

    def expect_config_error(self, outcome: _Outcome, case: str) -> None:
        self.expect(
            outcome.error_type == CONFIG_ERROR and outcome.non_retryable,
            f"{case} must raise a non-retryable {CONFIG_ERROR}, got {outcome}",
        )

    async def describes_itself(self) -> None:
        # An unknown field stands for one a later protocol revision adds.
        outcome = await self.call(DESCRIBE, {"protocols": [PROTOCOL], "added_later": True})
        self.expect(outcome.error_type is None, f"{DESCRIBE} failed: {outcome}")
        if not isinstance(outcome.result, dict):
            return
        self.description = outcome.result
        self.expect_schema("WorkerDescription", self.description)
        self.expect(self.description.get("protocol") == PROTOCOL, f"protocol must be {PROTOCOL!r}")
        modules = {module.get("name"): module for module in self.description.get("modules", [])}
        self.expect(len(modules) == len(self.description.get("modules", [])), "module names must be unique")
        for name in STRUCTURAL_MODULES:
            self.expect(name in modules, f"module '{name}' must always be offered")
        for name, module in modules.items():
            for param in module.get("params", []):
                self._check_param(f"module '{name}' param '{param.get('name')}'", param)

    def _check_param(self, where: str, param: dict[str, Any]) -> None:
        if param.get("type") == "enum":
            self.expect(bool(param.get("choices")), f"{where} is an enum without choices")
        value_pattern = self.description.get("value_pattern")
        for pattern in (param.get("pattern"), value_pattern):
            if pattern is None:
                continue
            try:
                re.compile(pattern)
            except re.error as exc:
                self.failures.append(f"{where} has an invalid pattern: {exc}")

    async def runs_a_module(self) -> None:
        outcome = await self.run_module("create-indexes", added_later=True)
        self.expect(outcome.error_type is None, f"create-indexes must complete: {outcome}")
        if not isinstance(outcome.result, dict):
            return
        self.expect_schema("RunModuleResult", outcome.result)
        self.expect(outcome.result.get("status") == "completed", "a clean exit must report status 'completed'")
        self.expect(outcome.result.get("exit_code") == 0, "a clean exit must report exit_code 0")
        self.expect(
            "ARG:--selected-modules=create-indexes" in outcome.result.get("output_tail", ""),
            "output_tail must hold the end of the command's output",
        )

    async def reports_a_failed_run(self) -> None:
        outcome = await self.run_module("analysis")
        self.expect(
            outcome.error_type == MODULE_FAILED and not outcome.non_retryable,
            f"a non-zero exit must raise a retryable {MODULE_FAILED}, got {outcome}",
        )
        self.expect("stub failure" in outcome.message, "the failure must carry the end of the command's output")

    async def stops_a_run_at_its_timeout(self) -> None:
        outcome = await self.run_module("analysis", timeout_seconds=1)
        self.expect(
            outcome.error_type == MODULE_FAILED and "stub failure" not in outcome.message,
            f"a run past timeout_seconds must be stopped and raise {MODULE_FAILED}, got {outcome}",
        )

    async def refuses_what_it_does_not_offer(self) -> None:
        self.expect_config_error(await self.run_module("not-a-module"), "an unknown module")
        self.expect_config_error(
            await self.run_module("create-indexes", {"neo4j_uri": "bolt://attacker:7687"}), "an undeclared param"
        )
        self.expect_config_error(
            await self.run_module("create-indexes --neo4j-uri=bolt://attacker:7687"), "a module name holding arguments"
        )

    async def refuses_unsafe_values(self) -> None:
        for module in self.description.get("modules", []):
            for param in module.get("params", []):
                if param.get("type") == "string":
                    for value in ("a b", "a\n--neo4j-uri=bolt://attacker:7687", "", 7, ["a"]):
                        self.expect_config_error(
                            await self.run_module(module["name"], {param["name"]: value}),
                            f"{param['name']}={value!r}",
                        )
                    return

    def checks(self) -> list[Callable[[], Awaitable[None]]]:
        """In order: later checks read the description."""
        return [
            self.describes_itself,
            self.runs_a_module,
            self.reports_a_failed_run,
            self.stops_a_run_at_its_timeout,
            self.refuses_what_it_does_not_offer,
            self.refuses_unsafe_values,
        ]


async def check(client: Client, task_queue: str, report: Callable[[str], None] = print) -> list[str]:
    """Run every check, returning what failed."""
    checker = Checker(client, task_queue)
    for run in checker.checks():
        before = len(checker.failures)
        await run()
        name = getattr(run, "__name__", "check").replace("_", " ")
        report(f"{'ok  ' if len(checker.failures) == before else 'FAIL'} {name}")
    return checker.failures


async def _main(address: str, namespace: str, task_queue: str) -> int:
    client = await Client.connect(address, namespace=namespace)
    failures = await check(client, task_queue)
    for failure in failures:
        print(f"  - {failure}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--address", default="localhost:7233")
    parser.add_argument("--namespace", default="default")
    parser.add_argument("--task-queue", default="seizu-cartography")
    arguments = parser.parse_args()
    sys.exit(asyncio.run(_main(arguments.address, arguments.namespace, arguments.task_queue)))
