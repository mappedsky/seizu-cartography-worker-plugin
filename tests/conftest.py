from collections.abc import Iterator

import pytest

from seizu_cartography_worker_plugin import catalog
from seizu_cartography_worker_plugin.description import WorkerDescription

DESCRIPTION = {
    "protocol": "seizu-cartography/1",
    "worker_version": "1.0.0",
    "cartography_version": "0.145.0",
    "value_pattern": "[A-Za-z0-9._/:,-]+",
    "modules": [
        {"name": "create-indexes", "description": "Creates indexes."},
        {"name": "cve"},
        {"name": "analysis"},
        {
            "name": "aws",
            "description": "AWS.",
            "params": [
                {"name": "aws_sync_all_profiles", "type": "boolean", "default": True},
                {"name": "aws_requested_syncs", "type": "string", "pattern": "[a-z0-9,]+"},
                {"name": "aws_lookback_hours", "type": "number", "minimum": 1, "maximum": 48},
                {"name": "aws_mode", "type": "enum", "choices": ["fast", "full"]},
                {"name": "aws_sources", "type": "string_list", "choices": ["a", "b"]},
                {"name": "aws_novelty", "type": "duration"},
            ],
        },
    ],
}


@pytest.fixture(autouse=True)
def _forget_description() -> Iterator[None]:
    catalog.reset()
    yield
    catalog.reset()


@pytest.fixture
def described() -> WorkerDescription:
    description = WorkerDescription.model_validate(DESCRIPTION)
    catalog.set_description(description)
    return description
