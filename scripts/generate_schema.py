"""Write the protocol's JSON Schema from the plugin's own types.

``uv run python scripts/generate_schema.py [--check]``
"""

import json
import pathlib
import sys
from typing import Any

from pydantic import TypeAdapter

from seizu_cartography_worker_plugin.description import WorkerDescription
from seizu_cartography_worker_plugin.payloads import (
    PROTOCOL,
    CartographyModuleActivityInput,
    CartographyModuleResult,
    DescribeWorkerInput,
)

PATH = pathlib.Path(__file__).resolve().parents[1] / "protocol" / "cartography-worker-protocol-v1.json"

_TYPES: dict[str, Any] = {
    "DescribeWorkerInput": DescribeWorkerInput,
    "WorkerDescription": WorkerDescription,
    "RunModuleInput": CartographyModuleActivityInput,
    "RunModuleResult": CartographyModuleResult,
}


def render() -> str:
    definitions: dict[str, Any] = {}
    for name, annotation in _TYPES.items():
        schema = TypeAdapter(annotation).json_schema(ref_template="#/$defs/{model}")
        definitions.update(schema.pop("$defs", {}))
        schema.pop("title", None)
        schema["description"] = f"{PROTOCOL} {name}. Receivers ignore fields they do not know."
        definitions[name] = schema
    document = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": PROTOCOL,
        "$defs": dict(sorted(definitions.items())),
    }
    return json.dumps(document, indent=2) + "\n"


def main() -> int:
    rendered = render()
    if "--check" in sys.argv[1:]:
        if PATH.read_text(encoding="utf-8") != rendered:
            print(f"{PATH.name} is out of date; run `make schema`")
            return 1
        return 0
    PATH.write_text(rendered, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
