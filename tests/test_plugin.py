import importlib.metadata
import subprocess
import sys

import pytest
from pydantic import TypeAdapter
from reporting import temporal_workflows
from reporting.temporal_workflows import plugin_loader
from temporalio.workflow import _Definition

import generate_schema
from seizu_cartography_worker_plugin import payloads
from seizu_cartography_worker_plugin.plugin import PLUGIN


def definition_name(workflow: type) -> str | None:
    definition = _Definition.from_class(workflow)
    return definition.name if definition is not None else None


def test_seizu_loads_the_installed_plugin(monkeypatch: pytest.MonkeyPatch) -> None:
    # SEIZU_REF may still carry the in-tree workflow this plugin replaces.
    monkeypatch.delitem(temporal_workflows.BUILTIN_WORKFLOWS, "cartography_sync", raising=False)
    plugin_loader.workflow_plugins.cache_clear()
    try:
        assert plugin_loader.workflow_plugins() == (PLUGIN,)
        names = [definition_name(workflow) for workflow in plugin_loader.plugin_temporal_workflows()]
    finally:
        plugin_loader.workflow_plugins.cache_clear()
    # Durable names: running syncs and stored workflows refer to them.
    assert names == ["cartography_sync", "cartography_module", "cartography_describe_worker"]


def test_the_spec_names_the_workflow_it_starts() -> None:
    (spec,) = PLUGIN.workflows
    assert spec.name == "cartography_sync"
    assert spec.requires_rows is False
    assert TypeAdapter(spec.output_type).json_schema()["type"] == "object"


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("completed", "completed"),
        ("completed_with_errors", "completed_with_errors"),
        ("stopped_on_failure", "completed_with_errors"),
    ],
)
def test_a_partial_failure_is_reported_as_one(status: str, expected: str) -> None:
    (spec,) = PLUGIN.workflows
    assert spec.summary_status(payloads.CartographySyncResult(status=status)) == expected


def test_the_workflow_module_does_not_import_seizu() -> None:
    """It is imported inside Temporal's workflow sandbox."""
    code = "import sys, seizu_cartography_worker_plugin.workflows; sys.exit('reporting' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0  # noqa: S603


def test_the_published_schema_is_current() -> None:
    assert generate_schema.PATH.read_text(encoding="utf-8") == generate_schema.render()


def test_the_package_does_not_require_seizu() -> None:
    requires = importlib.metadata.requires("seizu-cartography-worker-plugin") or []
    assert not [name for name in requires if name.startswith("seizu")]
