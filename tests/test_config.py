import importlib.metadata
import json
from typing import Any

import pytest
from reporting.workflow_plugins import WorkflowConfigError, WorkflowInputContext

from seizu_cartography_worker_plugin import config, settings
from seizu_cartography_worker_plugin.registry import ALWAYS_ENABLED_MODULES, CARTOGRAPHY_VERSION, MODULE_REGISTRY


def _context(rows: list[dict[str, Any]] | None = None, **action_config: Any) -> WorkflowInputContext:
    return WorkflowInputContext(
        scheduled_query_id="sq-1",
        creator_user_id="u-1",
        rows=rows or [],
        chat_timeout_seconds=60,
        action_config=action_config,
    )


def _runs(*modules: str) -> list[dict[str, Any]]:
    return [{"module": module} for module in modules]


@pytest.fixture(autouse=True)
def _default_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CARTOGRAPHY_ENABLED_MODULES", raising=False)
    monkeypatch.delenv("CARTOGRAPHY_OCI_REGISTRY_IDS", raising=False)
    monkeypatch.delenv("CARTOGRAPHY_OCI_QUERY_REGISTRY_IDS", raising=False)


def test_fields_come_from_the_registry() -> None:
    fields = {field.name: field for field in config.config_fields()}
    assert set(fields) == {"module_runs", "stop_on_failure", "timeout_minutes"}
    runs = fields["module_runs"]
    assert CARTOGRAPHY_VERSION in (runs.description or "")
    assert runs.options == sorted(MODULE_REGISTRY)
    assert runs.item_schemas is not None and set(runs.item_schemas) == set(MODULE_REGISTRY)
    assert runs.item_schemas["create-indexes"] == []
    aws = {field.name: field for field in runs.item_schemas["aws"]}
    assert (aws["aws_sync_all_profiles"].type, aws["aws_sync_all_profiles"].default) == ("boolean", True)
    assert aws["aws_guardduty_severity_threshold"].type == "select"
    (sources,) = (f for f in runs.item_schemas["cve_metadata"] if f.name == "cve_metadata_src")
    assert (sources.type, sources.options) == ("string_list", ["nvd", "epss", "kev", "vulnrichment", "euvd"])


def test_fields_never_show_credentials_or_container_paths() -> None:
    runs = next(field for field in config.config_fields() if field.name == "module_runs")
    names = {field.name for fields in (runs.item_schemas or {}).values() for field in fields}
    fixed = {token.partition("=")[0] for spec in MODULE_REGISTRY.values() for token in spec.fixed_argv}
    assert not names & {flag.removeprefix("--").replace("-", "_") for flag in fixed}


def test_the_allowlist_limits_the_form_and_what_can_be_saved(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CARTOGRAPHY_ENABLED_MODULES", " cve, github ,not-a-module")
    runs = next(field for field in config.config_fields() if field.name == "module_runs")
    assert runs.options == sorted({"cve", "github", *ALWAYS_ENABLED_MODULES})
    assert "not enabled" in (config.validate_config({"module_runs": _runs("aws")}) or "")
    with pytest.raises(ValueError, match="not enabled"):
        config.build_input(_context(module_runs=_runs("aws")))


def test_named_oci_registries_use_only_the_operator_choices(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CARTOGRAPHY_ENABLED_MODULES", "oci_registry")
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRY_IDS", "internal, ghcr, internal")
    runs = next(field for field in config.config_fields() if field.name == "module_runs")
    assert runs.item_schemas is not None
    (registry,) = runs.item_schemas["oci_registry"]
    assert (registry.name, registry.type, registry.options, registry.required) == (
        "oci_registry_id",
        "select",
        ["ghcr", "internal"],
        True,
    )
    configured = [{"module": "oci_registry", "params": {"oci_registry_id": "ghcr"}}]
    built = config.build_input(_context(module_runs=configured))
    assert built.stages[0].runs[0].params == {"oci_registry_id": "ghcr"}
    assert "choose a configured OCI registry" in (config.validate_config({"module_runs": _runs("oci_registry")}) or "")

    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRY_IDS", "internal")
    with pytest.raises(WorkflowConfigError, match="choose a configured OCI registry"):
        config.build_input(_context(module_runs=configured))


@pytest.mark.parametrize(
    "params",
    [
        {"oci_registry_id": "https://unapproved.example"},
        {"oci_registry_id": "ghcr", "oci_registry_url": "https://unapproved.example"},
        {"oci_registry_id": "ghcr", "oci_registry_username": "admin"},
        {"oci_registry_id": "ghcr", "oci_registry_repositories": "mappedsky/other"},
        {"oci_registry_id": "ghcr", "oci_registry_query_repositories": ["mappedsky/other"]},
    ],
)
def test_named_oci_registry_rejects_workflow_overrides(monkeypatch: pytest.MonkeyPatch, params: dict[str, str]) -> None:
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRY_IDS", "ghcr")
    assert config.validate_config({"module_runs": [{"module": "oci_registry", "params": params}]}) is not None


def test_oci_registry_keeps_the_legacy_form_when_no_profiles_are_configured() -> None:
    runs = next(field for field in config.config_fields() if field.name == "module_runs")
    assert runs.item_schemas is not None
    assert {field.name for field in runs.item_schemas["oci_registry"]} == {
        "oci_registry_username",
        "oci_registry_repositories",
    }
    assert config.validate_config({"module_runs": _runs("oci_registry")}) is None


def test_query_lists_are_bound_to_their_named_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRY_IDS", "dockerhub,internal,ghcr")
    monkeypatch.setenv("CARTOGRAPHY_OCI_QUERY_REGISTRY_IDS", "ghcr,dockerhub")
    runs = [
        {"module": "oci_registry", "params": {"oci_registry_id": registry}}
        for registry in ("dockerhub", "internal", "ghcr")
    ]
    rows = [
        {"registry": "ghcr", "repositories": ["mappedsky/worker", "mappedsky/seizu", "mappedsky/worker"]},
        {"registry": "dockerhub", "repositories": ["library/alpine"]},
        {"registry": "internal", "repositories": ["team/app"]},
    ]
    stages = config.build_input(_context(rows=rows, module_runs=runs)).stages
    assert [stage.runs[0].params for stage in stages] == [
        {"oci_registry_id": "dockerhub", "oci_registry_query_repositories": ["library/alpine"]},
        {"oci_registry_id": "internal"},
        {"oci_registry_id": "ghcr", "oci_registry_query_repositories": ["mappedsky/seizu", "mappedsky/worker"]},
    ]
    assert runs[-1]["params"] == {"oci_registry_id": "ghcr"}


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [{"registry": "dockerhub", "repositories": ["library/alpine"]}],
        [{"registry": "ghcr", "repositories": []}],
        [{"registry": "ghcr", "repositories": "mappedsky/seizu"}],
        [{"registry": "ghcr", "repositories": ["mappedsky/seizu"]}] * 2,
    ],
)
def test_missing_or_ambiguous_query_scope_fails_before_dispatch(
    monkeypatch: pytest.MonkeyPatch, rows: list[dict[str, Any]]
) -> None:
    monkeypatch.setenv("CARTOGRAPHY_OCI_REGISTRY_IDS", "ghcr")
    monkeypatch.setenv("CARTOGRAPHY_OCI_QUERY_REGISTRY_IDS", "ghcr")
    runs = [{"module": "oci_registry", "params": {"oci_registry_id": "ghcr"}}]
    with pytest.raises(WorkflowConfigError, match="OCI registry 'ghcr' needs"):
        config.build_input(_context(rows=rows, module_runs=runs))


@pytest.mark.parametrize("value", [None, [], "cve"])
def test_module_runs_must_be_a_non_empty_list(value: object) -> None:
    assert "non-empty" in (config.validate_config({"module_runs": value}) or "")


@pytest.mark.parametrize("entry", ["cve", {"params": {}}, {"module": "cve", "params": []}])
def test_malformed_runs_are_located(entry: object) -> None:
    assert "module run 2" in (config.validate_config({"module_runs": [{"module": "cve"}, entry]}) or "")


def test_repeats_and_structural_modules_are_allowed() -> None:
    runs = _runs("create-indexes", "cve", "analysis", "aws", "analysis")
    assert config.validate_config({"module_runs": runs}) is None


def test_params_are_checked_against_the_registry() -> None:
    bad = {"module": "aws", "params": {"neo4j_uri": "bolt://evil"}}
    error = config.validate_config({"module_runs": [{"module": "cve"}, bad]}) or ""
    assert error.startswith("module run 2") and "does not allow param" in error
    good = {"module": "aws", "params": {"aws_sync_all_profiles": False, "aws_requested_syncs": "ec2:instance,s3"}}
    assert config.validate_config({"module_runs": [good]}) is None


@pytest.mark.parametrize(("minutes", "valid"), [(0, False), (1441, False), ("5", False), (True, False), (90, True)])
def test_timeout_bounds(minutes: object, valid: bool) -> None:
    error = config.validate_config({"module_runs": _runs("cve"), "timeout_minutes": minutes})
    assert (error is None) is valid


def test_build_input(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CARTOGRAPHY_TASK_QUEUE", "carto-q")
    monkeypatch.setenv("CARTOGRAPHY_MODULE_WAIT_SECONDS", "10")
    monkeypatch.setenv("CARTOGRAPHY_SYNC_RETRY_ATTEMPTS", "4")
    monkeypatch.setenv("CARTOGRAPHY_QUEUE_WAIT_SECONDS", "20")
    runs = [*_runs("create-indexes"), {"module": "aws", "params": {"aws_best_effort_mode": True}}]
    built = config.build_input(_context(module_runs=runs, timeout_minutes=30, stop_on_failure=True))
    assert [[run.module for run in stage.runs] for stage in built.stages] == [["create-indexes"], ["aws"]]
    assert built.stages[1].runs[0].params == {"aws_best_effort_mode": True}
    assert (built.activity_task_queue, built.module_timeout_seconds) == ("carto-q", 1800)
    assert (built.module_wait_seconds, built.retry_attempts, built.stop_on_failure) == (10, 4, True)
    assert built.queue_wait_seconds == 20
    assert built.plugin_version == importlib.metadata.version("seizu-cartography-worker-plugin")


def test_build_input_refuses_a_malformed_config() -> None:
    with pytest.raises(ValueError, match="non-empty"):
        config.build_input(_context())


def test_saved_addresses_are_dropped_only_when_they_are_the_default() -> None:
    default = {"module": "gitlab", "params": {"gitlab_url": "https://gitlab.com", "gitlab_organization_id": 1}}
    custom = {"module": "gitlab", "params": {"gitlab_url": "https://git.example"}}
    migrated = config.migrate_parameters({"module_runs": [default, custom]})
    assert migrated["module_runs"] == [{"module": "gitlab", "params": {"gitlab_organization_id": 1}}, custom]
    assert default["params"]["gitlab_url"] == "https://gitlab.com"  # type: ignore[index]
    assert "set CARTOGRAPHY_GITLAB_URL there" in (config.validate_config(migrated) or "")
    with pytest.raises(WorkflowConfigError, match="CARTOGRAPHY_GITLAB_URL"):
        config.build_input(_context(**migrated))


@pytest.mark.parametrize("value", ["nope", ["nope"], [{"module": "nope", "params": {"a": 1}}], [{"module": "cve"}]])
def test_migration_leaves_what_it_cannot_read(value: object) -> None:
    assert config.migrate_parameters({"module_runs": value}) == {"module_runs": value}


def test_invalid_settings_are_named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CARTOGRAPHY_MODULE_TIMEOUT_SECONDS", "an hour")
    with pytest.raises(ValueError, match="CARTOGRAPHY_MODULE_TIMEOUT_SECONDS"):
        settings.validate()


def test_superseded_configs_migrate() -> None:
    structural = ("create-indexes", "analysis")
    migrated = config.migrate_parameters({"modules": ["aws", "cve"], "stop_on_failure": True})
    assert [run["module"] for run in migrated["module_runs"]] == [structural[0], "aws", "cve", structural[1]]
    assert migrated["stop_on_failure"] is True and "modules" not in migrated

    pipeline = json.dumps(
        {"stages": [{"runs": [{"module": "aws", "params": {"a": 1}}]}, {"runs": [{"module": "cve"}]}]}
    )
    migrated = config.migrate_parameters({"pipeline": pipeline})
    assert migrated["module_runs"][1] == {"module": "aws", "params": {"a": 1}}

    for untouched in ({"pipeline": "{nope"}, {"module_runs": _runs("cve")}, {}):
        assert config.migrate_parameters(dict(untouched)) == untouched
