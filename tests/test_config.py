import json
from typing import Any

import pytest
from reporting.workflow_plugins import WorkflowInputContext

from seizu_cartography_worker_plugin import catalog, config, settings
from seizu_cartography_worker_plugin.description import WorkerDescription


def _context(**action_config: Any) -> WorkflowInputContext:
    return WorkflowInputContext(
        scheduled_query_id="sq-1", creator_user_id="u-1", rows=[], chat_timeout_seconds=60, action_config=action_config
    )


def _runs(*modules: str) -> list[dict[str, Any]]:
    return [{"module": module} for module in modules]


def _aws(**params: Any) -> dict[str, Any]:
    return {"module_runs": [{"module": "aws", "params": params}]}


def test_fields_come_from_the_description(described: WorkerDescription) -> None:
    fields = {field.name: field for field in config.config_fields()}
    assert set(fields) == {"module_runs", "stop_on_failure", "timeout_minutes"}
    runs = fields["module_runs"]
    assert runs.options == ["analysis", "aws", "create-indexes", "cve"]
    assert runs.item_schemas is not None
    assert runs.item_schemas["cve"] == []
    params = {field.name: field for field in runs.item_schemas["aws"]}
    assert (params["aws_sync_all_profiles"].type, params["aws_sync_all_profiles"].default) == ("boolean", True)
    assert (params["aws_lookback_hours"].minimum, params["aws_lookback_hours"].maximum) == (1, 48)
    assert (params["aws_mode"].type, params["aws_mode"].options) == ("select", ["fast", "full"])
    assert (params["aws_sources"].type, params["aws_sources"].options) == ("string_list", ["a", "b"])
    # A type added by a newer worker is still editable.
    assert params["aws_novelty"].type == "string"


def test_without_a_description_the_form_explains_itself() -> None:
    runs = next(field for field in config.config_fields() if field.name == "module_runs")
    assert runs.options == []
    assert catalog.problem() in (runs.description or "")


def test_saving_without_a_description_is_refused() -> None:
    error = config.validate_config({"module_runs": _runs("cve")})
    assert error is not None and catalog.problem() in error


@pytest.mark.parametrize("value", [None, [], "cve"])
def test_module_runs_must_be_a_non_empty_list(described: WorkerDescription, value: object) -> None:
    assert "non-empty" in (config.validate_config({"module_runs": value}) or "")


@pytest.mark.parametrize("entry", ["cve", {"params": {}}, {"module": "cve", "params": []}])
def test_malformed_runs_are_located(described: WorkerDescription, entry: object) -> None:
    assert "module run 2" in (config.validate_config({"module_runs": [{"module": "cve"}, entry]}) or "")


def test_repeats_and_structural_modules_are_allowed(described: WorkerDescription) -> None:
    runs = _runs("create-indexes", "cve", "analysis", "aws", "analysis")
    assert config.validate_config({"module_runs": runs}) is None


def test_a_module_the_worker_does_not_offer_is_refused(described: WorkerDescription) -> None:
    assert "not enabled" in (config.validate_config({"module_runs": _runs("github")}) or "")


@pytest.mark.parametrize(
    ("params", "message"),
    [
        ({"neo4j_uri": "bolt://evil"}, "does not allow param"),
        ({"aws_sync_all_profiles": "yes"}, "must be a boolean"),
        ({"aws_lookback_hours": True}, "must be an integer"),
        ({"aws_lookback_hours": 0}, ">= 1"),
        ({"aws_lookback_hours": 49}, "<= 48"),
        ({"aws_requested_syncs": ""}, "non-empty string"),
        ({"aws_requested_syncs": "ec2 --neo4j-uri=x"}, "outside the allowed set"),
        ({"aws_requested_syncs": "EC2"}, "allowed pattern"),
        ({"aws_mode": "slow"}, "one of ['fast', 'full']"),
        ({"aws_sources": "a"}, "list of strings"),
        ({"aws_sources": ["a", "c"]}, "values must be one of"),
        ({"aws_sources": ["a b"]}, "outside the allowed set"),
    ],
)
def test_bad_params_are_refused(described: WorkerDescription, params: dict[str, Any], message: str) -> None:
    error = config.validate_config(_aws(**params)) or ""
    assert message in error and error.startswith("module run 1")


def test_good_params_are_accepted(described: WorkerDescription) -> None:
    params = {
        "aws_sync_all_profiles": False,
        "aws_requested_syncs": "ec2,s3",
        "aws_lookback_hours": 48,
        "aws_mode": "full",
        "aws_sources": ["a", "b"],
        "aws_novelty": {"left": "to the worker"},
    }
    assert config.validate_config(_aws(**params)) is None


def test_an_invalid_pattern_from_the_worker_is_left_to_the_worker(described: WorkerDescription) -> None:
    described.value_pattern = "("
    assert config.validate_config(_aws(aws_mode="fast")) is None


@pytest.mark.parametrize(("minutes", "valid"), [(0, False), (1441, False), ("5", False), (True, False), (90, True)])
def test_timeout_bounds(described: WorkerDescription, minutes: object, valid: bool) -> None:
    error = config.validate_config({"module_runs": _runs("cve"), "timeout_minutes": minutes})
    assert (error is None) is valid


def test_build_input_needs_no_description(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CARTOGRAPHY_TASK_QUEUE", "carto-q")
    monkeypatch.setenv("CARTOGRAPHY_MODULE_WAIT_SECONDS", "10")
    monkeypatch.setenv("CARTOGRAPHY_SYNC_RETRY_ATTEMPTS", "4")
    runs = [*_runs("create-indexes"), {"module": "aws", "params": {"aws_mode": "full"}}]
    built = config.build_input(_context(module_runs=runs, timeout_minutes=30, stop_on_failure=True))
    assert [[run.module for run in stage.runs] for stage in built.stages] == [["create-indexes"], ["aws"]]
    assert built.stages[1].runs[0].params == {"aws_mode": "full"}
    assert (built.activity_task_queue, built.module_timeout_seconds) == ("carto-q", 1800)
    assert (built.module_wait_seconds, built.retry_attempts, built.stop_on_failure) == (10, 4, True)


def test_build_input_refuses_a_malformed_config() -> None:
    with pytest.raises(ValueError, match="non-empty"):
        config.build_input(_context())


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
