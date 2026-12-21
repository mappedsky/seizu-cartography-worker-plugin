"""Catalog refreshes against a real Temporal server and a stand-in worker."""

import asyncio
import copy
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import pytest
import pytest_asyncio
from conftest import DESCRIPTION
from reporting.workflow_plugins import WorkflowPluginHost
from temporalio import activity
from temporalio.client import Client
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from seizu_cartography_worker_plugin import catalog
from seizu_cartography_worker_plugin.payloads import DescribeWorkerInput
from seizu_cartography_worker_plugin.workflows import CartographyDescribeWorkerWorkflow

pytestmark = pytest.mark.asyncio(loop_scope="module")

Describe = Callable[[DescribeWorkerInput], Awaitable[dict[str, Any]]]


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def client() -> AsyncIterator[Client]:
    async with await WorkflowEnvironment.start_local() as env:
        async with Worker(env.client, task_queue="seizu", workflows=[CartographyDescribeWorkerWorkflow]):
            yield env.client


def _host(client: Client) -> WorkflowPluginHost:
    async def temporal_client() -> Client:
        return client

    return WorkflowPluginHost(temporal_client=temporal_client, task_queue="seizu")


def _describing(value: dict[str, Any], calls: list[list[str]] | None = None) -> Describe:
    @activity.defn(name="describe_cartography_worker")
    async def describe(request: DescribeWorkerInput) -> dict[str, Any]:
        if calls is not None:
            calls.append(request.protocols)
        return value

    return describe


async def _refresh_with(client: Client, queue: str, monkeypatch: pytest.MonkeyPatch, *activities: Any) -> None:
    monkeypatch.setenv("CARTOGRAPHY_TASK_QUEUE", queue)
    async with Worker(client, task_queue=queue, activities=list(activities)):
        async with asyncio.timeout(20):
            while not await catalog._worker_is_polling(client, queue):
                await asyncio.sleep(0.05)
        await catalog.refresh(_host(client))


async def test_no_worker_is_reported_without_starting_a_workflow(
    client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CARTOGRAPHY_TASK_QUEUE", "nobody")
    await catalog.refresh(_host(client))
    assert catalog.current() is None
    assert "No cartography worker is polling task queue 'nobody'" in catalog.problem()
    assert [w async for w in client.list_workflows("WorkflowId = 'seizu-cartography-describe:nobody'")] == []


async def test_a_description_is_kept_and_shared(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []
    value = {**copy.deepcopy(DESCRIPTION), "added_later": {"x": 1}}
    await _refresh_with(client, "good", monkeypatch, _describing(value, calls))
    current = catalog.current()
    assert current is not None and current.cartography_version == "0.145.0"
    assert calls == [["seizu-cartography/1"]]

    # A second process reuses the result the first one's workflow returned.
    catalog.reset()
    await _refresh_with(client, "good", monkeypatch, _describing(value, calls))
    assert catalog.current() == current
    assert len(calls) == 1


async def test_a_failed_refresh_keeps_the_last_description(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    await _refresh_with(client, "restarting", monkeypatch, _describing(DESCRIPTION))
    monkeypatch.setattr(catalog, "REFRESH_SECONDS", 0)
    monkeypatch.setenv("CARTOGRAPHY_TASK_QUEUE", "nobody-now")
    await catalog.refresh(_host(client))
    assert catalog.current() is not None


async def test_a_worker_without_the_protocol_is_named(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    @activity.defn(name="run_cartography_module")
    async def run(payload: dict[str, Any]) -> None: ...

    await _refresh_with(client, "former-image", monkeypatch, run)
    assert catalog.current() is None
    assert "does not support seizu-cartography/1" in catalog.problem()
    assert "seizu-cartography-worker" in catalog.problem()


async def test_another_protocol_version_is_refused(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    await _refresh_with(client, "v2", monkeypatch, _describing({**DESCRIPTION, "protocol": "seizu-cartography/2"}))
    assert catalog.current() is None
    assert "'seizu-cartography/2'" in catalog.problem()


async def test_an_invalid_description_is_refused(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    await _refresh_with(client, "invalid", monkeypatch, _describing({"protocol": "seizu-cartography/1"}))
    assert catalog.current() is None
    assert "invalid description" in catalog.problem()
