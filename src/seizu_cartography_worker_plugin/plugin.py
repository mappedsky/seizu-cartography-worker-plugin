"""The workflow plugin Seizu loads."""

from reporting.workflow_plugins import (
    STATUS_COMPLETED,
    STATUS_COMPLETED_WITH_ERRORS,
    WorkflowPlugin,
    WorkflowSpec,
)

from seizu_cartography_worker_plugin import catalog, config, payloads, settings

# Cheap when there is nothing to do: catalog.refresh keeps its own, longer
# interval, and this one bounds how long a new worker goes unnoticed.
_REFRESH_SECONDS = 20.0


def _summary(value: payloads.CartographySyncResult) -> str:
    return STATUS_COMPLETED if value.status == payloads.STATUS_COMPLETED else STATUS_COMPLETED_WITH_ERRORS


def _temporal_workflows() -> list[type]:
    from seizu_cartography_worker_plugin.workflows import (
        CartographyDescribeWorkerWorkflow,
        CartographyModuleWorkflow,
        CartographySyncWorkflow,
    )

    return [CartographySyncWorkflow, CartographyModuleWorkflow, CartographyDescribeWorkerWorkflow]


settings.validate()

PLUGIN = WorkflowPlugin(
    name="cartography",
    api_version=1,
    workflows=[
        WorkflowSpec(
            name="cartography_sync",
            description=(
                "Runs the configured cartography intel-module runs sequentially on"
                " the dedicated cartography worker. Consumes no input rows; for"
                " parallel syncs place multiple cartography activities in one"
                " workflow stage."
            ),
            input_factory=config.build_input,
            requires_rows=False,
            config_fields=config.config_fields,
            config_validator=config.validate_config,
            output_type=payloads.CartographySyncResult,
            summarize_output=_summary,
            migrate_parameters=config.migrate_parameters,
        )
    ],
    temporal_workflows=_temporal_workflows,
    refresh=catalog.refresh,
    refresh_seconds=_REFRESH_SECONDS,
)
